# Auditing local server calls

The [offline gameplay report](offline-gameplay-status.md) lists the newly handled
requests, outstanding paths, test results and limits for each mode.

Run these commands from the repository root. The first prints current counts per game system, and
the second adds local observations and exports each exact path, transport, native method,
startup sample availability and registration status. Omit `--state-db` to audit a clean checkout.

```powershell
.\.venv\Scripts\python.exe -m scripts.audit_routes
.\.venv\Scripts\python.exe -m scripts.audit_routes --remaining
.\.venv\Scripts\python.exe -m scripts.audit_routes --state-db local/state/server.sqlite3 --json > route-audit.json
```

The audit imports the same game and HTTPS route collections used by the local server.
A registration means the request can enter dispatch. Sign-in, enabled game modes,
profile type, request fields and handler implementation still determine whether it succeeds.
The optional SQLite connection opens an existing database read-only. The report reads only
the route counters. `api` counts handler returns, `rejected_api` counts packet rejections
for registered calls, and `unsupported_api` counts attempts rejected before dispatch.
These counters accumulate across backend revisions and contain no timestamps or bodies.
The four platform HTTPS routes appear separately.

After automated verification, update the corresponding exact paths in the
route sheet with `python -m scripts.update_route_sheet --tested /family/path`.
Use `--deployed` after the verified local restart. The command keeps each
route's original work package and rejects any unregistered path.
Use `--needs-data` for a tested handler that still needs a missing catalog
or other required data to work on the installed build.
Use `--practice-only` for a tested handler limited to solo practice.

`--remaining` lists individual missing paths under three headings. Local gameplay candidates
include battles, progression, inventories and event actions. Guild or multiplayer includes
social and room calls, some of which can also serve solo practice. Platform or service
includes authentication, cash-shop billing and ad providers. The headings describe what
to investigate next. A retired client entry point can appear in any group.

## What the Android 3.57.0 client contains

The [November 17 scan](client-api-inventory.json) recorded 710 direct game route names.
An independent cross-check of all 763 ARM64 `Oak.ApiConnection` method bodies, including
overloads, reproduced the original direct method-to-route associations and found
[23 additional routes](client-api-additions.json). Each additional method references
its route string and calls `Oak.Connection.SendRequest`. This gives **733 distinct
native game routes**. The inputs were the matching preserved metadata and ARM64 library.
The supplementary inventory records both SHA-256 digests. The [26 sampled startup
responses](api-contracts.json) provide stronger response evidence for that subset.

The [native caller list](client-api-callers.json) also records direct ARM64 calls and tail
calls into the inventoried send methods. 686 of the 733 paths have at least one such
caller. For example, the garden manager calls the batch planting method, and the Pasture
popup calls version 2 of the feeding method. An empty list means no direct caller was
identified in this pass. Shared methods, indirect dispatch and Lua can still reach a path.

The eight unresolved methods in the original scan were also checked. Kama-ZONE rankings
references its route directly. Reconnect calls the ordinary sign-in method. Individual
achievement, Compass and Beginner claims forward to their list methods. Tetis artifact
and spell selection share a combined request. The remaining mission-list helper receives
the path from its callers, including daily, event, challenge, Compass, Beginner and
return-event claims. These wrappers do not introduce additional path names.

The decoded `GameScript` directory contained 7,151 Lua files. Searches for direct calls
on `ApiConnection` and its standard `api_connection` alias found six send method names.
Four resolve to recorded native routes (the three stage/quest updates and
`/escape/save-troll`). The two World Exploration calls, `SendEndWorldExplore` and
`SendRefillWorldExplorePlayCountWithTicket`, had no corresponding symbol in this
build's native metadata. Lua string searches did not identify additional literal routes.

Metadata also contains paths for server pushes, realtime playrooms, the filesystem, CDN
and platform providers. Those strings alone cannot establish inbound game API calls.
External services, runtime-generated names and code paths replaced by a hotfix may fall
outside the inventory. No APK playthrough or backend behavior follows from a static count.

## Heavenhold Farm, Pasture and arcade saves

Farm entry creates the crafting table and the 20 wood and stone spots specified by the
installed map. Harvesting a spot credits inventory up to the stock storage limit. In local
play an individually harvested spot returns after 24 hours. The client supplies its type
and yield, but the original regrowth schedule was a server decision. Construction,
movement, material crafting and building timers use the installed building definitions.
Planted crops grow with stamina spent from both the ordinary and reserve pools. The
compiled GardenId-only `/heavenholdfarm/change-state` sender has no identified caller
or response consumer in this build. Planting and harvesting use separate active calls.

