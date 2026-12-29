"""An agent, a person and a fake We-Eats, so no test ever reaches a restaurant."""

import asyncio
import json
import re
from datetime import datetime
from pathlib import Path

import httpx
from mcp import Client
from mcp.types import ElicitResult

from curry_king import order as o
from curry_king.server import build
from curry_king.weeats import KNOWN_PAGE_SCRIPT, WeEats, encode

FIXTURES = Path(__file__).parent / "fixtures"
MENU = json.loads((FIXTURES / "menu.json").read_text())
SITE_ORDERS = json.loads((FIXTURES / "site_orders.json").read_text())
HOURS = [{"dailySchedule": ["11:00-23:59", "00:00-01:50"]}] * 7
RESTAURANT = {
    "settings": {"takeaway": True, "autoAcceptOrder": True, "orderSchedule": HOURS},
    "takeawaySettings": {"localPayment": True, "localPaymentMethods": [1, 2, 3]},
    "state": {"canOrder": True},
    "informations": {
        "name": "INDIEN CURRY KING",
        "address": "25 Rue du Faubourg du Temple",
        "postalCode": "75010",
        "city": "Paris",
        "phone": "01 86 10 00 58",
    },
}
SAMOSA, TIKKA_SANDWICH = (
    "aj0sUQLxQZrKyErgXbIY",
    next(c["items"][0]["dish"] for c in SITE_ORDERS if c["name"] == "sandwich_with_drink"),
)


def paris(text: str) -> datetime:
    return datetime.fromisoformat(text).replace(tzinfo=o.PARIS)


class FakeWeEats:
    """Answers like Firestore over HTTP and keeps every order written to it."""

    def __init__(self) -> None:
        self.restaurant = json.loads(json.dumps(RESTAURANT))
        self.menu = json.loads(json.dumps(MENU))
        self.orders: dict[str, dict] = {}
        self.restaurants = {"indiencurryking", "sushi62"}
        self.menu_reads = 0
        self.commits = 0
        self.numbers = 0
        self.break_after_write = False
        self.refuse = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("getNextOrderNumber"):
            self.numbers += 1
            return httpx.Response(200, json={"result": {"orderNbr": self.numbers}})
        if path.endswith(":runQuery"):
            query = json.loads(request.content)["structuredQuery"]
            asked = query["where"]["fieldFilter"]["value"]["stringValue"]
            found = [{"document": {"name": f"restaurants/{asked}"}}] if asked in self.restaurants else [{}]
            return httpx.Response(200, json=found)
        if path.endswith(":commit"):
            return self._commit(json.loads(request.content)["writes"])
        if request.url.host == "order.we-eats.com":
            return httpx.Response(200, text=KNOWN_PAGE_SCRIPT)
        name = path.rsplit("/", 1)[-1]
        if name in self.menu:
            self.menu_reads += name == "Product"
            return httpx.Response(200, json={"documents": self.menu[name]})
        return httpx.Response(200, json={"name": path, "fields": encode(self.restaurant)["mapValue"]["fields"]})

    def _commit(self, writes: list[dict]) -> httpx.Response:
        [write] = writes
        self.commits += 1
        assert write["currentDocument"] == {"exists": False}, "a repeat would write the order again"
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

    def __init__(self, home: Path, answer: str | None = None, mode: str = "auto") -> None:
        self.weeats, self.home = FakeWeEats(), home
        self.now = paris("2026-12-28T18:00")
        self.answer, self.asked, self.mode = answer, [], mode
        self.restart()

    def restart(self) -> None:
        self.server = build(WeEats(httpx.MockTransport(self.weeats)), self.home, lambda: self.now)

    async def _box(self, _context, params) -> ElicitResult:
        self.asked.append(params.message)
        return ElicitResult(action=self.answer, content={} if self.answer == "accept" else None)

    def result(self, tool: str, **arguments):
        async def run():
            box = self._box if self.answer else None
            async with Client(self.server, elicitation_callback=box, mode=self.mode) as client:
                return await client.call_tool(tool, arguments)

        return asyncio.run(run())

    def tools(self) -> list:
        async def run():
            async with Client(self.server) as client:
                return (await client.list_tools()).tools

        return asyncio.run(run())

    def call(self, tool: str, **arguments) -> str:
        return self.result(tool, **arguments).content[0].text

    def preview(self, *items: dict, **arguments) -> str:
        return self.call("preview_order", items=list(items), **{"payment": "card", **arguments})

    def code(self, *items: dict, **arguments) -> str:
        return re.search(r"Confirmation code: (\w{20})", self.preview(*items, **arguments))[1]

    def save_ada(self, **more) -> str:
        ada = {"first_name": "Ada", "last_name": "Test", "email": "ada@example.com", "phone": "06 12 34 56 78"}
        return self.call("save_person", name="Ada", **ada, **more)
