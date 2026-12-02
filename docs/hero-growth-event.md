# Hero Growth events

In the original Global event window, owning the featured hero lets the event screen record earned milestones with `/live-event/hero-growth-event/set-cleared`. The client sends the event ID and a list of mission IDs. The server checks the saved hero's level, evolution, limit breaks, blessing and awakened nodes. For weapon objectives it checks owned copies of the featured exclusive weapon across its evolution chain. A six-star weapon objective requires an actual six-star copy.

Collecting rewards uses `/live-event/hero-growth-event/claim-all` with the selected mission IDs. A recorded clear remains available if you later use the weapon as material. The server reads both forms of the client's payment flag and records each reward once. Each mission has its own counter, including tiers that share a display group.

| Global event ID | Featured hero base ID | Global dates | Milestones |
| --- | --- | --- | --- |
| 10001 | 674 | October 28 to November 11, 2025 | 30 |
| 10002 | 695 | July 21 to August 4, 2026 | 30 |
| 10003 | 701 | October 13 to October 27, 2026 | 30 |

These are the three editions in Android 3.57.0's `s3herogrowthevent` and `seasondate.EventPeriod` tables. All three Global claim windows closed at the end of their respective events.

Signed packet tests cover initial enrollment, partial progress, imported payment flags, repeated requests, and the separate play and reward deadlines. A host test using copies of an imported inventory at the three historical start times recorded and paid all 90 stock milestones. APK playthrough verification is pending.