A cast spends an owned bait and issues five local bite candidates from its rarity and
species tables. The preserved fishing script cycles through this list. Catching any one
candidate closes that cast. The aquarium stores owned fish by floor, enforces capacity
and keeps its theme. The book preserves best lengths for the caught species and its
group, plus outstanding first-catch and maximum-size rewards. Selling uses the species'
listed coin price. Releasing draws from the installed reward pool.

The Mystery Pot consumes unlocked icebox fish and uses the recipe's rarity points,
rod requirement and reward counts. Home Party uses its material costs, reward tiers and
guaranteed recruit counter. The client also names a stock ceiling of 50 rolls per batch.
Blueprints unlock their building allowance and building variants retain the placed
building's identity. Local random results and the number of bites per cast have not
been compared against an original service response.

The Pasture can hatch a starter, run the statue visit timer, house and release monsters,
save agility scores, feed and bond, and update the monster book. Its first-acquisition and
maximum-affinity claims use the gem amounts in the species table. The species choice
within a rarity is uniform in local play. Imported book entries and outstanding claims
carry forward. Farm and Pasture actions commit inventory, progress and retry receipts
together.

The seven Guild Arcade cabinets keep a local best for each game. Succubus Café and both
Survival games use a separate binary save per game. Their native load callbacks receive
the original compressed bytes. Empty slots return an empty packet body. These flows
were checked with signed-in packet sessions on temporary databases.

## Classic Co-op and the Escape calls

The 14 `/escape` routes belong to the old Co-op protocol. The local Fire Defense
card already uses `request-create`, `start-stage` and `end-stage/v2`. Two more
calls support the native pre-room flow. `enter` sends the Escape fields of
`UserArena`, defaulting to the normal party leader. `select-characters` saves
one owned inventory hero when the optional `RoomId` is null. A retry preserves
later selections. The current Fire Defense card continues to launch with the
normal party leader.

The remaining nine include room join, matchmaking, cancellation, ready, privacy,
kick and chat. The native multiplayer client also expects room updates and
peer events for those actions. `save-troll` reports a moderation event from
both Co-op and Death Match. `claim-extreme-open-reward` belongs to the Extreme
unlock reward. The local Easy practice does not establish that entitlement.

## Knight Training, Training Room and presets

The three Knight Training calls record mission completion, claim mission rewards and
advance a world with its fixed or selected prize. The native client checks the
mission conditions, including events that happen inside a battle. The server checks
current-world membership, completion, prior claims and the offered reward choices.
The installed Global catalog covers 18 worlds, 251 missions and 520 regional reward
choices. New guests enroll after the prologue. Existing imports retain their own
enrollment status. Replaying all 18 worlds used a temporary copy with enrollment
explicitly enabled.

Training Room unlock checks the ordered slot options against saved quest, stage,
hero and equipment progress. The stock client defines 24 options across six slots.
The typed preset lookup returns the current regular party, multi-party or character
list resource, including edits made locally. The older party lookup uses its separate
saved list. Both lookup methods have native send signatures, although the installed
build yielded no direct call sites for them.

## Heavenhold village buildings

The building calls cover changing a building's artwork, swapping occupied
or empty plots, removing a building, unlocking a monument, raising a manufacture
level, starting an upgrade, cancelling it and completing it. The Global client
contains 276 building records and opens the first three village sections. Costs,
appearance choices, workers, plot types and inn requirements come from this build.
The native quick-completion calculator uses one-minute units for the first day
and two-minute units afterwards.

Local jobs save the original building alongside the timer. Cancelling a local job
restores that building and refunds the recorded catalog cost. A village imported
mid-construction lacks that job record. Construction management therefore covers
new local jobs. A copied village was used for building appearance, moving,
demolition, construction, refunds and quick completion. Packet tests also cover a
finished timer, a locked manufacture level and repeated requests.

Two more calls manage occupants and sealed portals. The deployment request carries
separate building-to-person maps for heroes and villagers. Placements check ownership,
capacity and attraction element. The three sealed portals in the stock data lead to
Guardian Base Camp, Training Room and the Community Center. On a copied save the
18 saved villager and six hero assignments round-tripped, and each portal opened
after restoring its sealed form on that copy.

## Equipment Book and Colosseum rematches

Opening the Book compares owned equipment and costumes with the existing collection.
It preserves the highest recorded item level and uses the installed set requirements,
rarity payouts and mastery thresholds. Individual hero claims pay only the selected
objective. A batch or a reconnect cannot pay the same collected item twice. The stock
catalog reproduced all 17 claimed mastery levels and the empty claim queue on the
imported test profile. The server discovers new equipment on Book requests; an item
acquired and disposed of between those requests can escape discovery.

Colosseum's individual rematch refresh accepts the native opponent ID and returns
the current three practice cards. The card therefore uses the latest saved defense
team and positions. Both the single-card refresh and the regular list refresh were
tested in signed packet sessions.

