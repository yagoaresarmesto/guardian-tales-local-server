# Original Heavenhold buildings and portals

The pre–World 19 lobby uses `UserHeavenHold.DeployData`. The modern city uses a different board. The original board contains 72 physical slots, including 30 initial assignments in the installed `heavenholdpreset2` table. The highest slot ID is 140. Building costs, times, group limits and plot prerequisites come from `heavenholddeploydata` and `heavenholdspot`.

| Request | Effect |
| --- | --- |
| `/heavenhold/upgrade-building` | Starts a new build on an eligible plot, or upgrades an existing building by one level. A new build uses the selected level-zero specification. An upgrade charges the current building’s listed Soul Points and Star Pieces. A timed job occupies one builder. |
| `/heavenhold/upgrade-cancel` | Releases the worker and restores the previous building or the slot’s original plot. The spent resources stay spent, as described by the client’s cancellation dialog. |
| `/heavenhold/upgrade-complete` | Finishes the job at its recorded deadline. Early completion uses the client’s gem price and the server’s remaining time. An obsolete deadline cannot complete a newer job. |
| `/heavenhold/swap-building` | Moves a facility or landmark between compatible unlocked locations. Moving to an empty plot restores the original terrain and inn requirement of the vacated slot. |
| `/heavenhold/remove` | Demolishes an eligible building or pays the obstacle’s listed cost and grants its reward. The original obstacle or building plot then becomes empty. The inn and park are protected. |
| `/heavenhold/unlock-portal` | Opens the Training Room after quest 38 or the Guardian Base Camp after quest 48. Opening the camp starts its production clock. |
| `/heavenhold/upgrade-portal` | Changes the opened Base Camp to its upgraded form after Guardian Level 300 and preserves its production clock. |

## Reward and verification details

The Sealed Goddess costs 1,000,000 SP. The installed hero catalog awards Plitvice to a new owner or converts an owned Unique hero into 50 Hero Crystals. Original equipment and quest items use the existing inventory grant code. Recurring rocks, trees and bushes refer to candidate groups 8–12. For local play, each candidate is rolled independently against its catalog probability. Historical server random rolls and the original equipment-box distribution were unavailable. [Official unlock requirements](https://gdtsglobal.zendesk.com/hc/en-us/articles/54689657878809-Content-Unlock-Requirements) · [Official duplicate-hero resource guide](https://gdtsglobal.zendesk.com/hc/en-us/articles/54689675146137-Resources-and-Where-to-Find-Them)

Client evidence includes `NetworkProcessor.UpgradeBuilding` (54534), `RemoveObjectProcess.MoveNext` (54615), `UpgradeCompleteProcess.MoveNext` (54639), `InteractableBuilding.get_CanUpgrade` (55322), `get_IsDestroyable` (55329), and `IsMoveToTargetBuilding` (55331). Both the original and the modern instant-completion dialogs call `LobbyBuildingUpgradeCostCalculator.CalculateGemCost` (60972). `SendUpgradePortal` (65376) sends just `BuildingId`.

The signed tests cover build and worker limits, elapsed and early completion, stale deadlines, reconnect retries, cancellation, placement and demolition, obstacle rewards, and quest/level gates. A read-only backup of the imported campaign save was staged before World 19 in memory and exercised all seven requests, including both portals, the vending machine, canned soup and the sealed goddess. The original client screen still needs a pre–World 19 gameplay check.

## Little Princess gifts

The original lobby calls `/heavenhold/recv-gift` without arguments when its gift icon is tapped. `HeavenholdPrincess.RefreshPresent` uses `UserHeavenHold.PresentAvailable` to compare the saved gift deadline with server time. Its success callback reads `AddedItems` for the reward notice. The server persists one reward, the new deadline, and the request receipt together. A repeated claim, including one after reconnecting, pays once.

The installed `heavenholddata.Constants` selects gift group 9999 at a 360-minute interval. Its seven entries in `lobbyvillage.Candidate` are one weighted draw.

| Gift | Chance |
| --- | ---: |
| 1,000 gold | 20% |
| 1,500 gold | 15% |
| 2,000 gold | 5% |
| 1 Star Piece | 10% |
| 10 free gems | 25% |
| 20 free gems | 20% |
| 30 free gems | 5% |

Two signed regression tests cover the date boundary, early claims, retry after reconnect, malformed timestamps, and modern-board exclusion. A due gift on a copy of the imported save awarded a Star Piece with a six-hour cooldown.

