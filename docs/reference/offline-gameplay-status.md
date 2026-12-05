# Offline gameplay audit for Android 3.57.0

The starting checkout handled 256 of the 733 game requests identified in the installed
Global Android client. The previous packet logs alone would have missed most of the
work. The audit combined native send methods and their callers, decoded game scripts,
the client's content tables, and historical request counters. Four platform HTTPS
routes use a separate transport. The audit instructions explain how to reproduce
the counts or trace any path back to a game method. [Route audit](route-coverage.md)

## Status as of December 2, 2026

| Status | Game calls | Evidence |
|---|---:|---|
| Already registered at baseline | 256 | Dispatch table at commit `36548cc`. |
| Added and deployed in this audit | 200 | The last running game backend restarted from the updated checkout, returned HTTP 200, and retained the same saved profile checksum. |
| Added and tested since that restart | 93 | Additional coverage includes the original Heavenhold, preserved events and rewards, local guild management, local account previews and clock, and Co-op Expedition room controls. The local backend is stopped. |
| Implemented, needs data | 8 | Shop entry and purchases need matching stock. Yutnori rewards need an active Global event and earned balances. Limited Reset needs an active `HeroRevert` account buff. [Heavenhold shops](../heavenhold-shops.md) |
| Solo practice only | 19 | Co-op Expedition stage start, results, and Retry passed signed backend tests. Arena and Death Match passed local bot matching, battle start, result handling, and statistics reads. Ranked play and ordinary rewards remain open. [Private room](../coop-expedition-private-room.md) |
| Still open | 157 | 21 possible offline gameplay calls, 108 guild or multiplayer calls, and 28 platform or service calls. |
| **Total** | **733** | Distinct game routes from the Android 3.57.0 client. The four registered HTTPS platform routes are counted separately. |

Use the route sheet to assign work. It lists all 733 calls by exact path, status,
work package, and native client evidence. The six previously unsupported calls
seen in the local logs are marked separately. The deployed batch passed automated
checks. Manual testing can confirm how each affected screen behaves in-game.
[Route sheet (CSV)](offline-gameplay-routes.csv)

## What was already in place

The 256 baseline routes include local sign-in and account import, story stage
and quest handling, the existing Tetis progression and editor, Colosseum
defense presets, custom Guild Raid practice, and the original local Kama-ZONE
season controls. These systems may also have new calls in this audit. The
route sheet identifies which individual calls predate it.

