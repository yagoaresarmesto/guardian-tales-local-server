# Arena bot practice

The local server can offer a scoreless Arena match against one of ten three-hero teams in the installed game data. Each opponent uses its original heroes, equipment and levels. The game has its own bot controller and can adjust bot levels during combat. Your team comes from your selected Arena preset.

## Enable and play

Run this once in PowerShell from the project directory, with the backend using the same reference directory.

```powershell
New-Item -ItemType File -Force -Path .\local\client-data\reference\arena_bot_practice.enabled
```

Restart the game backend once after installing the code, then fully reopen Guardian Tales. Open **Book of Contents → PvP → Arena** with a three-hero Arena preset selected. Press the matchmaking button during a Europe Arena session. In this local build those sessions run **12:00–13:59:59 UTC** and **19:00–20:59:59 UTC**, equivalent to 13:00–14:59:59 and 20:00–21:59:59 in Paris in winter.

The practice lobby uses the open season 360 and map 303020007. The outer PvP card can still display the current calendar week's label. Each new match advances to the next stock bot team. A rematch cycles back to the first team after all ten. Results are unranked and give zero items and trophies. The local practice ticket display starts full.

To switch off bot practice, remove its marker, then reopen the game.

```powershell
Remove-Item -LiteralPath .\local\client-data\reference\arena_bot_practice.enabled
```

## Server calls

| Call | Practice behavior |
| --- | --- |
| `/arena/enter` | Returns the practice season, ticket and your selected party. Supports the client’s full and partial fetch requests. |
| `/arena/get-my-ranking` | Returns a null personal ranking. |
| `/arena/get-rankings` | Returns an empty practice leaderboard. |
| `/arena/get-battle-infos` | Returns an empty Pick Rate statistics list for the client’s tier and season filters. |
| `/arena/request-matching` | Issues a local match ID followed by a `/push/coop` packet for the player and bot. A retry of an outstanding offer keeps the same ID and teams. |
| `/arena/cancel-matching` | Cancels an outstanding offer. A delayed duplicate request cannot revive it. |
| `/arena/start-stage` | Starts a match using its issued ID. |
| `/arena/end-stage` | Accepts a consistent result and damage report. The response includes zero regular trophies, zero streak bonus and an empty reward list. |

Android 3.57.0's matchmaking callback 65778 initializes the Co-op client. Push handler 68632 installs the match, and handler 134505 launches the stage. Method 77708 branches around the separate multiplayer connection when the match has `IsBotMatch` set. Methods 36302–36305 handle game entry, loot boxes and battle phases locally. Method 33696 selects the AI controller for the opposing characters. The final result still travels over the local game connection.

Signed server tests cover the eight calls and duplicate, expired and cancelled matches. On a copied imported save, all ten stock teams completed the server start/result flow and the saved profile stayed identical. Rendering, bot behavior during a real fight and returning to the lobby still need an in-game check.

