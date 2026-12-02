# Temporal events and offline integration

The local server handles live-event entry, the three Roadmap reward actions and
special-calendar attendance. Start an eligible new local guest, complete the
prologue, then open the lobby to use the current new-player attendance calendar.
Existing imported accounts use the event records preserved in their save.

## Entry contract and saved state

Matching Android 3.57.0 native `ApiConnection.SendEnterLiveEvent` sends a packet
with no body. The handler accepts that transport form, JSON null or an empty
object. Scene loaders await the request and then read global `UserEvent`, whose
native apply method consumes 13 event dictionaries and nullable `ReturnEvent`.
The handler checks the saved owner, revision and dictionary record identities,
retains additional fields, and leaves absent collections absent. It uses the
ordinary authenticated account dispatch for fresh and imported accounts. Account
fetch and event entry also enroll a new local guest in the stock Global
new-player attendance calendar when the guest is within its signup period.
Opening the screen never claims a reward.

The private test account has one Roadmap record and one Bingo record; its other
event dictionaries are empty and `ReturnEvent` is null. The saved Roadmap record
matches public event ID 33. No private account payload or player identifier is
included in the source tree.

Eight entry regressions cover fresh/imported state, the native no-body
packet, all dictionary families, retained metadata, repeated reads, reconnect,
authentication, malformed input/state and the boundary with unsupported claims.
A real-account check used a read-only, query-only SQLite connection and sent the
entry packet through the session and wire codec twice. Both responses matched
the saved resource exactly; the source profile was unchanged with zero writes.
Three further packet regressions cover Roadmap and attendance claims, reward
cutoffs, rollback and retries. In a separate stock-table check, a fresh guest
collected all 28 rewards on successive simulated dates. An in-memory copy of the
imported save redeemed an accessible Roadmap node during its reward window.
A separate full-path test redeemed all 138 nodes and exchanged 60 leftover
points for 1,200 gold, leaving the other seven points. APK reward screens have
not been tested.

## Families present in the matching content snapshot

Inspection of the matching external static tables found **14 families and 397
base definition rows**. Counts describe the unsuffixed base collections, not a
list of currently active or independently playable events. Historical rows,
regional overrides, eligibility and missing account progress must be considered
before selecting a season. The content itself remains external.

| Family | Source table / collection | Base rows | Main additional work |
|---|---|---:|---|
| Point/story live events | `s3liveevents.LiveEvents` | 38 | Individual/all point milestones and event-cash shops on saved records. Earning and battle support are separate |
| Roadmap reward paths | `s3roadmapevents.RoadmapEvents` | 34 | Single, multi-node and remaining-point claims implemented. Uses points already earned on the saved path |
| Bingo | `s3bingoevents.BingoEvents` | 23 | Board state, ordinary/fixed draws, coins, round transitions and rewards |
| Giant gachapon | `s3gachaevents.GiantGachaMachineEvents` | 18 | Weighted machine draws, empty-capsule earnings and limited-stock shop purchases on saved events |
| Marble/dice boards | `s3marbleevents.MarbleEvents` | 19 | Ordinary/fixed rolls, building levels, lap and monopoly rewards on saved boards |
| Roulette | `turntable.TurntableEvents` | 2 | Single or multiple spins, published prize odds and saved local paid-gem spending |
| Event attendance | `liveevent.AttendanceEvents` | 227 | New guest enrollment and per-day claims implemented. All 28 rewards in calendar 231 verified on the host |
| Returning players | `s3returnevents.ReturnEvents` | 22 | Eligible sign-in, seven attendance rewards, earned missions and the return-point shop |
| Quiz | `quizevents.QuizEvents` | 5 | Board setup, answers, progress and claims |
| Hero growth | `s3herogrowthevent.Seasons` | 3 | Objective evaluation, clear/claim state and rewards |
| Slime juice shop | `s3slimejuiceevents.SlimeJuiceEvents` | 2 | Run results, upgrades, coin/social claims and persistence |
| Summon festival | `s3summonfestivalevents.SummonFestivalEvents` | 2 | Summon counters and milestone claims |
| Visitor | `visitorevents.VisitorEvents` | 1 | Gift eligibility, saved state and delivery |
| Web / Yutnori | `webevents.WebEvents` | 1 | Web component, local backend integration and point/cash claims |

