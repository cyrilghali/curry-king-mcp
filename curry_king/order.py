"""What can be ordered, when it can be picked up, and the order record exactly as the web page writes it.

The record's oddities are the page's own (a line total leaves its options out, "20": 0 is always in vatDetail).
tests/fixtures/site_orders.json holds what the page's code produced; keep the two equal.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable
from datetime import datetime, timedelta
from difflib import get_close_matches
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")
TAKEAWAY = 1
PAYMENTS = {"cash": 1, "card": 2, "meal_voucher": 3}
SLOT = timedelta(minutes=15)


class Refused(Exception):
    """The request cannot be ordered as asked; the message says what to change."""


# --- menu


def menu(categories: list[dict], products: list[dict], rubrics: list[dict]) -> list[dict]:
    """The page's takeaway menu: categories in order, each with its products and their option groups."""
    by_id = {r["id"]: r for r in rubrics}
    shown = [
        c
        for c in categories
        if c.get("status") == 1
        and c.get("enable") is not False
        and not c.get("internal")
        and c.get("displayApp") is not False
    ]
    result = []
    for category in sorted(shown, key=lambda c: c.get("index") or c.get("order") or 0):
        items = [p for p in products if p.get("categoryId") == category["id"] and _offered(p)]
        items.sort(key=lambda p: p.get("index") or p.get("order") or 0)
        result.append({**category, "products": [{**p, "options": _option_groups(p, by_id)} for p in items]})
    return [c for c in result if c["products"]]


def _offered(product: dict) -> bool:
    takeaway = (product.get("display") or {}).get("takeaway")
    shown = product.get("displayApp", True) if takeaway is None else takeaway
    return product.get("enable") is not False and bool(shown)


def _option_groups(product: dict, rubrics: dict[str, dict]) -> list[dict]:
    return [rubrics[r] for r in product.get("rubrics") or [] if r in rubrics] or product.get("rubric") or []


def _first(record: dict, *keys: str, default: object = None) -> object:
    return next((record[k] for k in keys if record.get(k) is not None), default)


def group_rules(group: dict) -> dict:
    required = bool(_first(group, "necessary", "required", default=False))
    least = int(_first(group, "selectMin", "min", default=0))
    return {
        "name": _first(group, "rubricName", "name", default=""),
        "min": max(least, 1) if required else 0,
        "max": int(_first(group, "selectMax", "max", default=0)),
        "repeatable": bool(group.get("allowSameMultiple")),
    }


def choices(group: dict) -> list[dict]:
    return [o for o in group.get("data") or [] if o.get("displayApp") is not False and o.get("canOrder") is not False]


def why_unavailable(product: dict) -> str | None:
    if product.get("canOrder") is False:
        return "sold out"
    hours = product.get("availability")
    if hours and not hours.get("always"):
        return "served only at certain hours, which this server does not read"
    if (product.get("takeawayDiscount") or {}).get("discount") or product.get("discount"):
        return "on a discount this server does not price"
    return None


# --- cart


def cart(sections: list[dict], items: list[dict]) -> list[dict]:
    """Match each requested item to the menu and tick its options."""
    if not items:
        raise Refused("The order is empty.")
    products = [p for s in sections for p in s["products"]]
    return [_line(find_dish(products, item["dish"]), item) for item in items]


def plain(name: str) -> str:
    """`Crème brûlée 🍮` and `creme brulee` are the same dish to someone ordering it."""
    letters = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return " ".join(re.findall(r"[a-z0-9]+", letters.lower())) or name.strip()


def find_dish(products: list[dict], wanted: str) -> dict:
    """A dish by id, or by name when only one dish has it."""
    if found := next((p for p in products if p["id"] == wanted), None):
        return found
    named = [p for p in products if plain(p["name"]) == plain(wanted)]
    if len(named) == 1:
        return named[0]
    if named:
        choices = "; ".join(f"{p['id']} at {p['unitPrice']:.2f} € {p.get('description') or ''}".strip() for p in named)
        raise Refused(f"Several dishes are called {wanted!r}. Use the id of the right one: {choices}.")
    names = {plain(p["name"]): p["name"].strip() for p in products}
    close = [names[n] for n in get_close_matches(plain(wanted), names, n=4, cutoff=0.5)]
    close += [n for key, n in names.items() if plain(wanted) in key and n not in close][:4]
    hint = f"Close names: {', '.join(close)}." if close else "Take the name from get_menu."
    raise Refused(f"No dish {wanted!r} on the menu. {hint}")


