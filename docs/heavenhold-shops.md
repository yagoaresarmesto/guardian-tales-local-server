# Heavenhold and Farm shops

The local server can display and sell offers from the legacy Heavenhold Secret Shop and the Farm Shop when a matching shop response is available. The tested EU 3.57.0 save, import and backups had no shop response. Its story progress also places it past the legacy Heavenhold lobby.

| Screen | Entry request | Purchase request | Order fields |
|---|---|---|---|
| Legacy Heavenhold Secret Shop | `/shop/enter-heavenholdshop` | `/shop/buy-heavenholdshop-item` | `ShopItemId`, `Amount` |
| Farm Shop | `/shop/enter-heavenholdfarmshop` | `/shop/buy-heavenholdfarmshop-item` | `ShopItemId`, `Count` |

Both entry requests take no arguments. The shop uses the town or farm building's current level to determine how many slots can be purchased. Each unit uses the next price in the product's `Prices` array. The last price repeats when the quantity goes beyond the array. Successful purchases return `usedPrice`, `AddedItems` and the current account and shop resources. Reconnecting and retrying an order replays its receipt.

## Supply the stock

Use an existing same-build shop-entry response belonging to the account, or copy just the original offer array into the reference directory. The private snapshot takes precedence over the external file.

1. For a new snapshot import, add the matching entry route under `startup_reads`. Preserve the response as `{"body_type": 1, "value": ...}`. The legacy offer key is `SaleHeavenHoldShopItems`. The farm key is `SaleHeavenHoldFarmShopItems`. Include the matching `UserHeavenHold` or `UserHeavenHoldFarm` shop fields if the capture contains them. Legacy snapshots can also carry `/heavenhold/enter` with the original `UserHeavenHold` deployment.
2. For an existing installation, use `heavenhold_shop_stock.json` in the backend's configured reference directory, normally `local/client-data/reference`. Set `client` to `{"version":"3.57.0","version_code":431,"region":"eu"}` and add whichever original offer arrays are available at the top level, using the same two keys. This approach needs no save reimport. Omit account resources from this file.

Preserve the server's product IDs, order, item IDs, amount, prices, currency, daily limit and UI fields. Saved `SaleProductIds` select and order the offers for that shop. When the saved deadline expires, the offline server reuses the supplied lineup with a fresh daily allowance through the next UTC midnight. A shop with no definitions reports the missing catalog.

The two static shop-category tables describe the tabs. They contain no retail offers. The item table's `Price` field belongs to other features such as My Room media. The Farm and Heavenhold building tables supply slot counts. These sources cover different parts of a purchase, so the item ID or a stored product ID alone cannot reconstruct a price. The three local download archives include a Festival Pass catalog, which serves its own shop.

Supported direct payments include gems, gold, soul points, fishing coins and pasture coins. Direct items use the local inventory grant rules, including stackable farm materials, seeds, food, fishing tools and blueprints. The server rejects ambiguous unlock requirements, character offers, unresolved currencies, unknown rewards, and orders beyond the balance, quantity or slot limit.

## Other shops

| Purchase | What the client still needs |
|---|---|
| Lobby Shop | The local catalog supplies offers for the in-game currency tabs, including Equipment, Mileage and Purple Coins. It includes a Local Supply Pack for 300 gems. The original retail offer catalog and live store billing remain unavailable offline. |
| Random costume set | The sale response from `/shop/get-random-set-costume` and the matching active `BuyId` identify the set and its price. |
| Costume collection | The sale response from `/shop/get-sales-costume-collection-items` supplies the product, its knowledge collection, prices and sales window. The account's owned costumes affect the purchase. |
| Fortress Skirmish Exchange Center | The source table contains five priced products. The client also loads currency item 21644 for every product row. Its item definition is missing. The existing trial suppresses those rows and awards no Guild War coins. [Fortress shop investigation](guild-war.md) |

The modern village Secret Shop uses separate routes, stock and counters. A
matching captured stock list takes precedence. With the installed item tables,
the local lineup fills up to four slots according to the building's existing
level. Those offers use Soul Points and refresh their limits at UTC midnight.
[Village shop reference](reference-data.md#external-bootstrap-directory)

The Android Shop parser expects numeric currency IDs in both interfaces.
The local catalog sends the game's IDs for each currency and includes the
main Shop's category and sales-window fields. Village purchases use the same
currency mapping to charge the displayed balance. Host checks covered the
compressed main Shop response, a Battle Medal purchase, the Local Supply Pack,
and all four village offers on a copy of the imported save.

The EU 3.57.0 client reads each offer's `SortNum` and `PurchasableLimitCount`
from a platform map. The local offers supply a nonnegative `Default` sort
position and an unlimited purchase count of `-1`. The Local Supply Pack also
supplies the two button coordinates required by the package parser. Purple
Coin offers identify the world by its chapter code and charge its wallet
asset. The seasonal tabs start at worlds 1, 12 and 19.

An isolated check using the Android client's sort routine confirmed that the
old scalar sort value hid an offer and the platform map passes that filter.
Backend checks bought and retried all 36 offers in the 13 stocked categories
on a funded copy of the test save. In-game rendering still needs a player check.