The web definition has type `Yutnori` and a configured external event URL. Its
presence in static data does not preserve that website. Fully offline play would
require compatible web assets and services, or a local replacement. Native entry
support alone cannot establish that this event works.

The snapshot also contains boost, short-story and collaboration definitions,
plus separate single-raid and unexplored-expedition seasons. These use other
rules or stage systems and are not additional implementations of this entry API.
Guardian, Festival and World Pass catalogs likewise have separate routes/state.
Existing limited [pass support](../README.md#current-scope) remains separate from
the temporal-event work.

Single Raid has separate handlers for practice and seasonal three-step challenges.
During an active season players can save trials, field up to three distinct teams,
set a personal record and claim the season's score rewards. The installed Global
calendar's final scoring window closed on August 18, 2026. The mode guide covers
season dates, practice availability and local scoring. [Boss Rush](single-raid.md)

## Calendar and account eligibility

Global dates come from the matching `seasondate.EventPeriod` table. The client
uses the separate `RewardUntil` date for Roadmap claims. On December 1, 2026
at 12:00 UTC the private imported account had no eligible outstanding live-event
request among the 30 previously missing APIs.

| Family | What must exist for its buttons to work | Global state on December 1 at 12:00 UTC |
|---|---|---|
| Roadmap | Saved event, an open reward window, a connected path and sufficient points. Exchange becomes available after completing the path | Roadmap 33 stopped earning November 24 at 04:59:59 UTC. Its claim window closed December 1 at 04:59:59 UTC |
| Bingo | Saved board, active event or claim grace, draw coins and round state | Bingo 23 closed November 10. Its reward grace closed November 17 at 04:59:59 UTC |
| Attendance | A saved calendar or a genuinely new local guest within the signup window. One sequential reward per UTC day | New-player calendar 231 runs November 10 through February 2, 2027 at 04:59:59 UTC. It offers 28 rewards during the first 30 account days |
| Returning players | A return record, quest 27 and an absence of at least 56 days. Attendance, missions and the point shop use their own three APIs | Calendar 22 is open. The imported account has no return record |
| Point/story and hero growth | Event record, points or completed objectives and a matching reward tier | Both families closed |
| Giant gachapon, roulette, marble | Active machine or board and its draw currency. Marble lap/monopoly claims also need matching board progress | All closed |
| Quiz and slime juice | Enrolled board or shop, available run or question, earned reward/upgrade currency | Both closed |
| Web/Yutnori | Active event, web session and its point/cash balance. The external web app is absent from the source snapshot | Closed |

Attendance claims do not use the installation date of an imported save for
signup eligibility. For Roadmap, a multi-select claim validates the entire path
and its point cost before delivering the rewards. The remaining-point exchange
uses the stock ratio of 200 gold per 10 points. Retries reuse their original
reward result, including random draws. Earning new Roadmap points from ordinary
stage activity is a separate integration.

### Ordinary live-event points and exchange shops

These are the point tracks attached to story and chapter releases. The server
can claim the next earned tier or all earned tiers. Claiming preserves the
player's cumulative points. The shipped event rewards can include equipment,
materials, cosmetics or an event-exclusive hero. If the account already owns
the hero, it keeps its existing character and receives the other tier items.

The exchange shop spends the event's saved cash. It enforces lifetime stock,
daily stock with its reset time, and each offer's event-only flag. Permanent
offers can remain available during that event's reward grace period.
Story stages, rift access, earning from missions and historical selection
are separate from these three reward APIs.

Host tests used existing account data cloned to memory and temporary event
progress. They redeemed 780 milestone tiers and all 56 offers across the
13 dated Global events with matching point definitions, including the three
stock event-exclusive heroes on test rosters where those heroes were absent.
Signed packet regressions cover cumulative points, spending, daily rollover,
grace periods, stock limits and retries. The last matching claim period ended
on March 24, 2026. The imported save has no ordinary live-event record.

### Lucky Roulette

The Dead Cells and Clevatess wheels contain twelve distinct prizes each. The
first spin is free, spins 2–5 cost 300 saved paid gems each, and spins 6–12
cost 600 each. All twelve cost 5,400 in total. The client can request several
spins together. Prices advance once per prize and the host returns the winning
IDs in draw order. English help entry 19312 specifies that ordinary prizes
share the probability of removed prizes in proportion to their original odds.
The two costumes retain their published percentages until only costumes
remain, at which point they share the remaining probability by their weights.
[Dead Cells event notice](https://www.guardiantales.com/news/4708?lang=en) and
[Clevatess event notice](https://www.guardiantales.com/news/4753).

Both wheels delivered all twelve prizes on temporary boards backed by an
in-memory copy of the imported account. The test confirmed the paid balance,
free-gem balance and repeat receipts. Separate signed regressions cover
an unaffordable spin, the wallpaper item, the sticker-pack update and the end
of a completed wheel. These are host tests. The last Global wheel ended
on March 17, 2026 and the imported account has no saved wheel.

### Giant Capsule Machine

Each of the three machines has its own prize pool and weights. Roll once or
ten times with saved voucher coins. Each roll grants its prize and one empty
capsule. The prize shop spends empty capsules and tracks the purchase limit
of each offer. The Legend exclusive weapon box delivers the grade shown by
the box, including when that grade is an evolution of a summonable weapon.

Signed packet tests cover machine choice, coin and capsule balances, sold-out
offers and delayed retries. An in-memory clone used temporary events to test
all three machines and all 185 shop offers across the eleven editions with
Global date windows longer than one day. The last claim grace period ended
on November 3, 2026. The imported save has no machine event. Earning voucher
coins from event missions and APK verification are outstanding.

### Marble dice and rewards

During a Marble event or its claim grace period, a saved board can roll once
or five times for 500 points per die. Each roll moves 1–6 spaces around the
24-space board, upgrades the building landed on (up to level 5), and awards an
item from the event's weighted table. The inn at space zero advances by laps.
Reaching the event's last reward lap unlocks fixed dice for 600 points and
monopoly prizes for fully upgraded building groups. Players can claim the next
earned lap or all earned laps. The server persists movement, cost and rewards
together so a retried request restores its original draw result.

The native buttons, scripts and stock tables establish the costs, movement,
reward pools and gates. The local dice use uniform faces and the inn phase on
landing to select each roll's reward. The original server's face generator and
the phase it used on a roll crossing an inn upgrade are unavailable. A signed
packet fixture exercised all five actions. An in-memory clone of the imported
account with temporary boards tested seasons 5 and 26, including all 14 and 20
lap rewards respectively, all nine monopoly groups and retries. The live save
has no Marble board, and the final Global claim period ended October 20, 2026.
These checks did not exercise the APK. Earning Marble points and historical
event selection remain separate work.

### Returning-player rewards

The local server supports `/return-event/claim-day-rewards`,
`/return-event/claim-mission` and `/return-event/claim-point-rewards`. The client
uses the saved return record at login. A locally created guest who has cleared
quest 27 can also enroll on sign-in after at least 56 days away while season 22
accepts new participants. An imported account needs its preserved return record.

The stock event offers seven sequential daily attendance rewards, 37 mission
tiers and 12 point-shop offers. Attendance and mission redemption run for 14
days from the player's recorded return. The shop stays open for 16 further
days. Earlier editions also use the recorded absence to expand the stock of
specified offers. All purchases check the season, point balance and remaining
stock before granting items.

The host reconciles spent stamina, evolution Rift and Garage clears, successful
Tetis clears/sweeps, summon counters and saved equipment-enhancement counts.
Imported mission counters and previously claimed tiers are preserved. The free
equipment enhancement and Colosseum practice paths do not award rated mission
progress. Co-op Expedition clear objectives require an earned completion
counter. Saved eligible counters from those modes can still be redeemed.

Temporary account checks exercised the normal sign-in and reward packets,
day rollover, receipt retries, group milestone payouts and insufficient points
or stock. A separate stock-catalog test redeemed all seven days, all 37
already-earned mission tiers and one of every shop offer. These returning-player
changes have not been verified through an eligible APK session.

## Practical integration stages

1. **Preserved menus.** Check the native reward screens for the implemented
   actions and preserve account state across reconnects.
2. **Roadmap and Bingo earning.** Both have saved records in the test account.
   The Bingo board accepts a single draw, five distinct random draws, a fixed
   number, and a paid skip during its event and reward period. Coins, per-cell
   rewards, completed lines and new boards persist together. Each full board
   advances the round and the final board's reward table repeats. A skip
   forfeits unopened squares and unfinished lines. Event point earning from
   gameplay is a separate step.
3. **Points, attendance and milestones.** Connect only verified activity counters
   to event conditions. Reward claims need explicit asset/item mappings and
   atomic progress plus durable receipts so retries cannot pay twice. A no-reward
   mock can be a separate explicit policy when requested.
4. **Minigames.** Roulette and Slime Juice use their preserved catalogs, state
   and reward calendars. Speed Quiz still needs its own board and answer state.
5. **Web and combat content.** Preserve or replace the web component separately;
   story/rift/combat events also depend on the unfinished stage engine.

A historical-event selector, similar to the existing Raid/Dungeon Kingdom Arena
commands, is feasible but **not implemented by this change**. It should select a
known family/season, override only that season's calendar, and compose with the
existing Raid and arena overrides. It also needs explicit initialization and
per-season progress storage, validated eligible records and assets, and a policy
for keeping imported progress when switching. Moving the global server clock
would affect unrelated daily timers and is unsuitable for this selector. As with
the existing static-calendar selectors, client-cached tables require a full game
restart after changing the selected event.

Offline reward claims can ultimately deliver compatible local rewards without
contacting the official service. Purchases, social verification and unfinished
combat do not become implemented by enabling a season. Keep menu, host-rule and
actual APK results separate when extending this guide.

## Giant Capsule Machine and Summon Festival

The Giant Capsule Machine uses saved voucher coins and the installed edition's
draw weights. A draw produces one empty capsule for each roll. The shop spends
those capsules against the edition's recorded prices and per-offer limits.
Replay tests covered all 11 preserved editions with a Global event period.
The last claim period ended November 3, 2026.

Summon Festival progress counts eligible completed Selectable Hero and Equipment
draws during the preserved calendar. The Global edition used milestones at
10, 20, 40, 60, 90, and 120 summons. A claim settles every newly reached
milestone together and retries preserve the result without awarding it again.
Regular draws leave the counter alone. The Global event ended April 14, 2026.

## Slime Juice

The client sends each game's revenue and newly served customers at the end of
the run. The server checks its grade's per-run limit and customer pool before
recording both. Upgrades require the catalog's revenue and follower thresholds.
Coin and follower claims pay every newly earned step. Games and upgrades close
when the event ends. Earned rewards can still be claimed during the reward week.

Both preserved Global editions reached grade five and claimed all 21 coin
milestones and seven follower milestones in simulations using a copy of the
import. The latest Global reward window ended July 14, 2026. [Published event rules](https://guardiantales.com/news/4732?lang=en)

## Seasonal Achievements and the Co-op Expedition pass

The preserved Global calendar lists four Season Achievement events and one
World Achievement event. The last event ended on December 10, 2024 at 05:00
UTC. The world screen checks the event period before opening Rankings.
`/achievement/enter` returns the saved last-check time, personal season,
mission, points and trophy data, and the guild member record when it contains
Achievement progress. `/achievement/get-rankings` returns an empty standings
map because account snapshots contain no standings by turn. These reads
preserve the recorded points and claim flags.

Personal mission claims use the saved group counters and the original mission
windows. Claims advance season points once per mission, and point redemption
pays each newly reached tier through the requested point cutoff. The five
trophies open after their respective missions are claimed. Tests on temporary
records verified personal rewards across all five Global seasons and every
trophy prerequisite. The imported profile had no historical mission counters.
World Achievement missions also add earned points to the local guild. The
offline guild contains the signed-in member, so its score uses that member's
contribution for the matching season. Guild tiers keep a separate claim
counter. Tests on temporary records covered every preserved guild tier, including
the ten 300-gem tiers in World Achievement. [Official event rules](https://guardiantales.com/news/4582)

The Co-op Expedition pass has five API wrappers for individual or bulk reward
claims, individual or bulk mission claims, and skipping a pass level. The
inspected build has no direct native callers, pass resource on the local
account, or pass reward/mission schedule attached to the current Global Co-op
Expedition season. The data retains constants for pass experience, skip cost,
purchase timing and an older banner. A Guardian Pass weekly objective for
clearing Co-op Expedition belongs to the Guardian Pass. Ordinary Co-op
Expedition entry does not depend on these five pass requests in the native build.
