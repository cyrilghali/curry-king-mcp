"""The MCP tools. An order takes two calls: preview_order shows it, place_order sends that same order."""

import os
import secrets
import string
import threading
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from importlib.metadata import version
from importlib.resources import files
from pathlib import Path
from typing import Annotated, Literal

import httpx
from mcp.server.apps import Apps, ResourceCsp
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.context import Context
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.mcpserver.resolve import Elicit, ElicitationResult, Resolve
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from curry_king import order as o
from curry_king import show
from curry_king.history import OrderLog, in_period, wrapped
from curry_king.people import LAST_ORDER, People
from curry_king.weeats import PHOTOS, SITE, NotSent, Restaurant, Unknown, WeEats, slug

HOME = Path.home() / ".config" / "curry-king-mcp"
CURRY_KING = "indiencurryking"
PREVIEW_LASTS = timedelta(minutes=30)
PICKUP_MAY_SLIP = timedelta(minutes=10)
MENU_LASTS = timedelta(minutes=10)
LARGEST_ORDER = 250
VIEW_DATA = "curry-king/view"
INSTRUCTIONS = """Orders takeaway from restaurants on We-Eats (order.we-eats.com). The default restaurant is Indien
Curry King in Paris; for another one, pass its ordering link. The person picks the food up and pays at the counter.

First order: when list_people shows nobody, ask for the first name, last name, email and phone to put on the order, and
how they like to pay, then call save_person. Tell them the details are saved only on this computer and go to the
restaurant with each order. Use only what they give you for this, never details you know from elsewhere.

"The usual" is the favourite called "usual". When someone has none, offer their "last order". When a person says they
love a meal or asks to keep it, call save_favourite.

Every order: call preview_order and show its result as it is. Nothing is sent until place_order, and a sent order starts
cooking and cannot be cancelled from here. The preview says how to get the person's yes: follow it every time."""
BOX_ASKS = (
    "Nothing is sent yet. Show the person this order. If they asked to order it, call place_order now: a box will ask "
    "them to approve it, and nothing is sent unless they do. If they only wanted to see it, stop here."
)
CHAT_ASKS = (
    "Nothing is sent yet. Show the person this order, ask 'Shall I send it?', and stop. Call place_order only after "
    "they answer yes to this preview; their first request is not that yes."
)

Payment = Literal["cash", "card", "meal_voucher"]
RestaurantLink = Annotated[
    str | None,
    Field(description=f"Ordering link, e.g. {SITE}sushi62, or its last part. Leave out for the default restaurant"),
]


class Item(BaseModel):
    dish: str = Field(description="Dish name from get_menu, or its id when two dishes share a name")
    quantity: int = Field(default=1, ge=1, le=50)
    options: list[str] = Field(default=[], description="Option names from get_menu, e.g. ['Coca Cola']")
    eater: str = Field(default="", description="Who eats it. Shown on the preview, not sent to the restaurant")


class Favourite(BaseModel):
    person: str | None = Field(default=None, description="Leave out when only one person is saved")
    name: str = Field(default="usual", description=f"The favourite's name, or '{LAST_ORDER}'")


class Approval(BaseModel):
    """No field to fill: approving the box is the yes."""


@dataclass
class Preview:
    restaurant: Restaurant
    person: str
    contact: dict
    items: list[dict]
    payment: str
    comment: str
    pickup: datetime
    asap: bool
    total: float
    lines: list[dict]
    where: dict
    made_at: datetime
    record: dict | None = None
    may_have_arrived: bool = False
    sent: bool = False
    first_pickup: datetime = field(init=False)

    def __post_init__(self) -> None:
        self.first_pickup = self.pickup


def now_in_paris() -> datetime:
    return datetime.now(o.PARIS)


def can_ask(ctx: Context) -> bool:
    """Whether this app can show the person a box to approve."""
    asks = ctx.client_capabilities and ctx.client_capabilities.elicitation
    # An app that names neither kind of question supports the form, the only kind older versions had.
    return bool(asks) and (asks.form is not None or asks.url is None)


