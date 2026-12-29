# curry-king-mcp

[![ci](https://github.com/cyrilghali/curry-king-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/cyrilghali/curry-king-mcp/actions/workflows/ci.yml) [![release](https://img.shields.io/github/v/release/cyrilghali/curry-king-mcp)](https://github.com/cyrilghali/curry-king-mcp/releases) [![license](https://img.shields.io/github/license/cyrilghali/curry-king-mcp)](LICENSE)

**Can Claude order my curry?** Yes. Say "my usual, for 7:30 pm", check the order, approve it, and go pick it up.

This is an MCP server, a small program that gives an AI app new tools. It orders takeaway from [Indien Curry King](https://order.we-eats.com/indiencurryking) in Paris, or from any restaurant on the same ordering site, [We-Eats](https://we-eats.com). You pay at the counter. It is a personal project, not made by the restaurant or by We-Eats.

![The menu with dish photos, one dish open with its options, and an order being built](docs/menu.jpg)

## What does an order look like?

| You see everything before it goes | And your year in curry after |
|---|---|
| ![An order with three dishes, the total, the pickup time and the name](docs/order.jpg) | ![Yearly statistics: 9 orders, top dishes, favourite day and a customer type](docs/wrapped.jpg) |

Apps that support [MCP Apps](https://modelcontextprotocol.io/extensions/apps/overview) show these pages in the chat. The others get the same facts as text tables, and each dish name links to its photo.

## How do I install it?

You need [uv](https://docs.astral.sh/uv/). For Claude Code:

```sh
claude mcp add -s user curry-king -- uvx --from git+https://github.com/cyrilghali/curry-king-mcp@v0.2.0 curry-king-mcp
```

For Claude Desktop, Cursor and other apps with a JSON config file:

```json
{
  "mcpServers": {
    "curry-king": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/cyrilghali/curry-king-mcp@v0.2.0", "curry-king-mcp"]
    }
  }
}
```

To update, change the version to the newest [release](https://github.com/cyrilghali/curry-king-mcp/releases). In Claude Code, run `claude mcp remove -s user curry-king` first.

## What can I say?

- "Set me up for ordering." Claude asks for your name, email, phone and how you like to pay.
- "Show me the menu", or "what desserts do they have?"
- "Butter chicken with a cheese naan, and two samosas."
- "Save that as my usual."
- "My usual and Bob's usual, for 8 pm. I pick it up."
- "Show my wrapped for this year."
- "What's on the menu at order.we-eats.com/sushi62?"

In apps with slash commands, `menu`, `usual`, `setup` and `recap` do the common ones.

## Can it order by mistake?

An order starts cooking when it arrives, and it cannot be cancelled from here. So four things stand in the way:

- **You approve it.** The server asks you itself, in a box that shows the whole order. Claude cannot answer for you. In an app without such boxes, Claude is told to ask in the chat and wait. That is an instruction, not a lock, so keep the app's permission prompt on for `place_order`.
- **You get what you saw.** Just before sending, the server reads the menu again. It stops if a dish or a price changed, or if the pickup slipped by more than 10 minutes. A preview lasts 30 minutes.
- **It never sends twice.** Repeating a send cannot make a second order. If the connection drops and nobody knows whether the order arrived, you are told to call the restaurant.
- **There is a limit:** 3 orders an hour, 6 a day, and 250 € per order. Restarting does not reset it.

To change or cancel an order, call the restaurant.

## Where do my details go?

They stay in `~/.config/curry-king-mcp/` on your computer, in files only you can read. The restaurant gets your name, email and phone with each order, because it requires them. Like everything in the chat, the AI app you use sees them too.

| File | Holds |
|---|---|
| `people.json` | Name, email, phone, favourite payment, favourite meals and last order of each person |
| `orders.jsonl` | The orders sent, for the limit and the statistics |

Say "forget Bob" to erase a person from both. The time of their orders stays, without a name, for the limit.

<details>
<summary><b>What are all the tools?</b></summary>

| Tool | What it does | Reaches the kitchen? |
|---|---|---|
| `get_menu` | Dishes, photos, prices, options and pickup times. Kept 10 minutes | No |
| `preview_order` | Prices an order from dishes, favourites or both. Always reads the live menu | No |
| `place_order` | Sends the previewed order | **Yes** |
| `list_people` | Who is saved, with their favourites and last order | No |
| `save_person` | Adds a person, or changes one detail | No |
| `save_favourite` | Saves a meal under a name, "usual" by default | No |
| `forget` | Erases a favourite, or a person and their history | No |
| `wrapped_orders` | Statistics for a month, a year or all time | No |

To start from another restaurant than Indien Curry King, set the environment variable `CURRY_KING_RESTAURANT` to the last part of its link, such as `sushi62`.

</details>

## What can't it do?

- Delivery and online payment.
- Restaurants that run a discount or take no payment at the counter. It refuses them, because it would show a wrong price or could not pay. In a sample of 27 restaurants, that was 7.
- Order status. The site does not let customers read an order back.
- Free cutlery and other extras some restaurants offer for the whole order.
- Phone numbers outside France.

## How does it work?

The ordering page has no login: it writes each order straight into the site's Firestore database. This server writes the same record. `tests/fixtures/site_orders.json` holds orders made by the page's own code, run offline on 2026-12-28, and the tests require an exact match.

`preview_order` warns when the page's script changes, because the record may have changed with it. Then compare the new script with `curry_king/order.py` and update `KNOWN_PAGE_SCRIPT` in `curry_king/weeats.py`.

## How do I work on it?

```sh
uv sync
uv run pytest
uv run ruff check
```

The tests use a fake We-Eats and never contact a restaurant. Do not test `place_order` for real: it makes food.

| File | Holds |
|---|---|
| `curry_king/server.py` | The tools, and the checks before an order leaves |
| `curry_king/order.py` | Menu rules, prices, pickup times and the order record |
| `curry_king/weeats.py` | Reading and writing the site's database |
| `curry_king/people.py`, `history.py` | What is saved on your computer, the limit and the statistics |
| `curry_king/show.py`, `view.html` | The text tables and the pages |

To release: run `uv version --bump minor` (or `patch`), add the version to `CHANGELOG.md` and to the install commands above, and commit. Then push `main`, and after it the tag:

```sh
git push origin main
git tag "v$(uv version --short)" && git push origin "v$(uv version --short)"
```

GitHub runs the tests and publishes the release with those notes. It stops if the tag and the project version differ, or if the changelog has no section for it.
