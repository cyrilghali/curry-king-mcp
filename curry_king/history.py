"""The orders sent from this computer: a cap on how many can leave, and the numbers behind `wrapped`."""

from __future__ import annotations

import json
import os
import threading
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

from curry_king.order import Refused, plain

LIMITS = ((timedelta(hours=1), 3), (timedelta(days=1), 6))
DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")


class OrderLog:
    """One line per event, only ever added, so a restart or a second agent still counts every order."""

    def __init__(self, path: Path) -> None:
        self._path = path
        self._writing = threading.Lock()

    def check_limit(self, now: datetime) -> None:
        _check_limit(self._orders(), now)

    def reserve(self, code: str, now: datetime, order: dict) -> None:
        """Take a place under the limit before sending. The place comes first and the count second, so of two agents
        sending at the same moment, the one whose line is later sees the other."""
        self._add({"code": code, "at": now.isoformat(), "arrived": "maybe", **order})
        orders = self._orders()
        try:
            _check_limit(orders[: [o["code"] for o in orders].index(code)], now)
        except Refused:
            self.settle(code, now, arrived=False)
            raise

    def settle(self, code: str, now: datetime, arrived: bool) -> None:
        self._add({"code": code, "settled": now.isoformat(), "arrived": "yes" if arrived else "no"})

    def state(self, code: str) -> str | None:
        """`yes`, `no`, `maybe` when the answer was lost, or None for an order that was never sent."""
        return next((order["arrived"] for order in self._orders() if order["code"] == code), None)

    def arrived(self) -> list[dict]:
        return [order for order in self._orders() if order["arrived"] == "yes" and "lines" in order]

    def forget(self, person: str) -> None:
        """Erase what they ordered and their name in other people's orders. The time stays, so the limit counts it."""
        if not self._path.exists():
            return
        with self._writing:
            kept = []
            for event in self._events(skip_unreadable=True):
                if event.get("person") == person:
                    event = {key: event[key] for key in ("code", "at", "arrived")}
                for line in event.get("lines", []):
                    line["for"] = "" if plain(line["for"]) == plain(person) else line["for"]
                kept.append(event)
            draft = self._path.with_suffix(".tmp")
            draft.unlink(missing_ok=True)
            with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
                file.writelines(json.dumps(event) + "\n" for event in kept)
            draft.replace(self._path)

    def _events(self, skip_unreadable: bool = False) -> list[dict]:
        events = []
        for line in self._path.read_text(errors="replace").splitlines() if self._path.exists() else []:
            try:
                events.append(json.loads(line))
            except ValueError as error:
                if not skip_unreadable:
                    raise Refused(
                        f"{self._path} has a line that cannot be read: {line[:60]!r}. Nothing is sent until the person "
                        "removes that line, because the order limit is counted there."
                    ) from error
        return events

    def _orders(self) -> list[dict]:
        """Each order once, in the order they took their place."""
        orders: dict[str, dict] = {}
        for event in self._events():
            if "settled" in event:
                # `forget` in another agent can drop the first line of an order being sent. It still counts.
                missing = {"code": event["code"], "at": datetime.fromisoformat(event["settled"])}
                orders.setdefault(event["code"], missing)["arrived"] = event["arrived"]
            else:
                orders.pop(event["code"], None)
                orders[event["code"]] = {**event, "at": datetime.fromisoformat(event["at"])}
        return list(orders.values())

    def _add(self, event: dict) -> None:
        with self._writing:
            self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with os.fdopen(os.open(self._path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a") as file:
                file.write(json.dumps(event) + "\n")


def _check_limit(orders: list[dict], now: datetime) -> None:
    """An order whose answer was lost counts, because the kitchen may have it."""
    sent = [order["at"] for order in orders if order["arrived"] != "no"]
    for window, most in LIMITS:
        recent = sorted(at for at in sent if now - at < window)
        if len(recent) >= most:
            hours = window // timedelta(hours=1)
            raise Refused(
                f"Order limit reached: {most} in {'an hour' if hours == 1 else f'{hours} hours'}. "
                f"The next one can go at {recent[-most] + window:%H:%M on %d/%m}. Tell the person, and do not look "
                "for a way around it."
            )


def in_period(orders: list[dict], period: str, now: datetime) -> list[dict]:
    if period == "all time":
        return orders
    if period == "this month":
        return [order for order in orders if (order["at"].year, order["at"].month) == (now.year, now.month)]
    year = now.year - (period == "last year")
    return [order for order in orders if order["at"].year == year]


def wrapped(orders: list[dict]) -> dict:
    """What someone's orders say about them. `orders` holds at least one."""
    dishes, photos = Counter(), {}
    for order in orders:
        for line in order["lines"]:
            dishes[line["dish"]] += line["quantity"]
            photos[line["dish"]] = line["photo"] or photos.get(line["dish"])
    pickups = [datetime.fromisoformat(order["pickup"]) for order in orders]
    biggest = max(orders, key=lambda order: order["total"])
    count, eaten = len(orders), sum(dishes.values())
    first, last = min(o["at"] for o in orders), max(o["at"] for o in orders)
    return {
        "orders": count,
        "spent": round(sum(order["total"] for order in orders), 2),
        "dishes": eaten,
        "different": len(dishes),
        "top": [{"dish": dish, "times": times, "photo": photos[dish]} for dish, times in dishes.most_common(5)],
        "naans": sum(times for dish, times in dishes.items() if "naan" in plain(dish).split()),
        "day": DAYS[Counter(at.weekday() for at in pickups).most_common(1)[0][0]],
        "hour": Counter(at.hour for at in pickups).most_common(1)[0][0],
        "days": [sum(at.weekday() == day for at in pickups) for day in range(7)],
        "biggest": {"total": round(biggest["total"], 2), "on": f"{biggest['at']:%d %B %Y}"},
        "weeks_in_a_row": _longest_run(sorted({(at.date() - timedelta(days=at.weekday())) for at in pickups})),
        "restaurants": [name for name, _ in Counter(order["restaurant"] for order in orders).most_common(3)],
        "since": f"{first:%d %B %Y}",
        "until": f"{last:%d %B %Y}",
        "type": _type(count, eaten, dishes, pickups),
    }


def _longest_run(mondays: list) -> int:
    best = run = 1
    for before, after in zip(mondays, mondays[1:], strict=False):
        run = run + 1 if after - before == timedelta(days=7) else 1
        best = max(best, run)
    return best


def _type(count: int, eaten: int, dishes: Counter, pickups: list[datetime]) -> dict:
    """The first description that fits, from the most telling to the least."""
    favourite, times = dishes.most_common(1)[0]
    if count < 3:
        return {"name": "The Newcomer", "why": "Fewer than three orders so far. Too early to judge you."}
    if sum(at.hour >= 22 or at.hour < 5 for at in pickups) * 2 >= count:
        return {"name": "The Night Owl", "why": "At least half of your orders are picked up after 10 pm."}
    if eaten >= count * 5:
        return {"name": "The Host", "why": f"{eaten / count:.0f} dishes per order. Either you share, or you should."}
    if times * 2 >= eaten:
        return {"name": "The Loyalist", "why": f"{favourite} is at least half of everything you order."}
    if len(dishes) * 4 >= eaten * 3:
        return {"name": "The Explorer", "why": "You rarely order the same dish twice."}
    return {"name": "The Regular", "why": "You know what you like, and you still leave room for a surprise."}
