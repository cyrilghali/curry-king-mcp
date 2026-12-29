# Changelog

Versions follow [Semantic Versioning](https://semver.org). Before 1.0, a minor version may change a tool.

## 0.2.1 (2026-12-29)

Fixed:

- "Forget Bob" now covers orders that someone else picked up for Bob: who eats what is no longer saved.
- Several AI apps can order and forget people at the same moment without losing an order from the limit.
- Tries blocked by a damaged `orders.jsonl` no longer use up the order limit.
- A folder that cannot be written gives a clear message instead of a bare error.
- The photo menu no longer leaves a hole next to the open dish.

The README now shows an example order, how to check the install and what to do when something fails.

## 0.2.0 (2026-12-29)

New:

- **Photo menu.** Apps that support MCP Apps show the menu, the order and the statistics as pages. Pick dishes there and preview them in one click. Other apps get text tables with photo links.
- **Favourites.** Save meals, a favourite payment method and several people, then order "my usual and Bob's usual". The last order is remembered by itself.
- **Wrapped.** Statistics on your orders: top dishes, money spent, favourite day, longest streak and your customer type.
- **Any We-Eats restaurant.** Give its ordering link.
- **Slash commands** for the menu, the usual, the setup and the recap.
- Dishes are ordered by name, and a typo gets a suggestion.

Safer:

- The server asks you to approve each order in a box, in apps that have one. Claude cannot answer it.
- At most 3 orders an hour, 6 a day and 250 € per order.
- An order stops if the pickup slips by more than 10 minutes. It was 30.
- After a refused send, a retry goes through every check again. Before, it could send an old price.
- After a restart, an order whose answer was lost is no longer reported as unknown.

Changed:

- `save_customer` is now `save_person`, and items take `dish` instead of `product_id`. Save your details again: they moved from `customer.json` to `people.json`. You can delete the old file.
- `get_menu` keeps the menu for 10 minutes. Previews and orders always read it live.

Checked against the ordering page's own code on 640 random orders from 16 restaurants. Not yet with a real order.

## 0.1.0 (2026-12-29)

First release.

- Read the live menu, with prices, options and pickup times.
- Preview an order, then send it with its confirmation code after a yes. Repeating a code never orders twice.
- Ask for the pickup name, email and phone on the first order, and save them on your computer.

Sending has been checked against the ordering page's own code, not yet with a real order.
