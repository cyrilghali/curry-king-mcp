# curry-king-mcp

[![ci](https://github.com/cyrilghali/curry-king-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/cyrilghali/curry-king-mcp/actions/workflows/ci.yml) [![release](https://img.shields.io/github/v/release/cyrilghali/curry-king-mcp)](https://github.com/cyrilghali/curry-king-mcp/releases) [![license](https://img.shields.io/github/license/cyrilghali/curry-king-mcp)](LICENSE)

Order your curry by asking Claude. It works with [Indien Curry King](https://order.we-eats.com/indiencurryking) in Paris and other restaurants on [We-Eats](https://we-eats.com). You pick the food up and pay at the counter.

![The menu with dish photos, one dish open with its options, and an order being built](docs/menu.jpg)

**Orders are real.** The kitchen starts cooking when one arrives, and only the restaurant can cancel it. No real order has been sent with this version yet, so call them after your first one: 01 86 10 00 58.

## Install

You need [uv](https://docs.astral.sh/uv/getting-started/installation/) and [git](https://git-scm.com/downloads). In Claude Code, run:

```sh
claude mcp add -s user curry-king -- uvx --from git+https://github.com/cyrilghali/curry-king-mcp@v0.2.1 curry-king-mcp
```

<details>
<summary>Claude Desktop, Cursor and other apps</summary>

Add this to the app's MCP config file, then restart the app. In Claude Desktop, open it from Settings > Developer > Edit Config. In Cursor, it is `~/.cursor/mcp.json`.

```json
{
  "mcpServers": {
    "curry-king": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/cyrilghali/curry-king-mcp@v0.2.1", "curry-king-mcp"]
    }
  }
}
```

</details>

## Use

Open a new chat and say:

| Say | What happens |
|---|---|
| "Set me up for ordering." | Claude asks for your name, email, French phone number and favourite payment |
| "Show me the menu." | Today's dishes, photos and prices |
| "Butter chicken and samosas, for 7:30 pm." | You see the order and approve it before it goes |
| "Save that as my usual." | Next time, just ask for your usual |
| "Save Bob too." | Order for several people at once |
| "Show my wrapped for this year." | Your top dishes, spending and customer type |

For another restaurant, give Claude its `order.we-eats.com` link. Delivery, online payment and restaurants with a running discount don't work.

## Safety

- **Nothing goes without your yes.** A box shows the whole order and asks you. If your app has no such box, Claude asks in the chat instead. That is weaker, so keep the app's permission prompt on for `place_order`.
- **Limits:** 3 orders an hour, 6 a day, 250 € each.
- **Your details** stay in `~/.config/curry-king-mcp/` on your computer. The restaurant and We-Eats get your name, email and phone with each order, and your AI app sees them in the chat. Say "forget me" to erase them.
- **If Claude says an order "may or may not have arrived"**, let it retry that same order, or call the restaurant. Don't start a new one.

This is a personal project, not made by the restaurant or We-Eats. [MIT licensed](LICENSE). To change the code, see [CONTRIBUTING.md](CONTRIBUTING.md).
