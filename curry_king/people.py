"""Who orders, how they pay and what they like, in one private file on this computer."""

from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from curry_king import order as o

LAST_ORDER = "last order"


class People:
    def __init__(self, path: Path) -> None:
        self._path = path
        self._writing = threading.Lock()

    def all(self) -> dict[str, dict]:
        try:
            return json.loads(self._path.read_text()) if self._path.exists() else {}
        except ValueError as error:
            raise o.Refused(f"{self._path} cannot be read. The person can repair it or delete it.") from error

    def find(self, name: str | None) -> tuple[str, dict]:
        """The person called `name`, or the only one saved when no name is given."""
        return _find(self.all(), name)

    def favourite(self, name: str | None, favourite: str) -> tuple[str, dict]:
        """A favourite by name, `last order` for what they had last time, whatever its restaurant."""
        name, person = self.find(name)
        meals = person["favourites"] | ({LAST_ORDER: person["last_order"]} if person.get("last_order") else {})
        key = next((k for k in meals if o.plain(k) == o.plain(favourite)), None)
        if key is None:
            known = f"They have: {', '.join(meals)}." if meals else "None is saved yet; save_favourite adds one."
            raise o.Refused(f"{name} has no favourite called {favourite!r}. {known}")
        return name, meals[key]

    def save(self, name: str, contact: dict[str, str | None], payment: str | None) -> tuple[str, dict]:
        """Add a person, or change only the details given for someone already saved."""
        with self._writing:
            people = self.all()
            key = next((k for k in people if o.plain(k) == o.plain(name)), name.strip())
            person = people.get(key) or {"contact": {}, "payment": None, "favourites": {}, "last_order": None}
            fields = {
                field: value or person["contact"].get(saved) or ""
                for (field, value), saved in zip(
                    contact.items(), ("firstname", "lastname", "email", "phone"), strict=True
                )
            }
            person["contact"] = o.customer(**fields)
            person["payment"] = payment or person["payment"]
            self._write({**people, key: person})
            return key, person

    def save_favourite(self, name: str | None, favourite: str, meal: dict) -> str:
        if o.plain(favourite) == LAST_ORDER:
            raise o.Refused(f"{LAST_ORDER!r} is kept up to date by itself. Pick another name.")
        with self._writing:
            people = self.all()
            name, person = _find(people, name)
            person["favourites"] = {k: v for k, v in person["favourites"].items() if o.plain(k) != o.plain(favourite)}
            person["favourites"][favourite.strip()] = meal
            self._write(people)
            return name

    def remember_order(self, name: str, meal: dict) -> None:
        with self._writing:
            people = self.all()
            if name in people:
                people[name]["last_order"] = meal
                self._write(people)

    def forget(self, name: str, favourite: str | None) -> str:
        """Remove one favourite, or the person and everything saved about them."""
        with self._writing:
            people = self.all()
            name, person = _find(people, name)
            if favourite is None:
                del people[name]
                # Version 0.1 kept its one customer here.
                self._path.with_name("customer.json").unlink(missing_ok=True)
            elif o.plain(favourite) == LAST_ORDER:
                person["last_order"] = None
            else:
                key = next((k for k in person["favourites"] if o.plain(k) == o.plain(favourite)), None)
                if key is None:
                    raise o.Refused(f"{name} has no favourite called {favourite!r}.")
                del person["favourites"][key]
            self._write(people)
            return name

    def _write(self, people: dict[str, dict]) -> None:
        self._path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        draft = self._path.with_suffix(".tmp")
        draft.unlink(missing_ok=True)
        with os.fdopen(os.open(draft, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as file:
            json.dump(people, file, ensure_ascii=False, indent=1)
        draft.replace(self._path)


def _find(people: dict[str, dict], name: str | None) -> tuple[str, dict]:
    if not people:
        raise o.Refused("Nobody is saved yet. Ask for first name, last name, email and phone, then save_person.")
    if name is None and len(people) == 1:
        return next(iter(people.items()))
    for key, person in people.items():
        if name is not None and o.plain(key) == o.plain(name):
            return key, person
    asked = f"{name!r} is not saved" if name else "Several people are saved, so say who picks the order up"
    raise o.Refused(f"{asked}. Saved: {', '.join(people)}.")
