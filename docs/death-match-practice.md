# Death Match bot practice

The local server can host a six-player Free-for-All with one player and five computer-controlled opponents. It uses Death Match season 327, which selects map `330010001` in the installed 3.57 KakaoGlobal rotation.

## Play

1. From the project directory, enable the mode once in PowerShell.

   ```powershell
   New-Item -ItemType File -Force .\local\client-data\reference\deathmatch_bot_practice.enabled
   ```

2. Restart the Game backend once after installing this build. Open Guardian Tales and enter Death Match from the PvP menu. The client uses its **Free-for-All** rotation and Europe entry hours. On the local server the daily windows are 00:00–03:59, 11:00–14:59 and 18:00–21:59 UTC.
3. Use a saved **Death Match** preset with three heroes and press the regular matchmaking button. The five opponents use different three-hero squads drawn from the client's Arena bot catalog. Their levels and weapons come from those squads. The stage and combat rules come from Death Match.
4. Finish the match to see the native results. Practice consumes no tickets and awards no items, trophies or ranking. A fresh matchmaking request replaces a previous unfinished practice match.

To disable the mode, remove the marker and reopen the game.

```powershell
Remove-Item -LiteralPath .\local\client-data\reference\deathmatch_bot_practice.enabled
```

## Server calls

| Call | Local behavior |
| --- | --- |
| `/deathmatch/enter` | Returns the practice season, the selected Death Match party, and its practice ticket counter. |
| `/deathmatch/get-my-ranking`, `/deathmatch/get-rankings` | Shows an unranked player and an empty local leaderboard. |
| `/deathmatch/request-matching` | Issues a local match ID and a native `/push/coop` packet containing the six players, map, and bot mode. |
| `/deathmatch/cancel-matching` | Cancels a pending offer before stage start. |
| `/deathmatch/prepare-stage`, `/deathmatch/start-stage` | Checks the issued match and advances it from offered to prepared to started. |
| `/deathmatch/end-stage/v2` | Accepts the result and four six-player statistic arrays. An identical result can be retried after reconnecting. |

The old `/deathmatch/select-characters` wrapper has no direct caller in this build's normal lobby flow. The lobby checks the selected Death Match party preset. Friendly rooms, team selection, public matchmaking, misconduct reports and ranked rewards are outside this practice implementation.

## Verification

Signed packet tests check the installed client contract for season selection, six distinct participants, hero and equipment ownership, cancellation, stale offers, reconnecting and result retries. The flow also passed on an in-memory copy of an imported save using its existing three-hero preset and the installed map and bot data. Rendering the map, playing a complete bot battle and exiting through the Android results screen still require in-game confirmation.