The project's earlier Android checks cover the Inn clear, entering and leaving
a Normal World 22 stage, Tetis floor 1, Classic Co-op Fire Defense and return
to the lobby, Colosseum defense preset changes followed by a battle, and the
first battle of Old Kamazone rotation 40. These are specific game flows from
earlier checks. The new route totals measure backend dispatch coverage.
[Project compatibility notes](../../README.md#current-scope)

## What changed

| Area | What works on the local backend | Limits relevant to playing |
|---|---|---|
| Daily Login and Guild Attendance | Both routes deliver the installed rewards. Daily Login loops after 28 claims and Guild Attendance loops after seven. All five reward calendars passed signed tests through rollover. | Existing mock and imported claims count for their original day. Native popups still need Android verification. [Attendance rules](../reference-data.md#daily-login-and-guild-attendance) |
| Standalone stories | The existing stage routes accept all 95 stages across Side Stories, Bridge Story, Short Stories, Memorials and Side Story challenges. Signed tests exercised chapter reads, every stage entry and clear, quest checkpoints, map pickups, and chapter claims. | Matching tilemaps and the standalone map index are required. Menu visibility and playthroughs still need Android checks. [Standalone stories](../reference-data.md#standalone-stories) |
| Tower, Rift and Awakening Dungeon | Start and finish battles, sweep eligible stages and handle the supported refills. The installed Tower catalog has 505 floors in 14 groups. | Stage unlocks, party requirements, tickets and costs still apply. |
| Expedition | Solo Expedition progression, district and stage operations, rankings and practice now have handlers for all 13 known paths. | Solo Expedition, Unexplored Expedition and Co-op Expedition use different protocols. |
| Raid and Colosseum | The remaining Guild Raid practice operations and individual Colosseum rematch refresh work. Boss Rush supports three scored steps, ten team slots, individual rankings and threshold claims. | Its last Global scoring window closed August 18, 2026. A three-team run on a copied save used an in-season test clock. [Boss Rush](../single-raid.md) |
| Fortress Skirmish, Guild Meteor and Dungeon Kingdom Arena | Local castle actions, five basic-course stages, guild records, meteor excavation and scheduled Arena battles can update local progress. | The free practice selector and a scheduled reward-bearing run have different rules. The Fortress shop lacks a usable local coin balance. |
| Unexplored Expedition | Start, finish, read local scores and exchange earned currency during either of the two preserved seasons. | The dates in this build put both seasons in the past. Packet tests used an in-season date. |
| Kama-ZONE | All 24 game paths have handlers, including the remaining presets, Infinity and seasonal shop and mission operations. | Each rotation still depends on the assets and rules in the installed build. |
| Classic Co-op and Co-op Expedition | Classic Co-op can enter its native pre-room flow and save one owned hero. Co-op Expedition remembers viewed narratives and its six combat loadouts. Its private room can issue an opt-in solo practice match, and its per-stage Hall of Fame opens with empty standings. | Fire Defense uses the regular party leader. Co-op Expedition practice has no rewards or progress. Its native launch and return still need APK confirmation. |
| Arena | The opt-in trial uses the selected three-hero preset, a stock bot team, and a preserved Arena map. The practice result leaves trophies, entries, record and save unchanged. | The original European daily windows still apply. The actual APK launch and result screen still need checking. [Arena bot practice](../arena-bot-practice.md) |
| Death Match | The opt-in Free-for-All trial uses the selected three-hero preset and five stock bot squads on an installed Death Match map. It tests cancellation, preparation, start and results without changing the saved account. | The original European daily windows still apply. APK gameplay still needs checking. [Death Match bot practice](../death-match-practice.md) |
| Heavenhold, Farm and Pasture | Manage village buildings, upgrades, workers, occupants and portals. Plant, harvest, craft, fish, run the aquarium, use mystery-pot recipes and host farm villagers. Pasture supports feeding, bonding, the monster book and its rewards. | Locally started construction has a recorded refund. Farm regrowth, fishing rolls and within-rarity species selection use local rules. |
| Knight Training and Guardian Base Camp | Enroll eligible guests, finish training objectives, redeem selected rewards, unlock Training Room slots, advance Guardian Level and claim milestones. | Imported enrollments and already-claimed rewards carry forward. |
| Collection Book and equipment | Claim individual hero objectives, equipment discoveries, sets and mastery levels. Set and mastery claims apply their combat bonuses. Preview a new engraving and keep or discard the result using the active forge costs. | All 17 mastery levels and 20 bonus values matched the imported profile. The Book discovers gear when opened. Engraved or limit-broken donor refunds remain unresolved. |
| Relics and summons | Evolve eligible relics, decompose them for stones and view local summon history. History shows the latest 30 batches per tab within the past seven days. | Two relics on a copy of the imported account passed both upgrades. The client supplies upgrade prices and decomposition yields. The local forge uses an inferred distribution for new base rolls. [Relic forge](../relic-forge.md) |
| Daily Missions and Myth Compass | Track objectives, claim daily rewards and redeem all four Compass steps, including item, selection-box and character rewards. | A copy of the imported account met all 24 Compass checks. Scheduled daily bonuses use the event calendar. |
| Guardian Pass, mail and minigames | Resolve earned Guardian Pass missions and reward tiers. Open eligible preserved ordinary mail. Retain arcade best scores and the separate Succubus Café and Survival saves. | Mail delivery requires an actual saved letter. Ads, publisher rewards and paid subscriptions use separate systems. [Mailbox guide](../inbox.md) |
| Account and Backroom | Save a room hero, coordinates, wallpaper, music and favorites. Switch eligible hero appearances, change the Knight's voice and exchange Coffee Grinders for stamina. | Media playback requires the corresponding client file. |
| Village theatre and Secret Shop | Claim first-view rewards for the 42 published plays when their quest or item requirement is met. Buy stocked Secret Shop items when the import includes the price and payout. | The tested save held four shop product IDs and zero priced offers. Its real shop cannot grant a purchase until the offer data is available. [Theatre guide](../one-act-play.md) |
| Heroes and equipment | Apply party auto-equipment in one transaction, ascend eligible rare heroes and use an Awakening Reset Stone. | Reset returns paid node materials. Claimed Knowledge persists. A copy of the account round-tripped all 141 armed heroes' equipment. |
| Materials, merch and old currencies | Synthesize Awakening Stones through Latent, convert legacy stone stacks, sell merch and exchange preserved World Exploration and Boss Rush currencies. | Stone synthesis enforces the published per-grade costs and weekly limits. The legacy same-grade swap menu closed with Season 3. [Awakening Stones](../awakening-stones.md) · [Merch exchange](../merch-trade.md) |
| Village parties and tickets | Change or unlock Guardian Base Camp parties, harvest inn and Base Camp tickets, and collect airship visits. | At the imported account’s Guardian cap, a 12-hour ticket paid 28,340 gold once across a retry. |
| Scheduled events | Claim new-guardian attendance, redeem Roadmap nodes and leftover points, and use eligible returning-player attendance, missions and shop offers. Open saved seasonal Achievement records and standings. | Global dates and account eligibility still apply. The test account had no qualifying return record. The final Achievement season ended December 10, 2024. [Live events](../live-events.md) |

The six previously unhandled paths still present in the starting installation's
historical counters were `/pasture/enter`, `/heavenholdfarm/create-building`,
`/guild-meteor/refresh`, `/garage/sweep-stage`, `/guild/request-item` and
`/coop-expedition/mark-narrative`. All six now have handlers. The other historical
misses had already acquired handlers before this audit. Their old failure counters
remain in the database.

## What the tests establish

Signed packet tests exercise the normal route dispatcher. Temporary databases and
in-memory copies cover imported and new accounts, including rejected requests,
reconnects, duplicate rewards and repeat purchases. Tests using private reference
files used the installed 3.57.0 data. The December 2 runs covered 1,742 test
cases across all 15 groups with no failures. The optional eight-floor Kama-ZONE
test passed separately using the installed EU data. This audit has no new client
playthroughs for the added routes.

## Remaining calls

The live inventory prints the individual routes and their family. Run it from the
project directory to see the list for your exact checkout.

```powershell
.\.venv\Scripts\python.exe -m scripts.audit_routes --remaining
```

The largest remaining offline groups are Co-op Expedition stages and rewards,
summons, and live-event features. Several shops and equipment exchanges
also have outstanding local actions. The guild and multiplayer group also contains features with genuine peer or
shared-world state. The service group includes sign-in providers, purchase processing
and ads. An absent direct caller is recorded explicitly in the JSON audit and is
insufficient on its own to establish that a feature was removed.

The legacy Heavenhold calls have real UI callers. Earlier saves can reach the old
village after clearing stage 110010014 and before opening stage 100190001. The 16
operations expect a different village resource, a 72-spot map and different production
timers. The linked route breakdown identifies the corresponding dependency for each
operation. [Legacy Heavenhold breakdown](route-coverage.md#legacy-heavenhold-village)

## Work packages for parallel development

The route sheet assigns each remaining path to one package. The first nine
packages cover the offline candidates. Shop stock, summon banners, and
wrapper-only client calls can be investigated independently. Give the
multiplayer transport and the shared guild state to separate contributors.
The tables below list the required evidence for each group.

| Work package | Calls still needing work | Starting point and dependency |
|---|---:|---|
| Modern village | 0 | All eleven previously open calls passed automated checks. The copied save completed all four saved complaints and a dispatch. Recruitment used an eligible test roster. [Civil Affairs Center](../civil-affairs-center.md) |
| Legacy Heavenhold | 0 | Entry, harvest, construction, demolition, portals, and the original six-hour Princess gift passed on a copy of the account with pre–World 19 flags. [Legacy Heavenhold](../legacy-heavenhold.md) · [Building operations](legacy-heavenhold-buildings.md) |
| Bingo and Marble | 0 | Bingo passed a full recorded season rotation. Marble passed ordinary and fixed draws, both lap formats and monopoly payouts on eligible copies. Both modes use the preserved event dates. |
| Other live events | 3 | Capsule Machine, Roulette, Slime Juice, live points, all 90 Hero Growth milestones, and Speed Quiz passed historical checks. Yutnori claims and cash exchange use the installed 48 milestones and nine offers when a saved record and a valid Global window are present. [Hero Growth](../hero-growth-event.md) · [Speed Quiz](speed-quiz.md) |
| Achievements and visitors | 0 | Personal and one-member guild point claims, trophies, and Backroom gifts and friendship rewards passed historical tests. The last Achievement season ended in 2024. |
| Co-op stages and rewards | 10 | Start, settle, and retry an opt-in solo practice match with one hero on the signed backend. Ordinary clears and rewards still need battle settlement. Random-stage retries use shared matchmaking. One path concerns Extreme rewards in Escape. Five Co-op pass wrappers have no direct caller or saved pass. [Private room](../coop-expedition-private-room.md) |
| Shops | 8 | Four handlers work with matching stock. The other routes still need generic or costume offers, or the Fortress currency spec and a way to earn its balance. [Heavenhold shops](../heavenhold-shops.md) |
| Inventory and summons | 8 | Evolution Stones, expired limited mileage, and all six Summon Festival milestones passed on copies of the imported account. Limited Reset passed with an eligible saved buff. Start Dash and pickup exchanges still need a usable catalog and eligible tickets. [Exchange guide](../evolution-stone-exchange.md) |
| Account and utility calls | 3 | Equipment repair, the local user summary, and profile decoration passed automated checks. The retained Orbital, Farm and Builder paths still lack a confirmed in-game caller. The Orbital ranking screen uses its separate registered list route. [Equipment repair](../equipment-repair.md) · [Profile decoration](../profile-decoration.md) |
| Co-op rooms and matching | 15 | Local room creation, role and preset updates, Ready, leave, room-code lookup, and rejoin passed signed tests. Browsing returns the local public room list, while private chat and emotes reach the host. Shared matchmaking and synchronized battles still need a separate host. [Private room](../coop-expedition-private-room.md) |
| Guild and social features | 38 | The signed-in player can create, edit, rename, leave or disband a one-member guild. Creation costs 20,000 gold and renaming costs 2,000 paid gems. Guild notices, local application dismissal, expulsion acknowledgment and Friends preferences persist. Invites and other shared features need multiple accounts. |
| Live PvP rooms and matching | 71 | Arena and Death Match practice use the client's bot controllers without standings, rewards or a playroom host. Live matches across clients need peer state, synchronization, and result authority. |
| Services and external integrations | 28 | Legacy signup and clock resynchronization use the local identity and server time. Account previews verify local tokens and show the character saved in World 1. Purchases, ads, provider account operations and publisher services need their own integrations. |

Of the 21 offline candidates, 11 have at least one identified direct native
caller. The other ten need more reachability evidence. None of the 157 open calls
appears in this save's cumulative request counters. The route sheet includes
client methods so contributors can investigate calls that their own playthroughs
have yet to send.

Each package can develop its handler, fixture and focused packet tests in its
own branch. Coordinate the final wiring in `guardian_tales/runtime/bootstrap.py`
and `tests/groups.json`, which all packages may need to edit. For a state-changing
call, verify the reply through normal signed dispatch and confirm persistence,
reconnect and retry behavior on a throwaway save. Record any calendar, catalog
or client asset dependency with the result.

### Evidence contributors can collect independently

| Area | Evidence needed |
|---|---|
| Lobby and costume shops | Matching shop-entry offers with product IDs, price, currency, limit, eligibility and reward. The installed shop category tables only supply tab definitions. [Shop contract](../heavenhold-shops.md) |
| Fortress Exchange Center | The client looks up coin item 21644, which is absent from the installed item table. The saved account has no earned Fortress coin balance and free practice pays none. Both a compatible item definition and an earned balance are needed. |
| Classic Co-op Extreme | A preserved Extreme qualification award and a saved account that actually unlocked it. The client retains an award field, but the installed Co-op table leaves it empty and this save has no Escape clear record. |
| Jump ticket | A matching before-and-after account pair from a genuine use, including the full Knight refund and World 19 stage, quest, and collectible changes. The installed table supplies exchange rates but leaves those saved-state transitions unspecified. |
| Start Dash, step-up and pickup summons | A dated `/summon/on-event` response and corresponding `UserShop` state with live banner IDs, dates, weighted pools, and eligible counters. Start Dash's first two weapon selection boxes and the hero selection box match the installed item table. Paid step-up rewards vary by edition. The local save has 96 of the 200 tickets needed for its ordinary pickup exchange and no collaboration tickets. [Start Dash](https://www.guardiantales.com/news/4608) · [Pickup tickets](https://guardiantales.com/news/4531) |
| Yutnori | A playable Global event period and a saved Web Event record with earned points or cash. The installed Global period is a four-second placeholder and the imported account has no such record. The minigame uses a separate web service to earn these balances. [Yutnori contracts](web-event.md) |
| Limited Reset | A saved and unexpired `User.Options.AccountBuffs.HeroRevert` from an eligible event. This account has no such buff. The local handler refunds accumulated experience, paid awakening materials, and stored awakening gold for an eligible hero. [Limited Reset](../hero-limited-reset.md) |
| Co-op stage start, finish and treasure | A signed ordinary multiplayer battle start and settlement from a completed test run. The installed stage table contains the rewards and bonus chest price. |
| Champion Arena | The two-sided ban and pick sequence, captured from an eligible room through room revisions, both players' picks, final order and match launch. The client can resolve its own pick timeout. The existing Arena bot squads each contain three heroes and supply no reserve pool or opposing draft decisions. |
| Legacy Farm state change, Builder command, item expiration and Orbital personal ranking | A client action and its matching request and response. For GardenId, include the garden state before and after the action. The Orbital screen calls the public-ranking list rather than the personal wrapper. Only inbox entries expose an expiration field in the ordinary inventory and mail schemas. |

## Route totals for this build

The December 2, 2026 verified route sheet records **576 of 733** native game paths. This includes **320 newly registered paths** since commit `36548cc`. The table counts code registrations. The mode notes above give the tested behavior and known limitations.

### New handlers with verified local inputs (293)

Join the prefix and action in each row to form the exact request path.

| Prefix | Paths | Actions |
|---|---:|---|
| `/achievement/` | 6 | `claim-guild-rewards`, `claim-missions`, `claim-rewards`, `enter`, `get-rankings`, `unlock-trophy` |
| `/auth/` | 3 | `get-previews`, `get-server-time`, `sign-up` |
| `/collection/` | 6 | `check-new-item`, `claim-hero-knowledge`, `claim-item-mastery`, `claim-new-collection`, `claim-new-collection-all`, `claim-new-item-all` |
| `/colosseum/` | 1 | `refresh-rechallenge` |
| `/coop-expedition/` | 13 | `animate`, `apply-slots`, `chat`, `create`, `get-room-list`, `get-stage-id-by-room-id`, `get-stage-rankings`, `join`, `leave`, `mark-narrative`, `select-character`, `select-stage`, `set-ready` |
| `/escape/` | 2 | `enter`, `select-characters` |
| `/exchange/` | 6 | `boss-rush-token`, `evolve-stones`, `hero-ascend-ticket`, `kamazon-land`, `material`, `merch` |
| `/expedition/` | 6 | `claim-district-reward`, `claim-special-collectibles-play-rewards`, `interact-collectibles`, `interact-special-collectibles`, `open-stage`, `upgrade` |
| `/friend2/` | 2 | `allow-request`, `set-checked` |
| `/garage/` | 7 | `add-loss-time`, `clear-stage`, `end-stage`, `open-stage`, `reset-playcount`, `start-stage`, `sweep-stage` |
| `/guardian-pass/` | 2 | `claim-missions`, `skip-level` |
| `/guild-arcade/` | 3 | `end-stage`, `enter`, `start-stage` |
| `/guild-meteor/` | 3 | `claim-pickaxe`, `excavate`, `refresh` |
| `/guild-punchking/` | 4 | `buy-items`, `claim-all-point-rewards`, `claim-point-rewards`, `set-message` |
| `/guild-raid2/` | 3 | `abandon-stage`, `claim-season-rewards`, `get-battle-infos` |
| `/guild-war/` | 8 | `claim-rewards`, `end-single-stage`, `get-member-battle-records`, `give-up-castle`, `marking-castle`, `start-single-stage`, `upgrade-defense`, `upgrade-offense` |
| `/guild/` | 14 | `cancel-request-join`, `change-information`, `change-notice`, `change-notice/v2`, `check-name`, `commit-expelled`, `create`, `disband`, `get-guild-name`, `get-guild-profile-card`, `get-online-member-list`, `leave`, `rename`, `request-item` |
| `/heavenhold/` | 16 | `basecamp/change-party`, `basecamp/unlock-party`, `enter`, `harvests/all/v2`, `harvests/basecamp`, `harvests/basecamp/ticket`, `harvests/use-ticket`, `harvests/visitor`, `recv-gift`, `remove`, `swap-building`, `unlock-portal`, `upgrade-building`, `upgrade-cancel`, `upgrade-complete`, `upgrade-portal` |
| `/heavenholdfarm/` | 26 | `catch-fish`, `change-aquarium-theme`, `change-building`, `collection-claim-fishes`, `collection-updated`, `craft-mysterypot-recipe`, `create-building`, `dispose-fish`, `evolve-material`, `harvest`, `lock-fish`, `move-building`, `move-fish`, `move-obstacle-spot`, `multi-plant`, `plant`, `remove-building`, `remove-obstacle`, `summon-villager`, `summon-villager/v2`, `unlock-fish`, `upgrade-building`, `upgrade-cancel`, `upgrade-complete`, `use-bait`, `use-blueprint` |
| `/inbox/` | 2 | `open`, `open-all` |
| `/item/` | 7 | `apply-engrave-options`, `change-engrave-options`, `decomposition-relic`, `evolve-material`, `evolve-relic`, `exchange-evolvestone`, `exchange-material` |
| `/kamazonland/` | 8 | `apply-preset`, `apply-set-preset`, `buy-gacha`, `buy-random-box`, `claim-likeability-reward`, `get-except-item-spec-ids`, `infinitize`, `sweep` |
| `/knight-training/` | 3 | `claim-all`, `claim-world-clear`, `set-cleared` |
| `/live-event/` | 27 | `buy-items-by-live-event-cash`, `claim-all-live-point-rewards`, `claim-attendance-day-rewards`, `claim-bingo-draw`, `claim-bingo-fixed-draw`, `claim-giant-gacha-machine-draw-rewards`, `claim-giant-gacha-machine-giveaway-reward`, `claim-live-point-rewards`, `claim-marble-all-laps-rewards`, `claim-marble-draw`, `claim-marble-fixed-draw`, `claim-marble-laps-rewards`, `claim-marble-monopoly-rewards`, `claim-quiz-rewards`, `claim-roadmap-point-remaining-rewards`, `claim-roadmap-point-rewards`, `claim-roadmap-point-selected-rewards`, `hero-growth-event/claim-all`, `hero-growth-event/set-cleared`, `quiz-answer`, `set-up-quiz-board`, `skip-bingo-round`, `slime-juice/claim-coin-reward`, `slime-juice/claim-sns-reward`, `slime-juice/end`, `slime-juice/upgrade`, `turntable-draw` |
| `/lobby-village/` | 27 | `accept-complaints`, `add-interaction-count`, `buy-shop`, `change-basecamp-party`, `change-building-asset`, `charge-refuse-count`, `claim-complete-complaints`, `claim-service-point-rewards`, `deploy-characters`, `finish-dispatch`, `harvest-basecamp-ticket`, `harvest-inn-ticket`, `harvest-visitor`, `refresh-complaints`, `refuse-complaints`, `remove-building`, `start-dispatch`, `summon-settler`, `summon-villager/v2`, `swap-building`, `unlock-basecamp-party`, `unlock-building`, `unlock-portal`, `upgrade-building`, `upgrade-building-cancel`, `upgrade-building-complete`, `upgrade-manufacture` |
| `/merch/` | 1 | `sell/v2` |
| `/mini-game/` | 2 | `load`, `save` |
| `/mission/` | 5 | `claim-compass-all`, `claim-compass-step`, `claim-daily-all`, `claim-daily-reward`, `claim-event-all` |
| `/my-room/` | 5 | `buy-item`, `changes`, `claim-friendship-reward`, `mark-favorites-music`, `visitor-gifts` |
| `/party/` | 1 | `get-presets` |
| `/pasture/` | 20 | `bond-monster`, `bond-monster-all`, `change-accessory`, `change-observation-building`, `claim-affinity-reward`, `collection-claim-monsters`, `donate`, `enter`, `feed-monster`, `feed-monster/v2`, `giveaway-monster`, `interact-observation-building`, `pray-monster/v2`, `record-score`, `reject-monster`, `release-monster`, `tutorial`, `upgrade-building`, `upgrade-npc`, `visit-monster` |
| `/preset/` | 1 | `get-presets-from-type` |
| `/return-event/` | 3 | `claim-day-rewards`, `claim-mission`, `claim-point-rewards` |
| `/rift/` | 10 | `add-loss-time`, `beat-monsters/v3`, `buy-gnome-gold-dungeon-ticket`, `clear-stage/v2`, `end-stage`, `open-stage/v3`, `reset-playcount`, `set-evolvestone-reward`, `start-stage`, `sweep-stage/v2` |
| `/single-raid/` | 10 | `challenge`, `claim-rewards`, `conclude`, `end-practice`, `end-stage`, `enter`, `get-rankings`, `set-rules`, `start-practice`, `start-stage` |
| `/summon/` | 2 | `claim-festival-event-rewards`, `history` |
| `/tower/` | 5 | `clear-stage/v3`, `end-stage`, `enter`, `open-stage`, `start-stage` |
| `/training-room/` | 1 | `unlock` |
| `/unexplored-expedition/` | 6 | `buy-shop-item`, `claim-rank-reward`, `end-battle`, `enter`, `get-my-ranking`, `get-top-rankings` |
| `/user/` | 16 | `ascend-character`, `change-characters-equipments`, `change-gender`, `change-sprite-rank`, `change-voice`, `claim-guardian-level-rewards`, `claim-one-act-play-rewards`, `exchange-mileage`, `fix-character-equipments`, `get-user-summary`, `guardian-level-up`, `open-profile-sticker-pack`, `recall-awakening-nodes`, `set-profile-board`, `set-profile-stickers`, `use-stamina-pieces` |

### Implemented handlers awaiting matching data (8)

Join the prefix and action in each row to form the exact request path.

| Prefix | Paths | Actions |
|---|---:|---|
| `/live-event/` | 3 | `buy-items-by-web-event-cash`, `claim-all-web-point-rewards`, `claim-web-point-rewards` |
| `/shop/` | 4 | `buy-heavenholdfarmshop-item`, `buy-heavenholdshop-item`, `enter-heavenholdfarmshop`, `enter-heavenholdshop` |
| `/user/` | 1 | `account-buff-recall-character-growth` |

### Registered for solo practice (19)

Join the prefix and action in each row to form the exact request path.

| Prefix | Paths | Actions |
|---|---:|---|
| `/arena/` | 8 | `cancel-matching`, `end-stage`, `enter`, `get-battle-infos`, `get-my-ranking`, `get-rankings`, `request-matching`, `start-stage` |
| `/coop-expedition/` | 3 | `end-stage`, `rechallenge`, `start-stage` |
| `/deathmatch/` | 8 | `cancel-matching`, `end-stage/v2`, `enter`, `get-my-ranking`, `get-rankings`, `prepare-stage`, `request-matching`, `start-stage` |

### Outstanding local gameplay candidates (21)

Join the prefix and action in each row to form the exact request path.

| Prefix | Paths | Actions |
|---|---:|---|
| `/builder/` | 1 | `command` |
| `/coop-expedition/` | 6 | `open-bonus-treasure`, `pass/claim-all`, `pass/claim-mission`, `pass/claim-mission-all`, `pass/claim-one`, `pass/skip-level` |
| `/escape/` | 1 | `claim-extreme-open-reward` |
| `/guild-war/` | 1 | `buy-items` |
| `/heavenholdfarm/` | 1 | `change-state` |
| `/item/` | 2 | `expire`, `use-jump-ticket` |
| `/shop/` | 3 | `buy-costume-collection`, `buy-lobbyshop-item`, `buy-random-set-costume` |
| `/summon/` | 5 | `claim-start-dash-rewards`, `paid-gem-step-up-event-character`, `start-dash-character`, `use-collaboration-pickup-ticket`, `use-pickup-ticket` |
| `/tower-infinity/` | 1 | `get-my-ranking` |

### Outstanding guild and multiplayer calls (108)

Join the prefix and action in each row to form the exact request path.

| Prefix | Paths | Actions |
|---|---:|---|
| `/arena/` | 3 | `report-abuser/v2`, `report-connection-failed`, `select-characters` |
| `/champion-arena/` | 13 | `cancel-matching`, `end-pick`, `end-stage`, `enter`, `get-battle-records`, `get-my-ranking`, `get-rankings`, `pick-character`, `request-matching`, `select-bans`, `start-pick`, `start-stage`, `win-by-default` |
| `/chat/` | 6 | `channel`, `guild`, `guild/coop`, `invite-coop`, `move-channel`, `whisper` |
| `/coop-expedition/` | 7 | `cancel-matching`, `give-like`, `kick`, `request-matching`, `save-troll`, `set-private-room`, `set-recruiting` |
| `/deathmatch/` | 7 | `create`, `join`, `leave`, `save-troll`, `select-characters`, `set-ready`, `set-team` |
| `/escape/` | 8 | `cancel-matching`, `chat`, `kick`, `request-join`, `request-matching`, `save-troll`, `set-private-room`, `set-ready` |
| `/friend2/` | 12 | `accept`, `check-friend`, `invite-coop`, `presence`, `receive-gift`, `receive-send-gift`, `remove`, `request`, `search`, `send-gift`, `visit-farm`, `visit-pasture` |
| `/friendly-arena/` | 16 | `apply-preset-change`, `cancel-matching`, `chat`, `create`, `end-stage`, `join`, `kick`, `leave`, `request-matching`, `select-character-orders`, `select-host`, `select-mode`, `select-stage`, `set-observer`, `set-ready`, `start-stage` |
| `/friendly-deathmatch/` | 16 | `apply-preset-change`, `cancel-matching`, `chat`, `create`, `end-stage`, `join`, `leave`, `request-matching`, `select-character-orders`, `select-host`, `select-mode`, `select-stage`, `set-observer`, `set-ready`, `set-team`, `start-stage` |
| `/guild-castle/` | 6 | `accept-or-decline-duel`, `allocate-entity-id`, `broadcast`, `challenge-to-duel`, `finish-duel`, `send` |
| `/guild/` | 14 | `accept-applicant`, `accept-invite`, `change-member-type`, `decline-applicant`, `decline-invite`, `expel-member`, `invite-coop`, `receive-item`, `request-invite`, `request-join/v2`, `search`, `search-invitee`, `search-invitee-hashtag`, `send-item` |

### Outstanding service calls (28)

Join the prefix and action in each row to form the exact request path.

| Prefix | Paths | Actions |
|---|---:|---|
| `/abuser-report/` | 2 | `get-today-report-count`, `report` |
| `/ad/` | 5 | `enable-radar`, `garage-refill-playcount`, `get-inbox-reward`, `upgrade-accelerate-heavenhold`, `upgrade-accelerate-lobby-village` |
| `/auth/` | 7 | `answer-captcha`, `bind-account`, `check-transfer-kong`, `find-account`, `get-captcha`, `get-info-for-transfer-kong`, `transfer-kong` |
| `/inbox/` | 1 | `use-kong-coupon` |
| `/kakao/` | 3 | `claim-inbox`, `log-cash-item`, `use-coupon` |
| `/shop/` | 5 | `claim-subscribe`, `fallback-invoice-cashshop-item`, `invoice-cashshop-item`, `reserve-cashshop-item`, `set-user-age` |
| `/test/` | 1 | `echo` |
| `/user/` | 3 | `claim-survey-rewards`, `get-web-event-token`, `report` |
| `/web-event/` | 1 | `invoke` |