Claiming a set or mastery also updates the account's combat bonuses. The 305 recorded
set claims and 17 mastery levels on an imported profile reproduced all 20 stored
equipment collection bonuses. Claim retries return the current bonuses.

The Co-op Expedition preset editor can save a healer, dealer and tanker for each of
its six slots. Both the mode entry and the general preset read see edits. On a copied
save, all six captured slots round-tripped with their owned heroes and equipment.
The stage Hall of Fame also opens. Its native overlay reads a Rankings list for the
selected stage. A standalone server with no multiplayer clears returns an empty list.

## Legacy Heavenhold village

The Android 3.57 build still has UI callers for all 16 `/heavenhold/` routes.
`FeatureUsability.GetCurrentLobbyFeatureId` checks LobbyVillage (feature 96)
first, then Heavenhold (6), then ChangeBackground (5). In the Global unlock table,
96 requires stage 100190001 to be open and 6 requires stage 110010014 to be cleared.
This makes the old lobby relevant to a save between those milestones. The audited
post-World-19 account used the modern entry 231 times and recorded no legacy calls.

The server currently preserves `UserLobbyVillage`. The legacy entry fetches
`UserHeavenHold`, which has a different native deserializer, data model and production
clock. Modern and legacy building IDs can overlap while describing different buildings.
For example, legacy map spot 1 uses spec 910004 at (3, 17), while modern spot 1 uses
910001 at (163, 160). The pack supplies 523 legacy deployment specs and 72 spots,
alongside 276 modern building specs and 57 spots.

| Legacy routes under `/heavenhold/` | What a local implementation needs |
| --- | --- |
| `enter` | Native `UserHeavenHold` with `DeployData`, `Visitors`, `Parties`, `LastGenerateTime` and `HeavenHoldLastHarvestTime`. The two entries use distinct resource cache keys. |
| `harvests/all/v2`, `harvests/basecamp`, `harvests/basecamp/ticket`, `harvests/use-ticket`, `harvests/visitor` | Legacy production and visitor state. Base Camp sends `HarvestTime`, inn tickets send `clientFinalSoulPointGen`, and the visitor call names individual `VisitorIds`. The modern village has an airship and different clocks. |
| `recv-gift` | Gift scheduling and delivery for the legacy resource. The existing handler requires a preserved modern village. |
| `basecamp/change-party`, `basecamp/unlock-party` | The shared Base Camp screen selects the API and reads its corresponding party collection. The old model uses `Parties`; the new one uses `BaseCampParties`. |
| `remove`, `swap-building` | Legacy placement IDs, slots and the deployed-object occupancy map. |
| `upgrade-building`, `upgrade-cancel`, `upgrade-complete` | Legacy construction costs, deployment definitions, work clocks and cancellation state. Completion carries `EndTime` and `ServerTime` alongside the building and quick-completion choice. |
| `unlock-portal`, `upgrade-portal` | Legacy portal deployment and progression. The latter is a separate no-argument Base Camp upgrade sequence. |

These calls remain listed separately for implementation. Linking them directly to
modern handlers would update the wrong save resource.

## Guardian Base Camp

The level-up call spends saved Guardian Points on one level, subject to the installed
stage, hero, evolution and exclusive weapon requirements. The reward call records each
earned level once. A copy of the imported account at the level cap retained its 37
claimed milestones. A separate copy advanced from the first level and collected the
100-gem milestone once across two claim attempts.

## Backroom

The Backroom can save a hero, room coordinates, wallpaper, music and favorite tracks.
Purchases use the installed media price, spend free gems first and retain ownership on
reconnect. The installed Global catalog contains eight purchasable media items at 300
gems each. Event-limited media requires prior ownership. Changing settings and buying
media have signed packet tests. Playback also requires the corresponding client asset.
Visitor gifts and event friendship rewards have separate calls.

## Character settings and Coffee Grinders

The character settings popup sends an inventory hero ID. Changing the Knight or martial
artist keeps the same inventory slot, evolution rank and equipment, and selects the
matching alternate form from the installed hero table. The Knight also accepts the
three voice choices offered by the client. Eligible heroes can display an earlier
unlocked rarity sprite. Replaying a gender-change request cannot toggle the hero twice.

Five Coffee Grinders increase maximum stamina by one up to 90 and credit reserve stamina.
At 90, the popup previews a reserve refill of 10. A full storage balance rejects the
exchange before spending grinders. On a copied save, the capped exchange raised reserve
stamina by exactly 10, switching a mythic Knight preserved the equipped weapon, and buying
the same 300-gem Backroom track twice with the same request charged once.

## Summon history

