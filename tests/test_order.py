"""The order record must equal what the web page's own code writes, and nothing reaches the restaurant unasked."""

import pytest
from desk import RESTAURANT, SAMOSA, SITE_ORDERS, TIKKA_SANDWICH, Desk, paris

from curry_king import order as o
from curry_king.weeats import decode, encode


@pytest.mark.parametrize("case", SITE_ORDERS, ids=lambda c: c["name"])
def test_order_sent_equals_the_page_order(desk, case):
    asked = {"items": case["items"], "payment": "card", "pickup": "19:30", "comment": "Sans coriandre"}
    assert f"**{case['expected']['total']:.2f} €**" in desk.call("preview_order", **asked)
    desk.call("place_order", confirmation=desk.code(*case["items"], pickup="19:30", comment="Sans coriandre"))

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
    desk.preview({"dish": SAMOSA})
    assert desk.weeats.orders == {} and desk.weeats.numbers == 0


def test_placing_twice_orders_once(desk):
    code = desk.code({"dish": SAMOSA})
    first, second = (desk.call("place_order", confirmation=code) for _ in range(2))
    assert first == second and "Order 1 is sent" in first
    assert len(desk.weeats.orders) == desk.weeats.commits == 1


def test_a_lost_answer_is_safe_to_retry(desk):
    code = desk.code({"dish": SAMOSA})
    desk.weeats.break_after_write = True
    assert "may or may not have arrived" in desk.call("place_order", confirmation=code)
    assert "Order 1 is sent" in desk.call("place_order", confirmation=code)
    assert len(desk.weeats.orders) == 1


def test_a_refusal_after_a_lost_answer_never_says_not_ordered(desk):
    code = desk.code({"dish": SAMOSA})
    desk.weeats.break_after_write = True
    desk.call("place_order", confirmation=code)
    desk.weeats.refuse = True
    answer = desk.call("place_order", confirmation=code)
    assert "may or may not have arrived" in answer and "Not ordered" not in answer


def test_a_late_retry_does_not_send_a_stale_order(desk):
    code = desk.code({"dish": SAMOSA})
    desk.weeats.refuse = True
    desk.call("place_order", confirmation=code)
    desk.weeats.refuse, desk.now = False, paris("2026-12-28T23:00")
    assert "over 30 minutes old" in desk.call("place_order", confirmation=code)
    assert desk.weeats.orders == {}


def test_a_refused_write_says_not_ordered(desk):
    code = desk.code({"dish": SAMOSA})
    desk.weeats.refuse = True
    assert "Not ordered" in desk.call("place_order", confirmation=code)


def test_a_price_change_after_the_preview_stops_the_order(desk):
    code = desk.code({"dish": SAMOSA})
    for product in desk.weeats.menu["Product"]:
        product["fields"]["unitPrice"] = {"doubleValue": 9.5}
    assert "menu changed" in desk.call("place_order", confirmation=code)
    assert desk.weeats.orders == {} and desk.weeats.numbers == 0


def test_an_old_preview_or_a_missed_slot_stops_the_order(desk):
    old = desk.code({"dish": SAMOSA}, pickup="22:00")
    desk.now = paris("2026-12-28T18:31")
    assert "30 minutes" in desk.call("place_order", confirmation=old)
    slot = desk.code({"dish": SAMOSA}, pickup="19:00")
    desk.now = paris("2026-12-28T18:50")
    assert "No pickup" in desk.call("place_order", confirmation=slot)
    assert desk.weeats.orders == {}


def test_a_closed_restaurant_takes_no_order(desk):
    desk.weeats.restaurant["state"]["canOrder"] = False
    assert "not taking takeaway orders" in desk.preview({"dish": SAMOSA})
    assert "Closed for orders" in desk.call("get_menu")


@pytest.mark.parametrize(
    ("item", "message"),
    [
        ({"dish": TIKKA_SANDWICH}, "choose at least 1 of Boissons"),
        ({"dish": TIKKA_SANDWICH, "options": ["Pepsi", "Fanta"]}, "at most 1"),
        ({"dish": SAMOSA, "options": ["Fromage"]}, "no option"),
        ({"dish": "nope"}, "No dish"),
    ],
)
def test_impossible_items_are_refused(desk, item, message):
    assert message in desk.preview(item)


def test_menu_hides_products_the_page_hides_and_flags_sold_out(desk):
    menu = desk.call("get_menu")
    assert "SANDWICH VEGE NAAN" not in menu
    assert [row.split("]")[0] for row in menu.splitlines() if "sold out" in row] == ["| [7Up mojito"]


def test_an_order_needs_a_customer(tmp_path):
    assert "Nobody is saved" in Desk(tmp_path).preview({"dish": SAMOSA})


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
