# Daily missions and Myth Compass

Open Missions in the game to collect daily rewards. Daily objectives reset at
00:00 UTC on the local server. The published milestones award 40 gems at 500
points and 80 gems at 1,000 points. Each claim pays the next earned milestone.
The installed Global calendar determines when extra event items apply.
Pasture missions use the same daily claim request and give their listed
materials.

The server counts new Rift and Awakening Dungeon clears, stamina expenditure,
Heavenhold harvests, successful Tetis floors and sweeps, and eligible pasture
actions. Signing in counts once per day. Guild attendance counts when the guild
check-in records the attendance event. Imported daily counters and claimed
milestones remain valid for their saved day. Activities requiring an external
service, including PvP matchmaking and advertisements, need an existing earned
counter to collect their rewards offline.

Myth Compass has 24 objectives across four steps in Android 3.57.0. Open the
Compass in the game, claim each completed objective, then claim the step reward
to advance. The server checks stage clears, the target hero's level, evolution,
limit breaks and opened awakening nodes, plus recorded dungeon clears and
equipment evolutions. The fourth step's advanced Awakening Dungeon objective
requires level 110 or higher. A successful clear or sweep at that level counts.
An account that already owns the target hero in an evolved form keeps that copy.

Packet tests cover daily rollover, imported milestone values, duplicate
requests, incomplete batches and Compass advancement. All four steps and their
published rewards were also exercised using an in-memory copy of an eligible
account and the installed Global tables. The in-game reward screens still need
interactive verification.
