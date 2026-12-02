# Co-op Expedition private rooms

Open **Co-op Expedition**, choose an unlocked stage, select a hero and equipment from a saved Dealer, Tanker or Healer preset, then create a **private** room. Your selected hero occupies the first of four slots. You can change the role and preset in the lobby. Ready updates your status. Back leaves the room.

Normal stages are selected on the map. In a challenge room, the host can use the stage picker to select another eligible challenge. Hard stages check the chapter's Normal clears and narratives. Super Hard stages check its Hard clears. The local server also checks the stage's story quest, Guardian Level and open status against the installed definitions and your save.

This implements the one-player lobby for the current Co-op Expedition. Shared matchmaking, inviting another player and launching a Co-op Expedition battle require a separate gameplay service. Ready alone does not start a fight or consume an entry. Classic Co-op solo practice is a separate mode.

## What the server sends

| Action | Request | What the client receives |
| --- | --- | --- |
| Create private room | `/coop-expedition/create` | An acknowledgment, a `/push/cooproom` with the roster, then `/push/matching/create` to open the lobby |
| Look up your private room | `/coop-expedition/get-stage-id-by-room-id` | The stage assigned to the room code |
| Rejoin your private room | `/coop-expedition/join` | An acknowledgment, the updated roster, then `/push/matching/join` |
| Change role or preset | `/coop-expedition/select-character` | An acknowledgment and the updated roster, including the selected hero's equipment |
| Change challenge stage | `/coop-expedition/select-stage` | An acknowledgment and the updated room with readiness cleared |
| Set or clear Ready | `/coop-expedition/set-ready` | An acknowledgment and the updated ready flag |
| Leave | `/coop-expedition/leave` | An acknowledgment that lets the host return to the map |

The server stores the room and request receipts in the local database. The same saved account can rejoin an open room with its six-character code after reconnecting. Replaying a request for a closed room leaves any newer room intact.
