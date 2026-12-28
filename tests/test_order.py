"""The order record must equal what the web page's own code writes, and nothing reaches the restaurant unasked."""

import asyncio
import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from mcp import Client

from curry_king import order as o
from curry_king.server import build
from curry_king.weeats import KNOWN_PAGE_SCRIPT, WeEats, decode, encode

FIXTURES = Path(__file__).parent / "fixtures"
MENU = json.loads((FIXTURES / "menu.json").read_text())
SITE_ORDERS = json.loads((FIXTURES / "site_orders.json").read_text())
HOURS = [{"dailySchedule": ["11:00-23:59", "00:00-01:50"]}] * 7
RESTAURANT = {
    "settings": {"takeaway": True, "autoAcceptOrder": True, "orderSchedule": HOURS},
    "takeawaySettings": {"localPayment": True, "localPaymentMethods": [1, 2, 3]},
    "state": {"canOrder": True},
}
SAMOSA, TIKKA_SANDWICH = (
    "aj0sUQLxQZrKyErgXbIY",
    next(c["items"][0]["product_id"] for c in SITE_ORDERS if c["name"] == "sandwich_with_drink"),
)


def paris(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=o.PARIS)


class FakeWeEats:
    """Answers like Firestore over HTTP and keeps every order written to it."""

    def __init__(self) -> None:
        self.restaurant = json.loads(json.dumps(RESTAURANT))
        self.menu = json.loads(json.dumps(MENU))
        self.orders: dict[str, dict] = {}
        self.numbers = 0
        self.break_after_write = False
        self.refuse = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("getNextOrderNumber"):
            self.numbers += 1
            return httpx.Response(200, json={"result": {"orderNbr": self.numbers}})
        if path.endswith(":commit"):
            return self._commit(json.loads(request.content)["writes"])
        if request.url.host == "order.we-eats.com":
            return httpx.Response(200, text=KNOWN_PAGE_SCRIPT)
        name = path.rsplit("/", 1)[-1]
        if name in self.menu:
            return httpx.Response(200, json={"documents": self.menu[name]})
        return httpx.Response(200, json={"name": path, "fields": encode(self.restaurant)["mapValue"]["fields"]})

    def _commit(self, writes: list[dict]) -> httpx.Response:
        [write] = writes
        if self.refuse:
            return httpx.Response(403, text="PERMISSION_DENIED")
        name = write["update"]["name"]
        if name in self.orders:
            return httpx.Response(409, text="ALREADY_EXISTS")
        self.orders[name] = write
        if self.break_after_write:
            self.break_after_write = False
            raise httpx.ReadTimeout("timed out")
        return httpx.Response(200, json={})


class Desk:
    """An agent talking to the server through MCP."""

    def __init__(self, tmp_path: Path) -> None:
        self.weeats = FakeWeEats()
        self.now = paris("2026-12-28T18:00")
        self.server = build(WeEats(httpx.MockTransport(self.weeats)), tmp_path / "c.json", lambda: self.now)

    def call(self, tool: str, **arguments) -> dict | str:
        async def run():
            async with Client(self.server) as client:
                return await client.call_tool(tool, arguments)

        result = asyncio.run(run())
        text = result.content[0].text
        return text if result.is_error else json.loads(text)

    def preview(self, *items: dict, **arguments) -> dict | str:
        return self.call("preview_order", items=list(items), **{"payment": "card", **arguments})


@pytest.fixture
def desk(tmp_path):
    desk = Desk(tmp_path)
    desk.call("save_customer", first_name="Ada", last_name="Test", email="ada@example.com", phone="06 12 34 56 78")
    return desk


@pytest.mark.parametrize("case", SITE_ORDERS, ids=lambda c: c["name"])
def test_order_sent_equals_the_page_order(desk, case):
    shown = desk.preview(*case["items"], pickup="19:30", comment="Sans coriandre")
    assert shown["total"] == pytest.approx(case["expected"]["total"])
    desk.call("place_order", confirmation=shown["confirmation"])

    [write] = desk.weeats.orders.values()
    sent = decode({"mapValue": {"fields": write["update"]["fields"]}})
    expected = {k: v for k, v in case["expected"].items() if k not in ("createdAt", "confirmedAt")}
    assert sent == expected | {"orderNbr": 1}
    assert [t["fieldPath"] for t in write["updateTransforms"]] == ["createdAt", "confirmedAt"]


def test_whole_prices_are_stored_as_integers_like_the_page():
    assert encode(5.0) == {"integerValue": "5"}
    assert encode(12.9) == {"doubleValue": 12.9}
    assert encode(True) == {"booleanValue": True}


def test_preview_sends_nothing(desk):
    desk.preview({"product_id": SAMOSA})
    assert desk.weeats.orders == {} and desk.weeats.numbers == 0


def test_placing_twice_orders_once(desk):
    code = desk.preview({"product_id": SAMOSA})["confirmation"]
    first, second = (desk.call("place_order", confirmation=code) for _ in range(2))
    assert first == second and first["placed"]
    assert len(desk.weeats.orders) == 1


def test_a_lost_answer_is_safe_to_retry(desk):
    code = desk.preview({"product_id": SAMOSA})["confirmation"]
    desk.weeats.break_after_write = True
    assert "may or may not have arrived" in desk.call("place_order", confirmation=code)
    assert desk.call("place_order", confirmation=code)["order_number"] == 1
    assert len(desk.weeats.orders) == 1