The history popup reads separate local character and weapon draw receipts. For
Android 3.57.0 it shows up to 30 batches per tab from the last seven days. The native
decoder takes the item or hero spec, acquisition state and duplicate crystal amount
for each result. A repeated summon contributes one history entry. Draws made on
another server do not have local receipts.

## Heavenhold Secret Shop

The building's popup sends `/lobby-village/buy-shop` with `shopItemId` and
`amount`. Its callback reads `usedPrice` and `AddedItems`. Each unit uses
the next entry in the offer's `Prices` array. The final price repeats, as
in the native `LobbyVillageItemPurchasePopupState.GetTotalPrice` and
`ShopItem.GetPrice` methods.

A snapshot can include an optional `/lobby-village/enter-shop` response
containing `LobbyVillageShopItems`. The server matches the offer to its
saved village slot, checks the building's unlocked slots and daily stock,
debits Soul Points or gems, and grants the configured item. A reconnect
can replay a successful purchase once without applying it again. The local
shop reuses supplied offers when daily counters reset at UTC midnight.
The installed tables provide shop slot levels but omit product definitions.
An import with only `SaleProductIds` can open the popup and has no priced offers.

The main storefront uses a separate `/shop/buy-lobbyshop-item` request with
`ShopItemId`, `Amount` and `SelectedCustomPackageIds`. Its catalog and
package-selection rules are separate from the village's stock.

## Awakening Reset Stones

The hero's Awakening Reset button sends `/user/recall-awakening-nodes` with
the hero's inventory ID. It consumes one Awakening Reset Stone (110002),
returns the materials for the selected hero's open nodes and retains the gold
already spent. The game tracks earned Knowledge rewards separately from
progress towards unclaimed rewards. The reset keeps claimed flags and clears
the awakening tree used to evaluate the remaining objectives. Free nodes
granted by the local editor after this change have their own record and
return zero materials. Older saves provide node flags without that history.

The test account owned no Reset Stones. On an in-memory copy, adding one
test stone let one fully awakened hero recover 4,497 materials across seven
types. Gold and claimed Knowledge stayed identical, and a replay paid zero.

## Hero ascension and retired Boss Rush currencies

The in-game Ascend action looks up the owned hero's regional form, requires all
five limit breaks and checks Training Room occupancy. The installed Global
catalog charges 320 Hero Crystals. Ascension preserves the inventory hero ID,
equipment, level, awakening tree and claimed Knowledge. The web editor's free
ascension preview uses the same regional form lookup.

Two native Shop exchanges settle old Boss Rush holdings. A Huntsman's Memento
grants 10,000 gold. Stellar Essence converts at 3.6 units per Hero Crystal,
rounded up once over the account's combined stacks. Both responses include
the consumed and awarded counts for the game's conversion notice.
[Official Global conversion rates](https://www.guardiantales.com/news/4743)

## Party auto-equipment

The Party Settings screen submits its selected characters together to
`/user/change-characters-equipments`. Each entry names an inventory hero and
its weapon, shield, accessory, two cards, merch and relic. The server validates
the whole selection, transfers the equipped items, then saves one account revision.
An omitted slot unequips that slot. Costumes are edited separately in the game.
Resubmitting the currently equipped items of all 141 armed heroes on an in-memory
copy of the imported account preserved the profile exactly. Signed tests also cover
swapping two heroes' gear, retrying the request and rejecting an invalid last hero.

## Village parties, harvest tickets and airships

The modern Guardian Base Camp exposes 19 party slots. Unlock checks the published
Guardian Level for the requested slot. Change-party accepts owned hero inventory
IDs and applies the slot's role, element or weapon filter. A hero can serve in
several eligible parties simultaneously. Neither action edits the normal combat party.

The Guardian Point ticket popup sends the inventory ID of a 2-, 6-, 12- or 24-hour
ticket and its quantity. The hourly score includes assigned heroes, blessings and
the best available exclusive weapon for each hero. At maximum Guardian experience
the client previews gold at the published conversion rate, rounded up. Locally a
ticket crossing the cap fills the remaining Guardian Points first and converts
the excess to gold.

The inn ticket popup sends just a count and consumes the one-hour Heavenhold
ticket. Its preview includes the inn and productive facilities. The purchase
preserves ordinary harvest clocks and checks Soul Point capacity. The airship
uses the saved next visit and super-visit flag. Its reward scales with the
three manufacture levels and available Soul Point capacity. The local server
schedules the next visit using the installed interval and super-visit probability.

On a copy of the imported account all 76 assignments across the 19 slots passed.
At the Guardian Level cap, a saved 12-hour ticket produced 28,340 gold once
across a retry. In a separate test on that copy, granting two one-hour tickets
and making room for the proceeds yielded 317,310 Soul Points and 1,080 gold.
