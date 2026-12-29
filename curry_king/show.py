"""What the person sees: the menu and the order as data for the view, and the same as Markdown for a plain chat."""

from __future__ import annotations

from datetime import datetime

from curry_king import order as o
from curry_king.weeats import PHOTOS

PAYS = {"cash": "cash", "card": "card", "meal_voucher": "meal voucher"}
PHOTOS_SHOWN = 100


def euros(price: float) -> str:
    return f"{price:.2f} €"


def photo(product: dict) -> str | None:
    """The dish photo without its long access token, which the platform does not ask for."""
    image = product.get("image") or {}
    path = image.get("path") or ""
    if image.get("enable") is False or not path.startswith(PHOTOS + "/"):
        return None
    return path.split("?")[0] + "?alt=media"


def place(restaurant: dict) -> dict:
    info = restaurant.get("informations") or {}
    town = f"{info.get('postalCode') or ''} {info.get('city') or ''}".strip()
    return {
        "name": (info.get("name") or "").strip(),
        "address": ", ".join(part for part in ((info.get("address") or "").strip(), town) if part),
        "phone": (info.get("phone") or "").strip(),
        "site": restaurant["site"],
        "message": ((restaurant.get("takeawaySettings") or {}).get("customMessage") or "").strip(),
    }


def dish(product: dict) -> dict:
    groups = []
    for group in product["options"]:
        rules = o.group_rules(group)
        extras = [{"name": c["name"].strip(), "extra": c.get("unitPrice") or 0} for c in o.choices(group)]
        groups.append({"name": rules["name"].strip(), "min": rules["min"], "max": rules["max"], "choices": extras})
    return {
        "id": product["id"],
        "name": product["name"].strip(),
        "price": product["unitPrice"],
        "description": (product.get("description") or "").strip(),
        "photo": photo(product),
        "unavailable": o.why_unavailable(product),
        "options": groups,
    }


def line(ordered: dict, eater: str) -> dict:
    options = [
        f"{n}x {c['name'].strip()}" if n > 1 else c["name"].strip() for g in ordered["groups"] for c, n in g["ticked"]
    ]
    return {
        "dish": ordered["product"]["name"].strip(),
        "description": (ordered["product"].get("description") or "").strip(),
        "quantity": ordered["quantity"],
        "options": options,
        "price": round(o.line_total(ordered), 2),
        "for": eater,
        "photo": photo(ordered["product"]),
    }


def when(pickup: datetime, now: datetime, asap: bool) -> str:
    days = (pickup.date() - now.date()).days
    day = {0: "today", 1: "tomorrow"}.get(days, f"{pickup:%A %d %B}")
    return f"{day} at {pickup:%H:%M}" + (" (as soon as possible)" if asap else "")


# --- Markdown


def _cell(text: str) -> str:
    return " ".join(text.replace("|", "/").split())


def _linked(name: str, url: str | None) -> str:
    name = _cell(name).replace("[", "(").replace("]", ")")
    return f"[{name}]({url})" if url else name


def _rule(group: dict) -> str:
    least, most = group["min"], group["max"]
    if least and least == most:
        return f"choose {least}"
    if least:
        return f"choose {least} to {most}" if most else f"choose at least {least}"
    return f"optional, up to {most}" if most else "optional"


def _options(groups: list[dict]) -> str:
    return "; ".join(
        f"{_cell(g['name'])} ({_rule(g)}): "
        + ", ".join(_cell(c["name"]) + (f" +{euros(c['extra'])}" if c["extra"] else "") for c in g["choices"])
        for g in groups
    )


