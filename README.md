# Guardian Tales Local Server

Run a private Guardian Tales save on your PC, open it in the Android client, and use a browser dashboard to manage your roster or set up a practice battle. The supported build is **Guardian Tales 3.57.0, Google Play, European service (version code 431)**. Each backend serves one local account.

- **Playing on Windows?** Start with the [Windows launcher quick start](#windows-launcher-quick-start).
- **Running from source?** Follow the [imported-account setup](#set-up-an-imported-account).
- **Already playing locally?** Jump to the [inventory editor](#inventory-editor) or the [seven game-mode tabs](#game-modes).
- **Checking whether something works in-game?** See [current scope](#current-scope) for the difference between Android observations and host tests.

## Windows launcher quick start

The portable launcher includes Python, the local server and the web dashboard. To play, you also need MuMu Player 12 on Windows x64 and the game files and account backup from Drive.

1. **Download the launcher.** Download [Guardian-Tales-Launcher-Windows-x64.zip from the latest release](https://github.com/yagoaresarmesto/guardian-tales-local-server/releases/latest/download/Guardian-Tales-Launcher-Windows-x64.zip). Extract the whole ZIP to a folder you can write to, then double-click `Launcher.exe`.
2. **Prepare the Drive files.** Download `content-manifest.json`, all the content ZIP parts, your `guardian-tales-save-import-*.zip` account backup and the matching game package (`.apks`, or the base APK and its splits) into a separate folder. If Drive wrapped the files in `drive-download-*.zip` archives, extract those outer archives. Keep the original content ZIP parts compressed beside the manifest and leave the save ZIP intact.
3. **Import your account and resources.** Select **Setup → Choose Drive folder** and pick that folder. When the import finishes, the launcher opens **Play** and shows **Game files verified** and **Account ready**.
4. **Install the game in MuMu.** Create and start a dedicated Android 12 instance in MuMu Player 12. Leave it on the Android home screen. In **Play**, click **Refresh MuMu**, select that instance and choose **Install APK files**. Select the single `.apks` file or all the matching APK splits together with the base APK.
5. **Enter the lobby.** Click **Play**. The launcher starts the local services, connects the selected MuMu instance and opens Guardian Tales. Choose **Login as Guest** in the game to load the imported account.

For later sessions, open the same `Launcher.exe`. To update the launcher and bundled backend to the latest published version from `main`, stop the session and click **Check for updates**. Your save, resources and emulator selection stay in `Player data`. [Full launcher guide](docs/windows-launcher-preview.md)

## Inventory editor

Use the standalone dashboard for save edits. Run this from the repository root after restoring your save and importing the matching content.

```powershell
.\.venv\Scripts\python.exe -m guardian_tales inventory-panel --open
```

You can browse while playing. To save changes, close Guardian Tales, choose **Services → Game backend → Stop** in the standalone dashboard, and confirm the edit. Choose **Restart** for the game backend and reopen the game when finished. The editor writes to your working SQLite database. Keep a separate backup before making changes you may want to undo. [Open the standalone dashboard](http://127.0.0.1:17661/)

| Inventory tab | What you can do |
| --- | --- |
| **Heroes** | Browse owned heroes by sprite, form and stars. Level, evolve, awaken or bless a hero for free. **Max hero** applies all eligible upgrades, including Ascension or Myth where supported. **Hero Reset** previews a return to level 1. |
| **Equipment** | Browse standard weapons, shields and accessories by type or stars (1★–6★), including a dedicated collaboration weapon filter. Add an exact variant, raise its level, limit break it or engrave an eligible exclusive weapon. |
| **Relics** | Choose a family and rarity (1★–5★), add a relic, or edit the basic options and sub-options on an owned copy. Both equipment and relics support **Max selected** within each slot’s catalog limits, plus individual or bulk lock, unlock and deletion. |
| **Merch** | Browse owned copies or use **Add merch** to choose a piece and its stars. **Max merch** raises the selected copy to its family's highest stars and level. Both actions are free. |
| **Consumables** | Find an owned stack and change its quantity within the item limit. |
| **Mastery** | Allocate Guardian Mastery points by class, preview the resulting bonuses and save the allocation. |
| **Account** | Edit player identity, wallet and materials. Pick a hero for Evolution or Myth Stones, or a world for Purple Coins. Review pending balances before applying them together. |

**Add hero** lists the collectible heroes missing from the save, including collaborations. Each recruit starts at level 1 in its original form. Evolved, Ascended and Myth forms count as owned. The two Knights share one story choice, as do Fei and Mei. Saving checks ownership again, including when two tabs try to recruit the same hero. [Inventory controls and bulk actions](docs/dashboard.md#inventory)

## Game modes

Open **Game modes** in the standalone dashboard, or use the dashboard served by the running backend. [Open the backend dashboard](http://127.0.0.1:17658/)

| Tab | What you can set up |
| --- | --- |
| **Raid** | Inspect four bosses on the encounter map. Select an original season or build a custom rotation with a boss and element per slot and a shared HP-per-bar setting. |
| **DKA** | Preview the slime and its weakness for any day in the three seven-day Dungeon Kingdom Arena rotations. |
| **Guild Wars** | Preview cooperative attack, cooperative defense, fortress siege and castle defense. Use the siege and Castle 21 presets for practice. |
| **Kama-ZONE** | Choose an event season or switch to **Old Kamazone** for one of the 40 preserved permanent rotations in the matching pack. |
| **Expedition** | Enable Solo Expedition practice from the tab header. Pan and zoom the ten-district map, then select a stage to edit its enemy level or apply one level to every stage. |
| **Orbital Lift** | Browse the ascending Tetis shaft (1–1,000) and descending Colony shaft (1,001–1,500). Select a cabin to load its enemy board. Edit formations, enemy levels and eligible elite modifiers, or set the next playable floor. |
| **Tetis** | Edit cleared floors across the three chapters. Manage Guardian Tactic training and specialties in seasons 2 and 3, along with the spell and artifact loadout. |

Season and enemy-table settings live alongside the reference data. Orbital Lift progression and Tetis account edits use the working save. Each tab gives the reload steps for its changes. [Practice controls, CLI commands and mode guides](docs/dashboard.md#game-modes)

## Set up an imported account

The documented setup uses Windows, Python 3.11+, Git, OpenSSL and a dedicated MuMu Player 12 instance running Android 12. The source checkout contains the server and dashboard. Supply the matching APK and splits, common content pack, and your own private save separately. The backend uses the Python standard library. The standalone dashboard installs its optional artwork and name readers on first use when needed. [Windows and PyCharm setup](docs/pycharm.md)

### 1. Prepare the checkout and content

In PowerShell, clone the project and create a virtual environment. Run the remaining commands from this repository root.

```powershell
git clone https://github.com/yagoaresarmesto/guardian-tales-local-server.git
cd guardian-tales-local-server
py -3.11 -m venv .venv
```

Place `content-manifest.json` and all ZIP parts from the same pack in `local/downloads/`. Leave the parts compressed. Import into a new or empty output directory, then check the result.

```powershell
.\.venv\Scripts\python.exe -m guardian_tales content import --manifest local/downloads/content-manifest.json --output local/client-data
.\.venv\Scripts\python.exe -m guardian_tales content check --data-dir local/client-data
```

The published EU pack provides the English/Spanish baseline. Additional languages, artwork and practice catalogs depend on the pack you import. [3.57.0 EU content release](https://github.com/yagoaresarmesto/guardian-tales-local-server/releases/tag/content-3.57.0-eu-20261117) · [File placement and verification](docs/offline-content.md)

### 2. Restore the account before the first backend start

Keep your original backup. An empty state directory starts a new account. Choose the instructions for your save format.

**SQLite backup.** With the backend stopped, extract your save ZIP or place the complete `server.sqlite3` in `import/`. Copy it into the working state directory. This command refuses to overwrite an existing save.

```powershell
New-Item -ItemType Directory -Path .\local\state -Force | Out-Null
[System.IO.File]::Copy((Resolve-Path -LiteralPath '.\import\server.sqlite3').Path, (Join-Path $PWD.Path 'local\state\server.sqlite3'), $false)
```

**Account-snapshot JSON.** Inspect the snapshot and import it into an empty state directory.

```powershell
.\.venv\Scripts\python.exe -m guardian_tales snapshot inspect --input .\import\account-snapshot.json
.\.venv\Scripts\python.exe -m guardian_tales snapshot import --input .\import\account-snapshot.json --data-dir .\local\state
```

The working database stays on the PC. If you choose a different state or reference directory, pass the same paths to the backend and standalone dashboard. [SQLite restore](docs/official-save-experiment.md#restore-an-existing-local-account-into-a-clean-client) · [JSON snapshot import](docs/official-save-experiment.md#inspect-and-import-a-snapshot)

### 3. Start the local game

Generate the client certificates from the checkout on first setup.

```powershell
.\.venv\Scripts\python.exe -m guardian_tales client-cert
```

The backend checks the server certificate at startup and renews it when less than 48 hours remain or it has expired. Open **Services** for the server and CA expiration dates in your local time zone. [Replace an expiring CA](docs/mumu-client.md#replace-an-expiring-or-expired-ca)

Start the **game backend** and **resource CDN** in separate PowerShell terminals. Keep both running during play.

The backend reuses prepared game data across restarts. The first load builds the cache automatically. [Static data cache and optional LZ4 support](docs/architecture.md#static-data-after-a-restart)

```powershell
# Terminal 1
.\.venv\Scripts\python.exe -m guardian_tales serve --data-dir local/state --cert-dir local/client-tls --reference-dir local/client-data/reference
```

```powershell
# Terminal 2
.\.venv\Scripts\python.exe -m guardian_tales assets --resource-root local/client-data/resources/files --reference-dir local/client-data/reference --port 18081 --journal local/cdn-requests.jsonl
```

Check the [backend health response](http://127.0.0.1:17657/health) and the [CDN resource index](http://127.0.0.1:18081/master-global-v3.57.0/Android.index). In a third terminal, follow the MuMu guide’s short routing check and play-session command using your dedicated instance’s index and name. Wait for **BRIDGE READY**, open Guardian Tales, and choose **Login as Guest** to load the restored account. Verify that the lobby shows the roster you expected. [MuMu play-session guide](docs/mumu-client.md#4-run-a-short-routing-check-then-the-play-session)

To finish, stop the bridge first with **Ctrl+C** and wait for **BRIDGE INACTIVE**. Then stop the other services. Stop the backend before making a plain file copy of `local/state/server.sqlite3`. [Shutdown and restoration](docs/mumu-client.md#5-stop-and-restore)

With the supported content pack, the local lobby automatically displays your active game mode settings. Existing installations can update the project, restart the backend and local CDN, and reopen the game. See [local lobby notice](docs/client-integration.md#local-lobby-notice) for artwork and overrides.

On Apple Silicon, use the [Mac emulator connectivity check](docs/macos-bridge.md) to select a MuMuPlayer Pro instance and verify the backend from inside Android. BlueStacks Air can use the same transport when its instance exposes ADB. The Mac command provides loopback forwarding. Stock APK lobby access on macOS is pending.

## Current scope

<<<<<<< Updated upstream
| Evidence | What it covers |
| --- | --- |
| **Observed in the Android client** | A clean client loaded a restored account and displayed its heroes and equipment. Resource download and file checks completed. Tests also exercised hero summons, Raid and DKA combat, selected Guild War practice paths, and a battle in Old Kamazone rotation 40. |
| **Campaign** | Host checks covered 39 chapter variants and entry and return for all 412 stages. A simulated guest completed 463 campaign quests. Android observations include the Inn clear and entering and leaving a stage on a completed Normal World 22 save. A full fresh Android playthrough remains unverified. |
| **Standalone stories** | Signed backend checks covered all 95 stages across Side Stories, Bridge Story, Short Stories, Memorials and Side Story challenges. The Android episode menus and playthroughs still need verification. [Standalone story setup](docs/reference-data.md#standalone-stories) |
| **Backend and save tools** | Supported operations include hero and equipment progression, free merch upgrades using mixed materials, presets, eligible hero costumes and weapon skins, and free equipment inventory expansion through the installed catalog’s steps. [Merch forge rules](docs/reference-data.md#free-merch-enhancement) |
| **Practice and online services** | Raid, DKA, Guild War and Solo Expedition practice grant no battle rewards. Orbital Lift defeat and return were observed on Android. Its optional victory path saves progress without rewards and has host coverage. Some social and event screens show empty local data. Real multiplayer, purchases and official competitive settlement remain outside the local server. |
=======
| Component | State |
|---|---|
| TLS handshake, framing, checksum, LZ4, Ping/Pong | Implemented; protocol regression fixtures included |
| Platform configuration and local guest credentials | Implemented for one local guest |
| New account, prologue name/avatar/weapon selection | Persistent in SQLite; repeated completion is idempotent |
| Lobby, collection, inbox and catalog reads | Initial empty responses; no social or purchase functionality |
| World map and stage entry | Catalog prerequisites, one-time stamina and free reentry; prepared catalog covers Inn, the first passage, the second main phase and one discovered side stage |
| Daily attendance | Fresh accounts: catalog asset rewards; imported accounts: explicit no-reward mock, once per UTC day |
| Resource delivery | Read-only manifest allowlist; ETags, HEAD and single byte ranges |
| Quest registration | Known chapter quests can be registered in Inn with an external catalog; early main-quest checkpoints persist; other progression pending |
| Side-stage map discovery | Verified map targets persist as discovered; configured entry can require finding the map; side-stage gameplay remains pending |
| First-phase collectibles | Purple coins, star pieces, three named items and glove-chest receipts persist without duplicate grants; mixed currency batches are atomic |
| Monster reports | Inn handles plus external stage catalogs; atomic rewards once per stage/handle, provisional local rates, no battle validation |
| Inn clear exit and first grade reward | Persistent completion, 50 free gems once, completion tutorial acknowledgment |
| Configured later clear exits | External exit/encounter prerequisites, saved completion and earned openings; additional clear rewards pending |
| Local currency administration | Audited gem and season-bound Festival point grants, idempotent operation IDs and exclusive offline writes |
| Gem stamina purchases | Fresh/imported accounts: external price tiers, atomic free-gem costs and stored stamina, UTC quota and retry receipts |
| Knight leveling | External catalog supplies level targets and story caps; single/multiple-level spending and reconnect receipts; limit breaks/blessings pending |
| Imported hero leveling | Opt-in free experience for owned catalog heroes, including limit breaks, blessings and myth caps; atomic save/retry checks passed; APK retry pending |
| Mission book | Inn, knight level 2, stamina and configured hero-draw milestones; atomic batches and persistent reward receipts; other missions pending |
| Hero collection/draw challenges | Configured thresholds, next-step or all-earned-step batches, atomic asset rewards and persistent step/request receipts |
| Imported achievements | Saved official steps form a nonpaying baseline; 15 verified progress rules, 13 available groups/1,190 catalog steps, atomic new rewards and retries; APK claim pending |
| Hero collection knowledge | Fresh guests retain initial acquisition claims; imported accounts calculate all eight native hero-book objective types from saved progression, with official baselines and atomic retry receipts; imported APK verification pending |
| Ad inbox initialization | Returns saved local ad state; ad playback and reward claims remain pending |
| Summons screen entry | Optional local hero candidate catalog with matching checksums; empty fallback without external data |
| Hero wishlist | Up to five distinct catalog heroes persist without spending currency or granting inventory |
| Local hero draws | One/ten draws with configured probabilities, free gems or either controller type; new heroes, duplicate crystals, mileage and persistent retry receipts |
| Pickup-ticket exchange check | Preserves imported event-coupon counters without conversion; empty fresh guests supported; redemption/expiration pending |
| Play-menu prerequisites | Read-only cooperative placeholder with captured presets and saved rift settings; both APK reads succeeded after reconnect; mode gameplay unfinished |
| Infinite-tower entry | Returns the saved floor and formation without changing progress; APK entry observed; battles and rewards unfinished |
| Infinite-tower rankings | Empty local leaderboard list; APK query succeeded; no official rank or player entries inferred |
| Orbital phase loading trial | APK loading and defeat return observed; guarded known-floor loading preserves saved state |
| Orbital stage closing | Non-clear exits preserve all state; opt-in victories save highest floor without rewards; actual APK victory pending |
| Orbital/Raid preset selection | Orbital verified in APK; saved Raid/Conquest selection host-tested with atomic choice and retry receipts |
| Normal-party members | Ordered one-to-four owned heroes, leader changes and trailing-slot removal persist with compact responses and retry receipts; equipment and mode presets retained; APK save check pending |
| Dungeon Kingdom Arena practice | Three rotations and days 1–7 selectable by command; entry/start/end and saved arena teams host-tested; no rewards or saved scores; APK combat pending |
| Guild meteor entry | Fresh local meteor menu loads in the APK; native empty progress lists/maps, automatic season selection and no rewards; excavation actions pending |
| Guild War season trial | Reversible phase/round/castle commands; cooperative and marked-target siege/selected-castle defense entry/result/return verified; unmarked-castle attack and selected-castle defense Prep Round practice work in APK; empty rankings/exchange; no saved battle progression or rewards |
| Orbital preset editing | Existing team save verified in APK; captured seeds, heroes and inventory retained |
| Raid/Conquest preset saving | Existing Raid saves verified from the Android client. Local tests cover new slots, Apply and retries. |
| Orbital preset deletion | APK deletion verified; other teams and owned inventory retained |
| Own profile card | Card request completed; empty friend prerequisite added; uncaptured decorations/social fields empty; APK rendering pending |
| Friend menu reads | Empty friend/recommendation views; saved social settings, counts and gifts retained; social writes unavailable |
| Orbital preset creation/application | Two APK creations persisted; current state matches save/delete history and selections |
| Preset response performance | Compact selection resources avoid resending heroes/inventory; cloned-account responses shrink by 97–99.9%; APK latency check pending |
| Village resource collection | APK gold collection verified; full soul points retained; saved clocks and retry receipts |
| Guardian base-camp debug collection | Opt-in fixed mastery-point reward; four APK collections credited the requested 100 million each |
| Princess gift | No-reward mock; one APK acknowledgment saved its timer/revision with other village fields preserved |
| Regenerating village obstacle | Explicit no-reward/no-payment mock restarts the configured machine's regeneration; APK retry pending |
| Free equipment enhancement | Opt-in experience from owned hammers; three APK upgrades saved with all hammer stacks retained; validated engraving bonus supported |
| Source-preserving jewel decomposition | Catalog powder rewards for all 20 prepared jewel grades, with owned stacks retained and atomic retry receipts; APK result/retention check pending |
| Guaranteed free jewel upgrades | Owned loose or relic-socket jewels advance one catalog grade with guaranteed success, retained gold/powder and atomic retry receipts; APK result check pending |
| Free equipment limit breaks | Two APK operations reached 5 breaks with gold, hammers, experience and other profile fields retained |
| Free equipment option values | Seven APK rolls and one accepted proposal saved with resources retained; existing identities/locks preserved |
| Free first equipment engraving | One APK engraving saved; gold, hammers, experience and limit breaks retained; matching public attribute tier |
| Free equipment option locks | Three APK locks saved with selected values retained through later rolls and resources intact |
| Free relic option changes | Two APK rolls/discards observed with material inventory retained; acceptance tested in memory; public slot pools |
| Guardian mastery skill upgrades | Catalog-backed spending and class limits; 34 APK upgrades matched saved skills and costs |
| Guardian mastery reset | Refund, configured free-gem payment and cooldown saved atomically; one APK reset verified |
| Natural stamina recharge | APK recharge verified against saved ticks and adjusted cap; reserve/gems intact |
| Tutorial acknowledgments | Built-in help plus optional known-ID catalog; other UI markers require Inn cleared; no gameplay actions or rewards |
| Guardian Pass | Entry returns saved state; season 58's free level-1 reward grants 30 reserve stamina once; other progression and claims pending |
| Festival Pass | Initial free points, local shop availability and configured asset/stackable/individual item redemptions; sticker packs and other progression pending |
| Temporal-event entry | Reads preserved `UserEvent` without season initialization or rewards; 14 catalog families reviewed; APK entry and individual event actions pending |
| Guild menu | Saved own membership in a named local placeholder; inactive notices, empty no-reward attendance mock, no-op raid preparation and opt-in local season selection; raid combat and peer roster pending |
| Later phase gameplay and remaining rewards | Unfinished; entry support alone does not implement a phase's interactions or clear rules |
| Multiplayer, guild systems and purchases | Not implemented |
>>>>>>> Stashed changes

For repeatable campaign testing, `campaign preview` shows the changes in memory and `campaign complete` backs up and prepares a local test save. Use a separate empty state directory for a fresh guest. [Campaign coverage and commands](docs/reference-data.md#main-story-and-completed-campaign-testing) · [Clean-client observations](docs/official-save-experiment.md#restore-an-existing-local-account-into-a-clean-client) · [Verification log](docs/status.md)

## Further reading

- **Playing and administration** — [Dashboard guide](docs/dashboard.md), [server options](docs/setup.md), [reference data and game mechanics](docs/reference-data.md), [local administration](docs/administration.md).
- **Optional experiments** — [Andras Myth trial](docs/reference-data.md#experimental-andras-myth-view), [Classic Co-op Defense](docs/reference-data.md#classic-co-op-defense-trial), [Head Hunter](docs/head-hunter.md), [fixed-stat test items](docs/test-items.md).
- **Development** — [Source-only demo](docs/setup.md#run-the-synthetic-demo), [architecture](docs/architecture.md), [protocol](docs/protocol.md), [test groups](tests/README.md), [development checks](docs/development.md) and [CI](https://github.com/yagoaresarmesto/guardian-tales-local-server/actions/workflows/ci.yml).

## License

The project’s original code and documentation use the Apache 2.0 license. Guardian Tales and its assets belong to their respective rights holders. This is an independent project. [License](LICENSE) · [Notice](NOTICE) · [Game content notice](docs/content-notice.md)