def build(
    weeats: WeEats,
    home: Path = HOME,
    clock: Callable[[], datetime] = now_in_paris,
    default: str = CURRY_KING,
) -> MCPServer:
    apps = Apps()
    page = files("curry_king").joinpath("view.html").read_text()

    def view_of(tool: str) -> str:
        """The page for one tool. It knows the tool's name so it can ask again when an app drops its data."""
        uri = f"ui://curry-king/{tool}.html"
        apps.add_html_resource(
            uri,
            page.replace('data-tool=""', f'data-tool="{tool}"'),
            name=tool,
            csp=ResourceCsp(resource_domains=[PHOTOS]),
            prefers_border=False,
        )
        return uri

    people, log = People(home / "people.json"), OrderLog(home / "orders.jsonl")
    menus: dict[str, tuple[datetime, list[dict]]] = {}
    previews: dict[str, Preview] = {}
    sending = threading.Lock()

    def find_restaurant(link: str | None) -> Restaurant:
        found = weeats.restaurant(link or default)
        if found is None:
            raise o.Refused(f"No restaurant {link or default!r} on We-Eats. Use its ordering link, like {SITE}sushi62.")
        return found

    def live_menu(restaurant: Restaurant) -> list[dict]:
        sections = o.menu(*(restaurant.collection(name) for name in ("Category", "Product", "Rubric")))
        menus[restaurant.slug] = clock(), sections
        return sections

    def recent_menu(restaurant: Restaurant) -> list[dict]:
        read_at, sections = menus.get(restaurant.slug, (None, []))
        return sections if read_at and clock() - read_at < MENU_LASTS else live_menu(restaurant)

    @apps.tool(resource_uri=view_of("get_menu"), title="See the menu", annotations=ToolAnnotations(readOnlyHint=True))
    def get_menu(
        restaurant: RestaurantLink = None,
        category: Annotated[str | None, Field(description="Only this category, e.g. 'desserts'")] = None,
    ) -> CallToolResult:
        """The takeaway menu with photos, prices, options, pickup times and payment methods. Some apps show it as a
        picture menu by themselves; then point the person to it instead of repeating it. Elsewhere show the tables, or
        the part they asked about, and keep the photo links."""
        with readable_errors():
            chosen = find_restaurant(restaurant)
            details, now = chosen.details(), clock()
            sections = [
                {"category": s["name"].strip(), "dishes": [show.dish(p) for p in s["products"]]}
                for s in recent_menu(chosen)
            ]
            if category:
                wanted = [s for s in sections if o.plain(category) in o.plain(s["category"])]
                if not wanted:
                    names = ", ".join(s["category"] for s in sections)
                    raise o.Refused(f"No category {category!r}. The menu has: {names}.")
                sections = wanted
            view = {"kind": "menu", "restaurant": show.place(details), "payment": o.payment_methods(details)}
            try:
                o.check_open(details)
                view |= {
                    "taking_orders": True,
                    "earliest_pickup": show.when(o.earliest_pickup(details, now), now, False),
                    "pickup_times": o.describe_slots(o.pickup_slots(details, now)),
                }
            except o.Refused as reason:
                view |= {"taking_orders": False, "reason": str(reason)}
            view["menu"] = sections
        return _shown(show.menu_markdown(view), view)

    @apps.tool(
        resource_uri=view_of("preview_order"), title="Preview an order", annotations=ToolAnnotations(readOnlyHint=True)
    )
    def preview_order(
        ctx: Context,
        items: Annotated[list[Item], Field(description="Dishes to order")] = [],  # noqa: B006
        favourites: Annotated[list[Favourite], Field(description="Saved meals to add, for one or more people")] = [],  # noqa: B006
        person: Annotated[
            str | None, Field(description="Who picks the order up. Leave out when only one person is saved")
        ] = None,
        payment: Annotated[Payment | None, Field(description="Leave out to use how that person likes to pay")] = None,
        pickup: Annotated[
            str, Field(description="'asap', 'HH:MM' (next time it comes), or 'YYYY-MM-DD HH:MM'")
        ] = "asap",
        comment: Annotated[str, Field(description="Note to the kitchen, up to 120 characters")] = "",
        restaurant: RestaurantLink = None,
    ) -> CallToolResult:
        """Price an order and check it can be made. Sends nothing to the restaurant. Returns the order to show the
        person, and a confirmation code for place_order, valid 30 minutes."""
        with readable_errors():
            log.check_limit(clock())
            name, buyer = people.find(person)
            wanted, notes = [item.model_dump() for item in items], [" ".join(comment.split())]
            links = {slug(restaurant)} if restaurant else set()
            for favourite in favourites:
                eater, meal = people.favourite(favourite.person or person, favourite.name)
                wanted += [{**item, "eater": eater} if len(favourites) > 1 else item for item in meal["items"]]
                notes.append(meal["comment"])
                links.add(meal["restaurant"])
            if len(links) > 1:
                raise o.Refused(f"One order goes to one restaurant, and these are from {', '.join(sorted(links))}.")
            note = ". ".join(dict.fromkeys(n for n in notes if n))
            if len(note) > 120:
                raise o.Refused(f"The note to the kitchen is {len(note)} characters long; the most is 120: {note!r}.")

            chosen = find_restaurant(next(iter(links), None))
            details, now = chosen.details(), clock()
            o.check_open(details)
            accepted = o.payment_methods(details)
            pays = payment or buyer["payment"]
            if pays not in accepted:
                asked = f"{show.PAYS[pays]} is not accepted" if pays else "No payment method given"
                offered = ", ".join(accepted) or "none at the counter"
                raise o.Refused(f"{asked}. This restaurant takes: {offered}. Ask the person.")
            lines = o.cart(live_menu(chosen), wanted)
            total = o.order_total(lines)
            least = (details.get("takeawaySettings") or {}).get("minimumPrice") or 0
            if total < least:
                raise o.Refused(f"The minimum order is {least:.2f} €; this one is {total:.2f} €.")
            if total > LARGEST_ORDER:
                raise o.Refused(f"This order is {total:.2f} €. Above {LARGEST_ORDER} €, call the restaurant instead.")
            preview = Preview(
                restaurant=chosen,
                person=name,
                contact=buyer["contact"],
                items=_by_id(wanted, lines),
                payment=pays,
                comment=note,
                pickup=o.pickup_time(details, pickup, now),
                asap=pickup == "asap",
                total=total,
                lines=_lines(lines, wanted),
                where=show.place(details),
                made_at=now,
            )
            changed = chosen.page_changed()
        code = "".join(secrets.choice(string.ascii_letters + string.digits) for _ in range(20))
        previews[code] = preview
        view = _describe(preview, code, "Your order, not sent yet")
        steps = [f"Confirmation code: {code}", BOX_ASKS if can_ask(ctx) else CHAT_ASKS]
        if changed:
            steps.append(f"Tell them the ordering page changed since this was checked. Safer to order on {chosen.site}")
        return _shown(show.order_markdown(view), view, *steps)

    @apps.tool(resource_uri=view_of("wrapped_orders"), title="Wrapped", annotations=ToolAnnotations(readOnlyHint=True))
    def wrapped_orders(
        person: Annotated[str | None, Field(description="Whose orders. Leave out for everyone's together")] = None,
        period: Literal["this month", "this year", "last year", "all time"] = "this year",
    ) -> CallToolResult:
        """Fun statistics on the orders sent from here, like a yearly music recap: top dishes, money spent, favourite
        day, longest streak and what kind of customer it makes them. Read from this computer only."""
        with readable_errors():
            name = people.find(person)[0] if person else None
            orders = [order for order in in_period(log.arrived(), period, clock()) if name in (None, order["person"])]
            if not orders:
                raise o.Refused(f"No orders {period} for {name or 'anyone'} yet. They count once sent from here.")
        view = {"kind": "wrapped", "person": name, "period": period, **wrapped(orders)}
        return _shown(show.wrapped_markdown(view), view)

    mcp = MCPServer(
        "curry-king",
        title="Curry King",
        version=version("curry-king-mcp"),
        instructions=INSTRUCTIONS,
        extensions=[apps],
    )

    def approval(confirmation: str, ctx: Context) -> Approval | Elicit[Approval]:
        """Ask the person before every try, when the app can. Only a call that sends nothing goes unasked."""
        preview = previews.get(confirmation)
        if preview is None or preview.sent or not can_ask(ctx):
            return Approval()
        return Elicit(show.question(_describe(preview, confirmation, "")), Approval)

    @mcp.tool(
        title="Send an order",
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True),
        meta={"ui": {"visibility": ["model"]}},
    )
    def place_order(
        confirmation: str, answer: Annotated[ElicitationResult[Approval], Resolve(approval)]
    ) -> CallToolResult:
        """Send a previewed order to the restaurant, which starts cooking it. Call only after you showed the person that
        preview and got their yes the way it says. Repeating the same confirmation never makes a second order."""
        with readable_errors(), sending:
            preview = previews.get(confirmation)
            if preview is None:
                raise o.Refused(_gone(log.state(confirmation)))
            if answer.action != "accept" and not preview.sent:
                raise o.Refused(
                    "Not sent: the person did not approve it. Ask what they want to change."
                    if preview.record is None
                    else f"Not sent again. The first try may have arrived. {_call(preview)} to ask."
                )
            if not preview.sent:
                _send(preview, confirmation)
            number = preview.record["orderNbr"]
        view = _describe(preview, confirmation, f"Order {number} is sent")
        phone = preview.where["phone"]
        cancel = f"To change or cancel it, call the restaurant{f' on {phone}' if phone else ''}."
        return _shown(show.order_markdown(view), view, cancel)

    def _send(preview: Preview, code: str) -> None:
        """`preview.record` stays set only while the order may be in the kitchen. A retry then sends that same record;
        in every other case the order goes through all the checks again."""
        now = clock()
        if now - preview.made_at > PREVIEW_LASTS:
            raise o.Refused(
                "That preview is over 30 minutes old. Call preview_order again."
                if preview.record is None
                else f"Too late to retry. {_call(preview)} to ask if the order arrived."
            )
        if preview.record is None:
            people.find(preview.person)  # Another agent may have been told to forget them.
            order = {
                "person": preview.person,
                "restaurant": preview.where["name"],
                # Who eats what stays out: `forget` could not find a name typed in passing.
                "lines": [{k: v for k, v in line.items() if k != "for"} for line in preview.lines],
                "total": preview.total,
                "payment": preview.payment,
                "pickup": preview.pickup.isoformat(),
            }
            log.reserve(code, now, order)
            try:
                preview.record = _final_record(preview)
            except Exception:
                log.settle(code, arrived=False)
                raise
        try:
            preview.restaurant.create_order(code, preview.record)
        except Unknown as error:
            preview.may_have_arrived = True
            raise Unknown(f"{error}. If it keeps failing: {_call(preview)}") from error
        except NotSent as error:
            if preview.may_have_arrived:
                # The platform may refuse a repeat because the first one is already there.
                raise Unknown(f"{error}. If it keeps failing: {_call(preview)}") from error
            preview.record = None
            log.settle(code, arrived=False)
            raise
        preview.sent = True
        eaten = [{**item, "eater": ""} for item in preview.items]
        meal = {"restaurant": preview.restaurant.slug, "items": eaten, "comment": preview.comment}
        # The order is in the kitchen: a full disk must not make it look like it failed.
        with suppress(OSError, ValueError, o.Refused):
            log.settle(code, arrived=True)
            people.remember_order(preview.person, meal)

    def _final_record(preview: Preview) -> dict:
        """Read the menu and hours again, and stop if the order is no longer the one that was shown."""
        details, now = preview.restaurant.details(), clock()
        o.check_open(details)
        if preview.payment not in o.payment_methods(details):
            raise o.Refused("The restaurant no longer takes that payment method. Call preview_order again.")
        lines = o.cart(live_menu(preview.restaurant), preview.items)
        if o.order_total(lines) != preview.total or _lines(lines, preview.items) != preview.lines:
            raise o.Refused("The menu changed since the preview. Call preview_order again.")
        pickup = o.pickup_time(details, "asap" if preview.asap else f"{preview.pickup:%Y-%m-%d %H:%M}", now)
        if pickup - preview.first_pickup > PICKUP_MAY_SLIP:
            raise o.Refused(f"The earliest pickup is now {pickup:%Y-%m-%d %H:%M}. Call preview_order again.")
        preview.pickup = pickup
        accepts = bool((details.get("settings") or {}).get("autoAcceptOrder"))
        return o.record(
            lines,
            preview.contact,
            preview.payment,
            preview.comment,
            pickup,
            preview.asap,
            now,
            preview.restaurant.next_order_number(),
            accepts,
        )

    @mcp.tool(title="See who is saved", annotations=ToolAnnotations(readOnlyHint=True), structured_output=False)
    def list_people() -> str:
        """Who is saved on this computer, how they like to pay, their favourites and their last order."""
        with readable_errors():
            saved = people.all()
        if not saved:
            return "Nobody is saved yet. Ask for first name, last name, email and phone, then call save_person."
        return "\n\n".join(_card(name, person) for name, person in saved.items())

    @mcp.tool(
        title="Save a person",
        structured_output=False,
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True),
    )
    def save_person(
        name: Annotated[str, Field(description="What to call them here, usually their first name")],
        first_name: str | None = None,
        last_name: str | None = None,
        email: str | None = None,
        phone: Annotated[str | None, Field(description="French phone number")] = None,
        favourite_payment: Payment | None = None,
    ) -> str:
        """Save someone who orders, in a file on this computer. Nothing is sent until an order is placed. The restaurant
        needs the first four details. Ask the person for any they did not give; never guess one. To change a saved
        person, give only what changes."""
        contact = {"first_name": first_name, "last_name": last_name, "email": email, "phone": phone}
        with readable_errors():
            key, person = people.save(name, contact, favourite_payment)
        who = person["contact"]
        return f"Saved {who['firstname']} {who['lastname']}, {who['email']}, {who['phone']}.\n\n{_card(key, person)}"

    @mcp.tool(
        title="Save a favourite meal",
        structured_output=False,
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True),
    )
    def save_favourite(
        items: list[Item],
        person: Annotated[str | None, Field(description="Leave out when only one person is saved")] = None,
        name: Annotated[str, Field(description="What to call the meal")] = "usual",
        comment: Annotated[str, Field(max_length=120, description="Note to the kitchen")] = "",
        restaurant: RestaurantLink = None,
    ) -> str:
        """Save a person's favourite meal, to order it later by name. Replaces the one with the same name. Works while
        the restaurant is closed, and orders nothing."""
        with readable_errors():
            chosen = find_restaurant(restaurant)
            wanted = [{**item.model_dump(), "eater": ""} for item in items]
            lines = o.cart(recent_menu(chosen), wanted)
            kept = _by_id(wanted, lines)
            owner = people.save_favourite(
                person, name, {"restaurant": chosen.slug, "items": kept, "comment": " ".join(comment.split())}
            )
        return f"Saved for {owner}: {name}, {_meal(kept)} ({show.euros(o.order_total(lines))} today)."

    @mcp.tool(
        title="Forget someone or a favourite",
        structured_output=False,
        annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True),
    )
    def forget(
        person: str,
        favourite: Annotated[
            str | None, Field(description="Only this favourite. Leave out to remove the person and all their details")
        ] = None,
    ) -> str:
        """Delete a saved favourite, or a person with everything saved about them, from this computer."""
        with readable_errors():
            name = people.forget(person, favourite)
            if favourite is None:
                log.forget(name)
                for code in [code for code, preview in previews.items() if preview.person == name]:
                    del previews[code]
        return f"Forgot {name}'s {favourite}." if favourite else f"Forgot {name} and everything saved about them."

    @mcp.prompt(title="See the menu")
    def menu() -> str:
        """Show today's menu."""
        return "Show me the menu with get_menu, then ask what I would like."

    @mcp.prompt(title="Order the usual")
    def usual(person: str = "") -> str:
        """Order someone's usual meal."""
        return f"I want to order the usual{f' for {person}' if person else ''}, as soon as possible."

    @mcp.prompt(title="Save my details")
    def setup() -> str:
        """Save who you are, how you pay and your favourite meal."""
        return (
            "Set me up for ordering: ask for my first name, last name, email, phone and how I like to pay, and save "
            "them. Then ask what my usual meal is and save it as my favourite."
        )

    @mcp.prompt(title="Your year in curry")
    def recap(person: str = "") -> str:
        """Fun statistics on your orders."""
        return f"Show the wrapped of{f' {person}' if person else ' all our orders'} for this year."

    return mcp