def menu_markdown(view: dict) -> str:
    """The menu as tables. Each dish name links to its photo; option lists that repeat are written once."""
    where, sections = view["restaurant"], view["menu"]
    status = (
        f"Open. Earliest pickup {view['earliest_pickup']}. Pickup times: {view['pickup_times']}."
        if view["taking_orders"]
        else f"Closed for orders: {view['reason']}"
    )
    lines = [f"# {where['name']}", " · ".join(p for p in (where["address"], where["phone"]) if p), "", status]
    lines += [f"Pay at the counter: {', '.join(PAYS[p] for p in view['payment']) or 'not offered'}."]
    if where["message"]:
        lines += ["", "Message from the restaurant: " + _cell(where["message"])]
    dishes = [d for s in sections for d in s["dishes"]]
    names = [o.plain(d["name"]) for d in dishes]
    with_photos = len(dishes) <= PHOTOS_SHOWN
    notes: dict[str, str] = {}
    for section in sections:
        lines += ["", f"## {_cell(section['category'])}", "", "| Dish | Price | About |", "|---|--:|---|"]
        for d in section["dishes"]:
            about = [_cell(d["description"])] if d["description"] else []
            if d["unavailable"]:
                about.insert(0, f"**{d['unavailable']}**")
            if names.count(o.plain(d["name"])) > 1:
                about.append(f"id `{d['id']}`")
            if d["options"]:
                about.append("options " + notes.setdefault(_options(d["options"]), f"[{len(notes) + 1}]"))
            name = _linked(d["name"], d["photo"] if with_photos else None)
            lines.append(f"| {name} | {euros(d['price'])} | {' · '.join(about)} |")
    if notes:
        lines += ["", "**Options**", ""] + [f"- {number} {text}" for text, number in notes.items()]
    if not with_photos:
        lines += ["", "Ask get_menu for one category to get photo links."]
    return "\n".join(lines)


def order_markdown(view: dict) -> str:
    where = view["restaurant"]
    eaters = any(row["for"] for row in view["lines"])
    head = ("| | Dish | For | Price |", "|--:|---|---|--:|") if eaters else ("| | Dish | Price |", "|--:|---|--:|")
    rows = []
    for row in view["lines"]:
        name = _linked(row["dish"], row["photo"]) + (
            f"<br>{_cell(', '.join(row['options']))}" if row["options"] else ""
        )
        rows.append(
            " | ".join([f"| {row['quantity']} ×", name, *([row["for"]] if eaters else []), euros(row["price"])]) + " |"
        )
    total = " | ".join(["|", "**Total**", *([""] if eaters else []), f"**{euros(view['total'])}**"]) + " |"
    facts = [
        f"**{view['title']}**",
        "",
        f"**Pickup** {view['pickup']}, {where['name']}, {where['address']}",
        f"**Name** {view['name']}",
        f"**Pay at the counter** {PAYS[view['payment']]}",
    ]
    if view["comment"]:
        facts.append(f"**Note to the kitchen** {_cell(view['comment'])}")
    return "\n".join(["  \n".join(facts), "", *head, *rows, total])


def question(view: dict) -> str:
    """The whole order as plain text, for the confirmation box."""
    rows = [
        f"{row['quantity']} × {row['dish']}"
        + (f" ({', '.join(row['options'])})" if row["options"] else "")
        + f", {euros(row['price'])}"
        for row in view["lines"]
    ]
    where = view["restaurant"]
    return "\n".join(
        " ".join(row.split())
        for row in [
            f"Send this order to {where['name']}? The kitchen starts cooking at once.",
            "",
            *rows,
            f"Total {euros(view['total'])}, {PAYS[view['payment']]} at the counter",
            *([f"Note: {view['comment']}"] if view["comment"] else []),
            f"Pickup {view['pickup']}, for {view['name']}",
            f"Preview {view['reference']}",
        ]
    )


def wrapped_markdown(view: dict) -> str:
    count, kind = view["orders"], view["type"]
    top = max(dish["times"] for dish in view["top"])
    rows = [
        f"| {_linked(dish['dish'], dish['photo'])} | {'█' * max(1, round(12 * dish['times'] / top))} {dish['times']} |"
        for dish in view["top"]
    ]
    facts = [
        f"**{count} order{'s' * (count > 1)}**, {view['dishes']} dishes, **{euros(view['spent'])}**",
        f"Your moment: **{view['day']}, around {view['hour']}:00**",
        f"Biggest order: {euros(view['biggest']['total'])} on {view['biggest']['on']}",
        f"Longest streak: {view['weeks_in_a_row']} week{'s' * (view['weeks_in_a_row'] > 1)} in a row",
        *([f"Naans: {view['naans']}"] if view["naans"] else []),
        f"From {', '.join(view['restaurants'])}",
    ]
    whose = f"{view['person']}'s" if view["person"] else "Everyone's"
    return "\n".join(
        [
            f"# {whose} curry wrapped, {view['period']}",
            "",
            f"## {kind['name']}",
            kind["why"],
            "",
            *(f"- {fact}" for fact in facts),
            "",
            "| Top dishes | Times |",
            "|---|---|",
            *rows,
        ]
    )