def test_a_refusal_after_a_lost_answer_never_says_not_ordered(desk):
    code = desk.preview({"product_id": SAMOSA})["confirmation"]
    desk.weeats.break_after_write = True
    desk.call("place_order", confirmation=code)
    desk.weeats.refuse = True
    answer = desk.call("place_order", confirmation=code)
    assert "may or may not have arrived" in answer and "Not ordered" not in answer


def test_a_late_retry_does_not_send_a_stale_order(desk):
    code = desk.preview({"product_id": SAMOSA})["confirmation"]
    desk.weeats.refuse = True
    desk.call("place_order", confirmation=code)
    desk.weeats.refuse, desk.now = False, paris("2026-12-28T23:00")
    assert "Too late to retry" in desk.call("place_order", confirmation=code)
    assert desk.weeats.orders == {}


def test_a_refused_write_says_not_ordered(desk):
    code = desk.preview({"product_id": SAMOSA})["confirmation"]
    desk.weeats.refuse = True
    assert "Not ordered" in desk.call("place_order", confirmation=code)


def test_a_price_change_after_the_preview_stops_the_order(desk):
    code = desk.preview({"product_id": SAMOSA})["confirmation"]
    for product in desk.weeats.menu["Product"]:
        product["fields"]["unitPrice"] = {"doubleValue": 9.5}
    assert "menu changed" in desk.call("place_order", confirmation=code)
    assert desk.weeats.orders == {} and desk.weeats.numbers == 0


def test_an_old_preview_or_a_missed_slot_stops_the_order(desk):
    old = desk.preview({"product_id": SAMOSA}, pickup="22:00")["confirmation"]
    desk.now = paris("2026-12-28T18:31")
    assert "30 minutes" in desk.call("place_order", confirmation=old)
    slot = desk.preview({"product_id": SAMOSA}, pickup="19:00")["confirmation"]
    desk.now = paris("2026-12-28T18:50")
    assert "No pickup" in desk.call("place_order", confirmation=slot)
    assert desk.weeats.orders == {}


def test_a_closed_restaurant_takes_no_order(desk):
    desk.weeats.restaurant["state"]["canOrder"] = False
    assert "not taking takeaway orders" in desk.preview({"product_id": SAMOSA})
    assert desk.call("get_menu")["taking_orders"] is False


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"product_id": TIKKA_SANDWICH}, "choose at least 1 of Boissons"),
        ({"product_id": TIKKA_SANDWICH, "options": ["Pepsi", "Fanta"]}, "at most 1"),
        ({"product_id": SAMOSA, "options": ["Fromage"]}, "no option"),
        ({"product_id": "nope"}, "No product"),
    ],
)
def test_impossible_items_are_refused(desk, item, message):
    assert message in desk.preview(item)


def test_menu_hides_products_the_page_hides_and_flags_sold_out(desk):
    dishes = [d for s in desk.call("get_menu")["menu"] for d in s["dishes"]]
    assert "SANDWICH VEGE NAAN" not in [d["name"] for d in dishes]
    assert [d["name"] for d in dishes if "unavailable" in d] == ["7Up mojito"]


def test_an_order_needs_a_customer(tmp_path):
    assert "No customer saved" in Desk(tmp_path).preview({"product_id": SAMOSA})


@pytest.mark.parametrize("phone", ["0612345678", "+33 6 12 34 56 78", "0033612345678", "+33 (0)6 12 34 56 78"])
def test_french_phones_are_stored_the_way_the_page_does(phone):
    assert o.customer("Ada", "Test", "a@b.fr", phone)["phone"] == "+33 6 12 34 56 78"


@pytest.mark.parametrize(
    ("now", "wanted", "pickup"),
    [
        ("2026-12-28T18:07", "asap", "2026-12-28T18:22"),
        ("2026-12-28T09:00", "asap", "2026-12-28T11:00"),
        ("2026-12-29T00:30", "asap", "2026-12-29T00:45"),
        ("2026-12-29T01:45", "asap", "2026-12-29T11:00"),
        ("2026-12-28T18:07", "20:15", "2026-12-28T20:15"),
        ("2026-12-28T18:07", "01:00", "2026-12-29T01:00"),
        ("2026-12-28T18:07", "2026-12-29 20:00", "2026-12-29T20:00"),
    ],
)
def test_pickup_time(now, wanted, pickup):
    assert o.pickup_time(RESTAURANT, wanted, paris(now)) == paris(pickup)


@pytest.mark.parametrize("wanted", ["2026-12-28 18:30", "20:07", "2026-12-28 10:00", "ce soir"])
def test_pickup_outside_the_slots_is_refused(wanted):
    with pytest.raises(o.Refused, match="2026-12-28 18:45 to 23:45"):
        o.pickup_time(RESTAURANT, wanted, paris("2026-12-28T18:16"))


def test_a_closed_date_moves_pickup_to_the_next_day():
    closed = {**RESTAURANT, "takeawaySettings": {"closedDates": ["2026-12-27T23:00:00Z"]}}
    assert o.pickup_time(closed, "asap", paris("2026-12-28T18:00")) == paris("2026-12-29T00:00")