def _describe(preview: Preview, code: str, title: str) -> dict:
    return {
        "kind": "order",
        "title": title,
        "reference": code[:6],
        "restaurant": preview.where,
        "lines": preview.lines,
        "total": round(preview.total, 2),
        "pickup": show.when(preview.pickup, preview.made_at, preview.asap),
        "payment": preview.payment,
        "comment": preview.comment,
        "name": f"{preview.contact['firstname']} {preview.contact['lastname']}",
    }


def _gone(state: str | None) -> str:
    """What to say about a confirmation this server no longer holds, usually because it restarted."""
    if state == "yes":
        return "That order was already sent. Do not send it again."
    if state == "maybe":
        return (
            "That order may already be in the kitchen: its answer was lost. Do not preview it again before the person "
            "has called the restaurant to ask."
        )
    return "Unknown confirmation. Call preview_order again."


def _call(preview: Preview) -> str:
    return f"Call the restaurant on {preview.where['phone']}" if preview.where["phone"] else "Go to the restaurant"


def _lines(lines: list[dict], items: list[dict]) -> list[dict]:
    return [show.line(line, item["eater"]) for line, item in zip(lines, items, strict=True)]


def _by_id(items: list[dict], lines: list[dict]) -> list[dict]:
    """The id still finds a dish after the restaurant renames it; the label is for people."""
    return [
        {**item, "dish": line["product"]["id"], "label": line["product"]["name"].strip()}
        for item, line in zip(items, lines, strict=True)
    ]


