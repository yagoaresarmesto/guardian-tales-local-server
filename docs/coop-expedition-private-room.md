# Co-op Expedition private rooms

Open **Co-op Expedition**, choose an unlocked stage, select a hero and equipment from a saved Dealer, Tanker or Healer preset, then create a **private** room. Your selected hero occupies the first of four slots. You can change the role and preset in the lobby. Ready updates your status. Back leaves the room.

Normal stages are selected on the map. In a challenge room, the host can use the stage picker to select another eligible challenge. Hard stages check the chapter's Normal clears and narratives. Super Hard stages check its Hard clears. The local server also checks the stage's story quest, Guardian Level and open status against the installed definitions and your save.

By default the host's Ready button updates the lobby. The offline backend also offers an experimental solo battle using the current Co-op Expedition stage and preset.

## Try a solo practice battle

1. In PowerShell, from the project directory, enable the trial for the reference directory used by your backend.

   ```powershell
   New-Item -ItemType File -Force -Path .\local\client-data\reference\coop_expedition_solo_practice.enabled
   ```

2. Open Co-op Expedition, choose an unlocked stage and create a private room. Pick a role and preset, then press the host's **Start** button. It submits Ready for the host. The server reads the trial setting on this request.
3. After the results, **Retry** returns you to the private lobby with the same room code, stage and preset. Press **Start** again to get a new match ID. You can also leave and create a fresh room. Practice records its result without charging an entry, distributing items or unlocking stages.

To turn the trial off, remove the marker file. The signed practice packets have been tested against a copy of the imported save. Launch, combat and return through the actual game UI still need confirmation. Classic Co-op Fire Defense uses a separate stage, results panel and API.

## What the server sends

| Action | Request | What the client receives |
| --- | --- | --- |
| Create private room | `/coop-expedition/create` | An acknowledgment, a `/push/cooproom` with the roster, then `/push/matching/create` to open the lobby |
| Look up your private room | `/coop-expedition/get-stage-id-by-room-id` | The stage assigned to the room code |
| Rejoin your private room | `/coop-expedition/join` | An acknowledgment, the updated roster, then `/push/matching/join` |
| Browse public rooms | `/coop-expedition/get-room-list` | An empty list because the local server only creates private rooms |
| Chat or use an emoji in the private room | `/coop-expedition/chat` and `/coop-expedition/animate` | A local push for the signed-in host, with duplicates suppressed. The server stores only a request hash for chat. |
| Change role or preset | `/coop-expedition/select-character` | An acknowledgment and the updated roster, including the selected hero's equipment |
| Change challenge stage | `/coop-expedition/select-stage` | An acknowledgment and the updated room with readiness cleared |
| Set or clear Ready | `/coop-expedition/set-ready` | An acknowledgment and the updated ready flag |
| Launch solo practice | `/push/coop` after the host's Ready request | A match ID, selected stage, host, four slots with one player and no observers. An explicit native test room can also request this trial. |
| Start solo practice | `/coop-expedition/start-stage` | An acknowledgment for the match issued to this player and this room revision |
| End solo practice | `/coop-expedition/end-stage` | An acknowledgment with `RewardState` and `AddedCoopPoint` both zero and an empty `AddedItems` |
| Retry a finished private practice battle | `/coop-expedition/rechallenge` | The roster with readiness cleared, followed by `/push/matching/join` to return to the private lobby |
| Leave | `/coop-expedition/leave` | An acknowledgment that lets the host return to the map |

The server stores the room and request receipts in the local database. The same saved account can rejoin an open room with its six-character code after reconnecting. Replaying a request for a closed room leaves any newer room intact.

## Battle and bonus-chest prerequisites

The client's `CoopStage.BeforeLoadRoutine` counts occupied match slots and observers. A count of one takes the local branch straight to `CoopSystem.StartStage`. Current Expedition Escape, Defense and Boss stages all have solo phase handling. A live group instead connects to a separate KCP playroom and sends `/playroom/hello`, `/playroom/check-in`, `/playroom/game-entered` and `/playroom/ready-to-start`. That multiplayer service is outside the trial.

The stage sends its issued `coopId` when it starts. At the end it sends that ID, the outcome, elapsed milliseconds and `coopExpeditionResult` with the slot scores, ranks, MVP and skill counters. The practice server accepts a consistent retry and closes the run. A changed roster invalidates an unstarted launch.

The results screen sends `/coop-expedition/open-bonus-treasure` with the finished match's `coopId` and an `openCount`. Its callback displays the server's `AddedItems`. This build lists a unit cost of 100, a purchase cap of seven and bonus items on 15 of its 40 stage reward definitions. The saved `BonusTreasureCount` tracks purchases. It contains no match ID or outstanding award. The imported save contains no recorded reward-bearing match from which to establish an entitlement. The trial therefore awards no bonus chest. Supporting normal rewards and paid chests would require a record of the eligible player's completed match, its stage and reward conditions, the period's purchase count, and a single transaction for payment, awards and retries.
