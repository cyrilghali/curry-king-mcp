# curry-king-mcp

[![ci](https://github.com/cyrilghali/curry-king-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/cyrilghali/curry-king-mcp/actions/workflows/ci.yml) [![release](https://img.shields.io/github/v/release/cyrilghali/curry-king-mcp)](https://github.com/cyrilghali/curry-king-mcp/releases) [![license](https://img.shields.io/github/license/cyrilghali/curry-king-mcp)](LICENSE)

**Can Claude order my curry?** Yes. Tell it what you want, check the order, approve it, and go pick it up.

It orders takeaway from [Indien Curry King](https://order.we-eats.com/indiencurryking) in Paris, or from another restaurant on the same ordering site, [We-Eats](https://we-eats.com). You pay at the counter. **Orders are real:** the kitchen starts cooking when one arrives, and only the restaurant can cancel it, on 01 86 10 00 58.

**This version has not sent a real order yet.** It was tested against the site's own page code. For your first order, call the restaurant to check that it arrived.

> **You:** Butter chicken and samosas, for 7:30 pm.
>
> **Claude** shows the order, then a box asks you:
>
> Send this order to INDIEN CURRY KING? The kitchen starts cooking at once.
>
> 1 × Butter chicken, 12.90 €<br>
> 1 × Samosa, 5.00 €<br>
> Total 17.90 €, card at the counter<br>
> Pickup today at 19:30, for Ada Test<br>
> Preview qL39k7
>
> **You** accept, and walk to 25 rue du Faubourg du Temple.

![The menu with dish photos, one dish open with its options, and an order being built](docs/menu.jpg)

This is an MCP server: a small program on your computer that gives an AI app new abilities. It is a personal project, not made by the restaurant or by We-Eats.

Some apps show pages like this one: see the MCP Apps column of [this list](https://modelcontextprotocol.io/extensions/client-matrix). Claude Code shows the same facts as text, with a photo link on each dish. Prices here are from December 2026; yours come from the live menu.

## How do I install it?

1. Install [uv](https://docs.astral.sh/uv/getting-started/installation/), which downloads and runs the server. You also need [git](https://git-scm.com/downloads).
2. Add the server to your app. In Claude Code, run:

   ```sh
   claude mcp add -s user curry-king -- uvx --from git+https://github.com/cyrilghali/curry-king-mcp@v0.2.1 curry-king-mcp
   ```

   <details>
   <summary>Claude Desktop, Cursor and other apps</summary>

   Add this to the app's MCP config file, then quit the app completely and open it again. If the file already has `mcpServers`, add only the `curry-king` part inside it.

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

   - **Claude Desktop:** Settings > Developer > Edit Config opens the file.
   - **Cursor:** the file is `~/.cursor/mcp.json`.

   </details>

3. Open a new chat and ask: "Show me the Curry King menu." You should see today's dishes with prices and the earliest pickup time. This orders nothing.

## How do I order?

1. Say "Set me up for ordering." Claude asks for your name, email, French phone number and how you like to pay.
2. Say what you want: "Butter chicken with a cheese naan, and samosas, for 8 pm." Pick a quarter hour today or tomorrow, or say "as soon as possible". If the restaurant is shut, that means its next opening.
3. Check the dishes, total and pickup time. Approve it, or decline and say what to change. Declining sends nothing. After a yes you see "Order 42 is sent", with your order's own number.
4. Give your name at the counter, and pay there by cash, card or meal voucher.

![An order with three dishes, the total, the pickup time and the name](docs/order.jpg)

## What about next time?

| Say | You get |
|---|---|
| "Save that as my usual." | A favourite. Each person can have several |
| "My usual, as soon as possible." | That meal, with your favourite payment |
| "Save Bob too." | Claude asks for Bob's name, email and phone, then you can save Bob's usual |
| "My usual and Bob's usual. I pick it up." | One order. The preview shows who eats what; the kitchen does not see it |
| "What's on the menu at order.we-eats.com/sushi62?" | The menu of another We-Eats restaurant |
| "Show my wrapped for this year." | Your top dishes, spending, best day and customer type |

In Claude Code you can also type `/mcp__curry-king__usual`, or the same with `menu`, `setup` or `recap` (the wrapped).

![Yearly statistics with made-up orders: 9 orders, top dishes, favourite day and a customer type](docs/wrapped.jpg)

*Made-up orders, real page.*

## Can it order by mistake?

Not without your yes, in apps that show the approval box. Four checks stand in the way:

- **You approve it.** The server itself asks you, in a box that shows the whole order, and Claude cannot answer for you. Some apps have no such box. There, Claude is told to ask "Shall I send it?" in the chat and wait. That is an instruction, not a lock, so if you see that question, keep the app's permission prompt on for `place_order`.
- **You get what you saw.** Just before sending, the server reads the menu again. It stops if a dish or a price changed, or if the pickup moved by more than 10 minutes. A preview lasts 30 minutes.
- **One approval is one order.** Sending the same preview again does not make a second order.
- **There is a limit:** 3 orders an hour, 6 a day, and 250 € per order. Restarting does not reset it.

## Where do my details go?

They are saved on your computer, in `~/.config/curry-king-mcp/`. We-Eats and the restaurant get your name, email and phone with each order, because the order form requires them. The AI app you use sees them too, like everything in the chat. The server never asks for a card number.

| File | Holds |
|---|---|
| `people.json` | Name, email, phone, favourite payment, favourite meals and last order of each person |
| `orders.jsonl` | The orders sent, for the limit and the statistics |

Say "forget Bob" to erase a person from both. Only the time of each order, a random code and whether it arrived stay, for the limit. To erase everything, delete the folder.

## What if something goes wrong?

| You see | Do this |
|---|---|
| The app does not list `curry-king` | In Claude Code, run `claude mcp list` to see its state. In other apps, run `which uvx` in a terminal (`where uvx` on Windows) and put that full path as `command` |
| "The restaurant is not taking takeaway orders right now" | Try again later, or call them |
| "cannot be ordered", with the reason | Pick another. If the reason is its hours or a discount, order it on the restaurant's page |
| "Order limit reached" | Wait until the time it gives |
| The order "may or may not have arrived" | Claude can retry the same order, which cannot cook it twice. If that fails, call the restaurant before you start a new one |

To update, put the newest [release](https://github.com/cyrilghali/curry-king-mcp/releases) in place of `v0.2.1`. In Claude Code, run `claude mcp remove -s user curry-king`, then add it again. In other apps, change the config file and restart. To uninstall, remove the server and delete the folder above.

## What can't it do?

- Delivery and online payment.
- Restaurants that run a discount, use an outside menu source or take no payment at the counter. It refuses them.
- Order status. The site does not let customers read an order back. Some restaurants accept each order by hand, so call if you are unsure.
- Free cutlery and other extras some restaurants offer for the whole order.
- Phone numbers outside France.

## What are all the tools?

<details>
<summary>Eight tools, and only one reaches the kitchen</summary>

| Tool | What it does | Effect |
|---|---|---|
| `get_menu` | Dishes, photos, prices, options and pickup times. Kept 10 minutes | Reads |
| `preview_order` | Prices an order from dishes, favourites or both. Always reads the live menu | Reads |
| `list_people` | Who is saved, with their favourites and last order | Reads |
| `wrapped_orders` | Statistics for a month, a year or all time | Reads |
| `save_person` | Adds a person, or changes one detail | Saves on your computer |
| `save_favourite` | Saves a meal under a name, "usual" by default | Saves on your computer |
| `forget` | Erases a favourite, or a person and their history | Erases on your computer |
| `place_order` | Sends the previewed order | **Sends a real order** |

To start from another restaurant, set the environment variable `CURRY_KING_RESTAURANT` to the last part of its link, such as `sushi62`.

</details>

## Can I change the code?

Yes, it is [MIT licensed](LICENSE). [CONTRIBUTING.md](CONTRIBUTING.md) explains how it works and how to test it without making food.