def _meal(items: list[dict]) -> str:
    return ", ".join(
        f"{item['quantity']} × {item['label']}" + (f" ({', '.join(item['options'])})" if item["options"] else "")
        for item in items
    )


def _card(name: str, person: dict) -> str:
    meals = person["favourites"] | ({LAST_ORDER: person["last_order"]} if person["last_order"] else {})
    rows = [f"**{name}**", f"- Pays by {show.PAYS[person['payment']] if person['payment'] else '(ask, not saved)'}"]
    for title, meal in meals.items():
        note = f", note: {meal['comment']}" if meal["comment"] else ""
        rows.append(f"- {title}: {_meal(meal['items'])}{note}, from {SITE}{meal['restaurant']}")
    return "\n".join(rows)


def _shown(markdown: str, view: dict, *steps: str) -> CallToolResult:
    """Text only: an app that gets structured data shows the model that, and drops the text."""
    text = "\n\n".join([markdown, *(["---", *steps] if steps else [])])
    return CallToolResult(content=[TextContent(type="text", text=text)], _meta={VIEW_DATA: view})


class readable_errors:
    """Turn a refusal or a network failure into a message the agent can act on."""

    def __enter__(self) -> None:
        pass

    def __exit__(self, _kind, error, _trace) -> None:
        if isinstance(error, o.Refused):
            raise ToolError(str(error)) from error
        if isinstance(error, NotSent):
            raise ToolError(f"Not ordered: {error}. Order on the restaurant's page or call them.") from error
        if isinstance(error, Unknown):
            raise ToolError(
                f"The order may or may not have arrived: {error}. Call place_order again with the same confirmation, "
                "which cannot order twice."
            ) from error
        if isinstance(error, httpx.HTTPError):
            raise ToolError(f"Could not read the menu from We-Eats ({error}). Nothing was ordered.") from error
        if isinstance(error, OSError):
            raise ToolError(
                f"Could not use the files on this computer ({error}). This try sent nothing. If an earlier try of this "
                "order got no clear answer, the person should call the restaurant before a new one."
            ) from error


def main() -> None:
    build(WeEats(), default=os.environ.get("CURRY_KING_RESTAURANT") or CURRY_KING).run("stdio")


if __name__ == "__main__":
    main()
