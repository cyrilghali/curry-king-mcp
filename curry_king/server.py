"""The MCP tools. An order takes two calls: preview_order shows it, place_order sends that same order."""

from __future__ import annotations

import json
import secrets
import string
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from importlib.metadata import version
from pathlib import Path
from typing import Annotated, Literal

import httpx
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BaseModel, Field

from curry_king import order as o
from curry_king.weeats import SITE, NotSent, Unknown, WeEats

CUSTOMER_FILE = Path.home() / ".config" / "curry-king-mcp" / "customer.json"
PREVIEW_LASTS = timedelta(minutes=30)
INSTRUCTIONS = """Orders takeaway at Indien Curry King, 25 rue du Faubourg du Temple, Paris. The customer picks the
food up and pays at the counter.

First order: when get_menu says customer_saved is false, ask the person for the first name, last name, email and phone
to put on the order, and call save_customer. Tell them the details are saved only on this computer, for the next orders,
and go to the restaurant with each order. Use only what they give you for this, never details you know from elsewhere.

Every order: read get_menu, call preview_order, show the person the lines, total, pickup time and the name on the order,
and ask "Shall I send it?". Call place_order only after they answer yes to that preview. Their first request is not that
yes, even when it says to order right away. A placed order starts cooking and cannot be cancelled from here."""
ASK_FIRST = (
    "Nothing is sent yet. Show the person this order, ask 'Shall I send it?', and stop. Call place_order only after "
    "they answer yes to this preview; their first request is not that yes."
)


class Item(BaseModel):
    product_id: str = Field(description="id from get_menu")
    quantity: int = Field(default=1, ge=1, le=50)
    options: list[str] = Field(default=[], description="Option names as get_menu gives them, e.g. ['Coca Cola']")


@dataclass
class Preview:
    items: list[dict]
    who: dict
    payment: str
    comment: str
    pickup: datetime
    asap: bool
    summary: list[dict]
    total: float
    made_at: datetime
    record: dict | None = None
    may_have_arrived: bool = False
    sent: bool = False


def now_in_paris() -> datetime:
    return datetime.now(o.PARIS)


def build(weeats: WeEats, customer_file: Path = CUSTOMER_FILE, clock=now_in_paris) -> MCPServer:
    mcp = MCPServer("curry-king", version=version("curry-king-mcp"), instructions=INSTRUCTIONS)
    previews: dict[str, Preview] = {}
    sending = threading.Lock()

    def load_menu() -> list[dict]:
        return o.menu(*(weeats.collection(name) for name in ("Category", "Product", "Rubric")))

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def get_menu() -> dict:
        """The live takeaway menu with prices in euros, options per dish, pickup times and payment methods."""
        with readable_errors():
            restaurant, sections, now = weeats.restaurant(), load_menu(), clock()
            try:
                o.check_open(restaurant)
                earliest = f"{o.earliest_pickup(restaurant, now):%Y-%m-%d %H:%M}"
                status = {
                    "taking_orders": True,
                    "earliest_pickup": earliest,
                    "pickup_times": o.describe_slots(o.pickup_slots(restaurant, now)),
                }
            except o.Refused as reason:
                status = {"taking_orders": False, "reason": str(reason)}
            return {
                **status,
                "payment": o.payment_methods(restaurant),
                "customer_saved": customer_file.exists(),
                "menu": [{"category": s["name"], "dishes": [_dish(p) for p in s["products"]]} for s in sections],
            }

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True))
    def save_customer(first_name: str, last_name: str, email: str, phone: str) -> dict:
        """Save who picks the orders up, in a file on this computer. Nothing is sent until an order is placed. The
        restaurant asks for all four. Ask the person for any they did not give; never guess one. Call again to change
        them."""
        with readable_errors():
            who = o.customer(first_name, last_name, email, phone)
        customer_file.parent.mkdir(parents=True, exist_ok=True)
        customer_file.touch(mode=0o600)
        customer_file.write_text(json.dumps(who, ensure_ascii=False))
        return who

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def preview_order(
        items: list[Item],
        payment: Annotated[
            Literal["cash", "card", "meal_voucher"], Field(description="How they will pay at the counter")
        ],
        pickup: Annotated[
            str, Field(description="'asap', 'HH:MM' (next time it comes), or 'YYYY-MM-DD HH:MM'")
        ] = "asap",
        comment: Annotated[str, Field(max_length=120, description="Note to the kitchen")] = "",
    ) -> dict:
        """Price an order and check it can be made. Sends nothing to the restaurant. Returns a confirmation code for
        place_order, valid 30 minutes. Show the person the lines, total and pickup time."""
        with readable_errors():
            if not customer_file.exists():
                raise o.Refused(
                    "No customer saved. Ask for first name, last name, email and phone, then save_customer."
                )
            who = json.loads(customer_file.read_text())
            restaurant, now = weeats.restaurant(), clock()
            o.check_open(restaurant)
            if payment not in o.payment_methods(restaurant):
                raise o.Refused(
                    f"Payment is one of: {', '.join(o.payment_methods(restaurant)) or 'none at the counter'}."
                )
            wanted = [item.model_dump() for item in items]
            lines = o.cart(load_menu(), wanted)
            total = o.order_total(lines)
            least = (restaurant.get("takeawaySettings") or {}).get("minimumPrice") or 0
            if total < least:
                raise o.Refused(f"The minimum order is {least:.2f} €; this one is {total:.2f} €.")
            preview = Preview(
                wanted,
                who,
                payment,
                comment.strip(),
                o.pickup_time(restaurant, pickup, now),
                pickup == "asap",
                [_summary(line) for line in lines],
                total,
                now,
            )
            changed = weeats.page_changed()
        code = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))
        previews[code] = preview
        warning = f"The ordering page changed since this server was checked against it. Safer to order on {SITE}"
        return {"confirmation": code, **_describe(preview), "before_sending": ASK_FIRST} | (
            {"warning": warning} if changed else {}
        )

    @mcp.tool(annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True))
    def place_order(confirmation: str) -> dict:
        """Send a previewed order to the restaurant, which starts cooking it. Call only after you showed the person that
        preview and they answered yes to sending it. Repeating the same confirmation never makes a second order."""
        with readable_errors(), sending:
            preview = previews.get(confirmation)
            if preview is None:
                raise o.Refused("Unknown confirmation. Call preview_order again.")
            if not preview.sent:
                if clock() - preview.made_at > PREVIEW_LASTS:
                    raise o.Refused(
                        "That preview is over 30 minutes old. Call preview_order again."
                        if preview.record is None
                        else "Too late to retry. Call the restaurant on 01 86 10 00 58 to ask if the order arrived."
                    )
                if preview.record is None:
                    preview.record = _final_record(preview)
                try:
                    weeats.create_order(confirmation, preview.record)
                except Unknown:
                    preview.may_have_arrived = True
                    raise
                except NotSent as error:
                    if preview.may_have_arrived:
                        # The platform may refuse a repeat because the first one is already there.
                        raise Unknown(str(error)) from error
                    raise
                preview.sent = True
            return {"placed": True, "order_number": preview.record["orderNbr"], **_describe(preview)}

    def _final_record(preview: Preview) -> dict:
        """Read the menu and hours again, and stop if the order is no longer the one that was shown."""
        restaurant, now = weeats.restaurant(), clock()
        o.check_open(restaurant)
        lines = o.cart(load_menu(), preview.items)
        if o.order_total(lines) != preview.total or [_summary(line) for line in lines] != preview.summary:
            raise o.Refused("The menu changed since the preview. Call preview_order again.")
        pickup = o.pickup_time(restaurant, "asap" if preview.asap else f"{preview.pickup:%Y-%m-%d %H:%M}", now)
        if pickup - preview.pickup > PREVIEW_LASTS:
            raise o.Refused(f"The earliest pickup is now {pickup:%Y-%m-%d %H:%M}. Call preview_order again.")
        preview.pickup = pickup
        accepts = bool((restaurant.get("settings") or {}).get("autoAcceptOrder"))
        return o.record(
            lines,
            preview.who,
            preview.payment,
            preview.comment,
            pickup,
            preview.asap,
            now,
            weeats.next_order_number(),
            accepts,
        )

    return mcp