def _line(product: dict, item: dict) -> dict:
    name = product["name"].strip()
    if reason := why_unavailable(product):
        raise Refused(f"{name} cannot be ordered: {reason}.")
    if not 1 <= item["quantity"] <= 50:
        raise Refused(f"{name}: quantity must be between 1 and 50.")

    wanted = [o.strip().casefold() for o in item.get("options") or []]
    groups = []
    for group in product["options"]:
        rules = group_rules(group)
        ticked = []
        for option in choices(group):
            count = wanted.count(option["name"].strip().casefold())
            if not count:
                continue
            if count > 1 and not rules["repeatable"]:
                raise Refused(f"{name}: {option['name'].strip()} can be chosen only once.")
            wanted = [w for w in wanted if w != option["name"].strip().casefold()]
            ticked.append((option, count))
        total = sum(count for _, count in ticked)
        names = ", ".join(o["name"].strip() for o in choices(group))
        if total < rules["min"]:
            raise Refused(f"{name}: choose at least {rules['min']} of {rules['name']}: {names}.")
        if rules["max"] and total > rules["max"]:
            raise Refused(f"{name}: choose at most {rules['max']} of {rules['name']}: {names}.")
        groups.append({"name": rules["name"], "repeatable": rules["repeatable"], "ticked": ticked})
    if wanted:
        raise Refused(f"{name} has no option {', '.join(wanted)}. See its options in get_menu.")
    return {"product": product, "quantity": item["quantity"], "groups": groups}


def _paid_options(line: dict) -> list[tuple[dict, int]]:
    return [(o, n) for g in line["groups"] for o, n in g["ticked"] if (o.get("unitPrice") or 0) > 0]


def line_total(line: dict, price: str = "unitPrice") -> float:
    total = line["quantity"] * line["product"][price]
    for option, count in _paid_options(line):
        total += line["quantity"] * option[price] * count
    return total


def order_total(lines: list[dict], price: str = "unitPrice") -> float:
    return _running_total(line_total(line, price) for line in lines)


def _running_total(amounts: Iterable[float]) -> float:
    """Added one by one like the page does. sum() corrects rounding on the way and ends a hair apart."""
    total = 0
    for amount in amounts:
        total += amount
    return total


# --- pickup


def check_open(restaurant: dict) -> None:
    settings, takeaway = restaurant.get("settings") or {}, restaurant.get("takeawaySettings") or {}
    if (restaurant.get("state") or {}).get("canOrder") is not True or not settings.get("takeaway"):
        raise Refused("The restaurant is not taking takeaway orders right now.")
    if settings.get("externalSource") or takeaway.get("discount"):
        raise Refused(
            f"This restaurant uses a menu source or a discount that is not supported. Order on {restaurant['site']}"
        )


def payment_methods(restaurant: dict) -> list[str]:
    takeaway = restaurant.get("takeawaySettings") or {}
    accepted = takeaway.get("localPaymentMethods") or [] if takeaway.get("localPayment") else []
    return [name for name, code in PAYMENTS.items() if code in accepted]


def _preparation(restaurant: dict) -> timedelta:
    minutes = (restaurant.get("takeawaySettings") or {}).get("prepTime") or 0
    return timedelta(minutes=minutes if minutes > 0 else 15)


def _windows(restaurant: dict, day: datetime) -> list[tuple[datetime, datetime]]:
    takeaway = restaurant.get("takeawaySettings") or {}
    closed = {datetime.fromisoformat(d).astimezone(PARIS).date() for d in takeaway.get("closedDates") or []}
    week = (restaurant.get("settings") or {}).get("orderSchedule") or []
    if day.date() in closed or day.weekday() >= len(week):
        return []

    def at(clock: str) -> datetime:
        hour, minute = map(int, clock.split(":"))
        return day.replace(hour=hour, minute=minute, second=0, microsecond=0)

    ranges = [span.split("-") for span in (week[day.weekday()] or {}).get("dailySchedule") or []]
    return sorted((at(start), at(end)) for start, end in ranges)


def earliest_pickup(restaurant: dict, now: datetime) -> datetime:
    """The page reads the hours in their stored order, so after midnight it offers 11:00 before 00:45. Sorted here."""
    ready = (now + _preparation(restaurant)).replace(second=0, microsecond=0)
    for day in (now, now + timedelta(days=1)):
        for start, end in _windows(restaurant, day):
            if ready <= end:
                return max(ready, start)
    raise Refused("The restaurant has no pickup time today or tomorrow.")


def pickup_slots(restaurant: dict, now: datetime) -> list[datetime]:
    """The quarter hours the page lets you pick, today and tomorrow."""
    ready = now + _preparation(restaurant)
    slots = []
    for day in (now, now + timedelta(days=1)):
        for slot, end in _windows(restaurant, day):
            while slot <= end:
                if slot + timedelta(seconds=59) >= ready:
                    slots.append(slot)
                slot += SLOT
    return slots


def pickup_time(restaurant: dict, wanted: str, now: datetime) -> datetime:
    """`asap`, `HH:MM` for the next time the clock shows it, or `YYYY-MM-DD HH:MM`."""
    preorder = (restaurant.get("takeawaySettings") or {}).get("preOrder", True)
    if wanted == "asap":
        earliest = earliest_pickup(restaurant, now)
        if not preorder and earliest - now > _preparation(restaurant) + SLOT:
            raise Refused(f"Orders open again for a pickup at {earliest:%H:%M on %d/%m}.")
        return earliest
    if not preorder:
        raise Refused("The restaurant takes orders for as soon as possible only.")
    slots = pickup_slots(restaurant, now)
    if re.fullmatch(r"\d{1,2}:\d\d", wanted):
        match = [s for s in slots if f"{s:%H:%M}" == wanted.zfill(5)]
    else:
        match = [s for s in slots if f"{s:%Y-%m-%d %H:%M}" == wanted]
    if match:
        return match[0]
    raise Refused(f"No pickup at {wanted!r}. Use 'asap', or a quarter hour in: {describe_slots(slots)}.")


