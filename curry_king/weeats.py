"""We-Eats, the platform behind order.we-eats.com: a Firestore database its public web page reads and writes."""

from __future__ import annotations

import re

import httpx

SITE = "https://order.we-eats.com/"
PHOTOS = "https://firebasestorage.googleapis.com"
# The page's order code this server reproduces, read on 2026-12-28.
KNOWN_PAGE_SCRIPT = "page-470966512f196b87.js"

# Firebase web keys identify the project and are public: the page ships this one to every visitor.
_KEY = "AIzaSyAh7gfyWhTfggbLXyC7o-krEIiX14fi53Y"
_DATABASE = "projects/we-eats-88888/databases/(default)"
_FIRESTORE = "https://firestore.googleapis.com/v1/"
_ORDER_NUMBER = "https://europe-west1-we-eats-88888.cloudfunctions.net/getNextOrderNumber"


class NotSent(Exception):
    """The order did not reach the restaurant."""


class Unknown(Exception):
    """The connection broke after the order left, so it may or may not have arrived."""


def decode(value: dict) -> object:
    kind, raw = next(iter(value.items()))
    if kind == "mapValue":
        return {k: decode(v) for k, v in raw.get("fields", {}).items()}
    if kind == "arrayValue":
        return [decode(v) for v in raw.get("values", [])]
    if kind == "integerValue":
        return int(raw)
    return raw


def encode(value: object) -> dict:
    if value is None:
        return {"nullValue": None}
    if isinstance(value, bool):
        return {"booleanValue": value}
    if isinstance(value, int | float):
        # JavaScript has one number type, and the page stores whole numbers as integers.
        return {"integerValue": str(int(value))} if value == int(value) else {"doubleValue": value}
    if isinstance(value, str):
        return {"stringValue": value}
    if isinstance(value, list):
        return {"arrayValue": {"values": [encode(v) for v in value]}}
    if isinstance(value, dict):
        return {"mapValue": {"fields": {k: encode(v) for k, v in value.items()}}}
    raise TypeError(f"cannot store {type(value).__name__}")


def document(raw: dict) -> dict:
    return {**decode({"mapValue": {"fields": raw.get("fields", {})}}), "id": raw["name"].rsplit("/", 1)[-1]}


def slug(restaurant: str) -> str:
    """The restaurant's name in its ordering link: `sushi62` from `https://order.we-eats.com/sushi62`."""
    return re.sub(r"^(https?://)?order\.we-eats\.com/", "", restaurant.strip()).split("?")[0].split("/")[0]


class WeEats:
    def __init__(self, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(timeout=20, transport=transport)
        self._restaurants: dict[str, Restaurant | None] = {}

    def restaurant(self, link: str) -> Restaurant | None:
        name = slug(link)
        if self._restaurants.get(name) is None:
            self._restaurants[name] = self._find(name)
        return self._restaurants[name]

    def _find(self, name: str) -> Restaurant | None:
        query = {
            "from": [{"collectionId": "Restaurant"}],
            "where": {
                "fieldFilter": {
                    "field": {"fieldPath": "urlName"},
                    "op": "EQUAL",
                    "value": {"stringValue": name},
                }
            },
            "select": {"fields": [{"fieldPath": "urlName"}]},
            "limit": 1,
        }
        url = f"{_FIRESTORE}{_DATABASE}/documents:runQuery"
        response = self._http.post(url, params={"key": _KEY}, json={"structuredQuery": query})
        response.raise_for_status()
        return next(
            (Restaurant(self._http, name, r["document"]["name"]) for r in response.json() if "document" in r), None
        )


class Restaurant:
    def __init__(self, http: httpx.Client, name: str, path: str) -> None:
        self.slug, self.site = name, SITE + name
        self._http, self._path = http, path

    def _get(self, path: str, **params: object) -> dict:
        response = self._http.get(_FIRESTORE + path, params={"key": _KEY, **params})
        response.raise_for_status()
        return response.json()

    def details(self) -> dict:
        """Hours, settings and address as they are now, with the ordering page's link."""
        fields = ["settings", "takeawaySettings", "state", "informations"]
        return {**document(self._get(self._path, **{"mask.fieldPaths": fields})), "site": self.site}

    def collection(self, name: str) -> list[dict]:
        documents, token = [], ""
        while True:
            page = self._get(f"{self._path}/{name}", pageSize=300, pageToken=token)
            documents += [document(d) for d in page.get("documents", [])]
            token = page.get("nextPageToken", "")
            if not token:
                return documents

    def page_changed(self) -> bool:
        return KNOWN_PAGE_SCRIPT not in self._http.get(self.site).text

    def next_order_number(self) -> int:
        try:
            response = self._http.post(_ORDER_NUMBER, json={"data": {"restoId": self._path.rsplit("/", 1)[-1]}})
            response.raise_for_status()
            return response.json()["result"]["orderNbr"]
        except (httpx.HTTPError, KeyError, ValueError, TypeError) as error:
            raise NotSent(f"no order number from We-Eats ({error})") from error

    def create_order(self, order_id: str, order: dict) -> None:
        """Write the order once: a repeat with the same id never makes a second one."""
        write = {
            "update": {
                "name": f"{self._path}/Order/{order_id}",
                "fields": {k: encode(v) for k, v in order.items()},
            },
            "updateTransforms": [
                {"fieldPath": field, "setToServerValue": "REQUEST_TIME"} for field in ("createdAt", "confirmedAt")
            ],
            "currentDocument": {"exists": False},
        }
        url = f"{_FIRESTORE}{_DATABASE}/documents:commit"
        try:
            response = self._http.post(url, params={"key": _KEY}, json={"writes": [write]})
        except httpx.ConnectError as error:
            raise NotSent(f"could not connect to We-Eats ({error})") from error
        except httpx.HTTPError as error:
            raise Unknown(str(error) or type(error).__name__) from error
        if response.status_code == 409 and "ALREADY_EXISTS" in response.text:
            return
        if response.status_code >= 500:
            raise Unknown(f"We-Eats answered {response.status_code}")
        if response.status_code != 200:
            raise NotSent(f"We-Eats refused the order ({response.status_code}): {response.text[:300]}")
