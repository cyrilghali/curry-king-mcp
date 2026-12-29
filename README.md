# curry-king-mcp

An MCP server that orders takeaway at [Indien Curry King](https://order.we-eats.com/indiencurryking) (25 rue du Faubourg du Temple, Paris). You tell Claude what you want, it shows you the order, and it sends it once you say yes. You pay at the counter.

## What can an agent do?

| Tool | What it does | Reaches the kitchen? |
|---|---|---|
| `get_menu` | Live dishes, prices, options, pickup times | No |
| `save_customer` | Saves the pickup name, email and phone in `~/.config/curry-king-mcp/customer.json` | No |
| `preview_order` | Prices the order and checks the pickup time; returns a confirmation code | No |
| `place_order` | Sends the order that code stands for | **Yes, cooking starts** |

The restaurant accepts orders automatically and prints them in the kitchen, so there is no undo. To cancel, call 01 86 10 00 58.

Claude is told to show you the order and wait for your yes before `place_order`. That is an instruction, not a lock: keep your app's permission prompt on for `place_order` if you want one.

A code lasts 30 minutes. `place_order` stops if the price, the menu or the pickup time moved since the preview, and repeating a code never orders twice.

## Install

You need [uv](https://docs.astral.sh/uv/). From a clone of this repo:

```sh
claude mcp add -s user curry-king -- uv run --directory "$PWD" curry-king-mcp
```

## What does it need from you?

On your first order, Claude asks for your first name, last name, email and phone, because the restaurant requires all four. They are saved in `~/.config/curry-king-mcp/customer.json` on your computer, readable only by you, and are sent to the restaurant only when you place an order. To change them, tell Claude the new ones. To remove them, delete the file.

## How does it order?

The ordering page has no login: it writes each order straight into the platform's Firestore database. This server writes the same record. `tests/fixtures/site_orders.json` holds orders made by the page's own code, run offline on 2026-12-28, and the tests require an exact match.

`preview_order` warns when the page's script changes, because the record may have changed with it. Then compare the new script with `curry_king/order.py` and update `KNOWN_PAGE_SCRIPT` in `curry_king/weeats.py`.

## What does it leave out?

Delivery and online payment (the restaurant offers neither here), coupons, and order status (the platform does not let customers read orders back). It refuses to order if the restaurant turns on a discount, because it would show the wrong price.

## Test

```sh
uv run pytest
```

The tests use a fake We-Eats and never contact the restaurant. Do not test `place_order` for real: it makes food.