def describe_slots(slots: list[datetime]) -> str:
    runs: list[list[datetime]] = []
    for slot in slots:
        if runs and slot - runs[-1][-1] == SLOT and slot.date() == runs[-1][-1].date():
            runs[-1].append(slot)
        else:
            runs.append([slot])
    return ", ".join(f"{run[0]:%Y-%m-%d %H:%M} to {run[-1]:%H:%M}" for run in runs) or "none"


# --- customer


def customer(first_name: str, last_name: str, email: str, phone: str) -> dict:
    digits = re.sub(r"[\s.\-()]", "", phone)
    match = re.fullmatch(r"(?:\+33|0033)?0?([1-9])(\d\d)(\d\d)(\d\d)(\d\d)", digits)
    if not match:
        raise Refused(f"{phone!r} is not a French phone number.")
    given = {"firstname": first_name, "lastname": last_name, "email": email}
    fields = {key: " ".join(value.split()) for key, value in given.items()}
    if not all(fields.values()) or "@" not in email:
        raise Refused("The restaurant needs a first name, a last name and an email address.")
    return {**fields, "phone": "+33 " + " ".join(match.groups())}


# --- record


def record(
    lines: list[dict],
    who: dict,
    payment: str,
    comment: str,
    pickup: datetime,
    asap: bool,
    now: datetime,
    number: int,
    auto_accept: bool,
) -> dict:
    """Every field of the page's order except createdAt and confirmedAt, which the database stamps."""
    total, net = order_total(lines), order_total(lines, "unitPriceHT")
    vat_total = _running_total(line_total(line) - line_total(line, "unitPriceHT") for line in lines)
    return {
        "paymentIntentId": None,
        "isPaid": False,
        "isClosed": False,
        "paidAt": None,
        "orderType": TAKEAWAY,
        "comment": comment,
        "cartOption": [],
        "products": [_record_line(line) for line in lines],
        "productNbr": sum(line["quantity"] for line in lines),
        "pickUpTime": f"{pickup:%H:%M}" if pickup.date() == now.date() else f"{pickup:%d/%m %H:%M}",
        "canceledReason": 0,
        "customerNbr": 0,
        "onlinePayment": False,
        "orderNbr": number,
        "status": 2 if auto_accept else 1,
        "table": "",
        "discountTotal": 0,
        "discountCoupon": 0,
        "subtotal": total,
        "discount": 0,
        "total": total,
        "totalHT": net,
        "totalVat": vat_total,
        "vatDetail": _vat_detail(lines),
        "additionalFee": {"total": 0, "totalHT": 0, "totalVat": 0, "vat": 20},
        "asap": asap,
        "customer": {
            "id": "",
            **who,
            "address": "",
            "addressComplement": "",
            "postal": "",
            "city": "",
            "deviceFcmToken": None,
        },
        "coupon": None,
        "payments": [],
        "selectedPayment": PAYMENTS[payment],
    }


def _record_line(line: dict) -> dict:
    product, quantity = line["product"], line["quantity"]
    total, net = quantity * product["unitPrice"], quantity * product["unitPriceHT"]
    result = {
        "id": product["id"],
        "quantity": quantity,
        "name": product["name"],
        "description": product.get("description") or "",
        "comment": "",
        "unitPrice": product["unitPrice"],
        "unitPriceHT": product["unitPriceHT"],
        "discount": None,
        "tableDiscount": product.get("tableDiscount"),
        "takeawayDiscount": product.get("takeawayDiscount"),
        "deliveryDiscount": product.get("deliveryDiscount"),
        "image": product.get("image"),
        "rubric": [
            {
                "rubricName": group["name"],
                "data": [
                    {**option, "checked": True, **({"quantity": count} if group["repeatable"] else {})}
                    for option, count in group["ticked"]
                ],
            }
            for group in line["groups"]
        ],
        "total": total,
        "totalHT": net,
        "totalVat": total - net,
        "subtotal": total,
        "subtotalHT": net,
    }
    if "vat" in product:
        result["vat"] = product["vat"]
    if product.get("kitchenName"):
        result["kitchenName"] = product["kitchenName"]
    return result


def _vat_detail(lines: list[dict]) -> dict[str, float]:
    detail: dict[str, float] = {"20": 0}

    def add(rate: object, amount: float) -> None:
        if rate not in (None, ""):
            detail[str(rate)] = detail.get(str(rate), 0) + amount

    for line in lines:
        product, quantity = line["product"], line["quantity"]
        add(product.get("vat"), quantity * product["unitPrice"] - quantity * product["unitPriceHT"])
        for option, _ in _paid_options(line):
            add(option.get("vat"), option["unitPrice"] - option["unitPriceHT"])
    return detail
