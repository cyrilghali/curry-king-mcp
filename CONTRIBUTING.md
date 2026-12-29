# Working on curry-king-mcp

## How do I test a change?

```sh
git clone https://github.com/cyrilghali/curry-king-mcp && cd curry-king-mcp
uv run pytest
uv run ruff check
uv run ruff format --check
```

Every test should pass. They use a fake We-Eats (`tests/desk.py`) and never contact a restaurant. Try a change to sending there: a real `place_order` makes food.

## How does it work?

The ordering page has no login: it writes each order straight into the site's Firestore database. This server writes the same record. `tests/fixtures/site_orders.json` holds orders made by the page's own code, run offline on 2026-12-28, and the tests require an exact match.

`preview_order` warns when the page's script changes, because the record may have changed with it. Then compare the new script with `curry_king/order.py` and update `KNOWN_PAGE_SCRIPT` in `curry_king/weeats.py`.

| File | Holds |
|---|---|
| `curry_king/server.py` | The tools, and the checks before an order leaves |
| `curry_king/order.py` | Menu rules, prices, pickup times and the order record |
| `curry_king/weeats.py` | Reading and writing the site's database |
| `curry_king/people.py`, `history.py`, `files.py` | What is saved on your computer, the limit and the statistics |
| `curry_king/show.py`, `view.html` | The text tables and the pages |

To start from another restaurant, set the environment variable `CURRY_KING_RESTAURANT` to the last part of its link, such as `sushi62`.

## How is a release made?

Run `uv version --bump minor` (or `patch`), add the version to `CHANGELOG.md` and to the install commands in `README.md`, and commit. Then push `main`, and after it the tag:

```sh
git push origin main
git tag "v$(uv version --short)" && git push origin "v$(uv version --short)"
```

GitHub runs the tests and publishes the release with those notes. It stops if the tag and the project version differ, or if the changelog has no section for it.
