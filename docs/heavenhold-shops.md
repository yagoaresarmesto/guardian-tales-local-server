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

## Main Kamazon Shop

The Resource, Purple Coin, Battle Medal, Relic and other main Shop tabs share the sale list returned by `/shop/get-sales-lobbyshop`. The client supplies the tab names, currencies, items and artwork. The sale list associates an offer ID with a tab, reward, quantity, currency, price, purchase limit and any availability conditions.

To display original offers, place the decoded JSON array from this request for the Global/EU Android 3.57.0 client in `local/client-data/reference/lobby_shop_sales.json` (or the configured reference directory). The array may contain just the original regular exchange rows. Preserve the fields, IDs and values as received, including the per-platform maps. The backend reads the file on the Shop request. Reopen the game if it has cached an earlier list.

The original import and the checked databases contained purchase counters and offer IDs. The project’s November 16 [packet schema](reference/api-contracts.json) records field names and types. Neither source supplies the actual listings. The backend returns an empty list when there is no sale catalog. The previously generated offers and their IDs are retired.

The purchase handler accepts documented, unconditional, unlimited direct item sales with a single price in a supported game currency. The catalog can display additional offers with their original terms. Timed, gated, limited, package, subscription and billing purchases require further settlement support. The other shop routes below use separate stock.

### Record the original Shop response

`shop-capture` reads a Guardian Tales 3.57.0 connection using TShark. It matches the outgoing `/shop/get-sales-lobbyshop` request to the incoming reply by sequence number and saves the decoded offer array. The live recorder writes only the catalog. Keep any TLS key log and original capture private.

**Prerequisite.** The client or server must already support exporting TLS session keys for the connection being recorded. A saved pcapng can instead contain those keys. The stock EU MuMu build has no confirmed key export. Opening the Shop on that build alone cannot supply this prerequisite.

**From an existing capture**, run this command from the project directory with a capture that starts before the game connects. Substitute your own files. Omit `--key-log` if the pcapng contains the corresponding TLS keys.

```powershell
.\.venv\Scripts\python.exe -m guardian_tales shop-capture --pcap ".\local\shop-session.pcapng" --key-log ".\local\shop-session.keys"
```

**For a live session with a key-exporting client or server**, close the game. List the capture interfaces, then start the recorder on the interface carrying that instance’s game traffic. Replace `4` with that interface’s number and use the key-log path configured on the cooperating endpoint.

```powershell
& "$env:ProgramFiles\Wireshark\dumpcap.exe" -D
.\.venv\Scripts\python.exe -m guardian_tales shop-capture --interface 4 --key-log ".\local\shop-session.keys" --seconds 180
```

Launch the game and open **Shop** before the timer expires. The recorder exits after the first valid catalog. Its default output is `local/client-data/reference/lobby_shop_sales.json`. To keep a second capture, specify a different file with `--output`. The command preserves any existing destination. Once the catalog is in the reference directory, reopen the offline game.

| Shop | Stock source |
|---|---|
| Modern Heavenhold village Secret Shop | The original `LobbyVillageShopItems` from `/lobby-village/enter-shop` or the imported village entry provide the sale definitions. The village's `SaleProductIds` select its slots. Saves with the retired four-slot rotation use the original imported slots again. [Village shop reference](reference-data.md#external-bootstrap-directory) |
| Random costume set | The sale response from `/shop/get-random-set-costume` and the matching active `BuyId` identify the set and its price. |
| Costume collection | The sale response from `/shop/get-sales-costume-collection-items` supplies the product, its knowledge collection, prices and sales window. The account's owned costumes affect the purchase. |
| Fortress Skirmish Exchange Center | The source table contains five priced products. The client also loads currency item 21644 for every product row. Its item definition is missing. The existing trial suppresses those rows and awards no Guild War coins. [Fortress shop investigation](guild-war.md) |