class readable_errors:
    """Turn a refusal or a network failure into a message the agent can act on."""

    def __enter__(self) -> None:
        pass

    def __exit__(self, _kind, error, _trace) -> None:
        if isinstance(error, o.Refused):
            raise ToolError(str(error)) from error
        if isinstance(error, NotSent):
            raise ToolError(f"Not ordered: {error}. Order on {SITE} or call 01 86 10 00 58.") from error
        if isinstance(error, Unknown):
            raise ToolError(
                f"The order may or may not have arrived: {error}. Call place_order again with the same confirmation, "
                "which cannot order twice. If it keeps failing, call the restaurant on 01 86 10 00 58."
            ) from error
        if isinstance(error, httpx.HTTPError):
            raise ToolError(f"Could not read the menu from We-Eats ({error}). Nothing was ordered.") from error


def _dish(product: dict) -> dict:
    dish = {"product_id": product["id"], "name": product["name"].strip(), "price": product["unitPrice"]}
    if product.get("description"):
        dish["description"] = product["description"].strip()
    if reason := o.why_unavailable(product):
        dish["unavailable"] = reason
    groups = []
    for group in product["options"]:
        rules = o.group_rules(group)
        extras = [{"name": c["name"].strip(), "extra": c.get("unitPrice") or 0} for c in o.choices(group)]
        groups.append({"name": rules["name"], "min": rules["min"], "max": rules["max"], "choices": extras})
    return dish | ({"options": groups} if groups else {})


def _summary(line: dict) -> dict:
    options = [
        f"{n}x {c['name'].strip()}" if n > 1 else c["name"].strip() for g in line["groups"] for c, n in g["ticked"]
    ]
    return {
        "dish": line["product"]["name"].strip(),
        "quantity": line["quantity"],
        "options": options,
        "price": round(o.line_total(line), 2),
    }


def _describe(preview: Preview) -> dict:
    return {
        "lines": preview.summary,
        "total": round(preview.total, 2),
        "pickup": f"{preview.pickup:%A %Y-%m-%d %H:%M}" + (" (as soon as possible)" if preview.asap else ""),
        "pay_at_counter_by": preview.payment,
        "comment": preview.comment,
        "customer": preview.who,
        "restaurant": "Indien Curry King, 25 rue du Faubourg du Temple, 75010 Paris, 01 86 10 00 58",
    }


def main() -> None:
    build(WeEats()).run("stdio")


if __name__ == "__main__":
    main()
