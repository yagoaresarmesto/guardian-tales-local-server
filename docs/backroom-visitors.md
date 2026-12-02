# Backroom visitor gifts and friendship rewards

The Global client includes Girgas's White Day visit. Its event ran from March 18 at 05:00 UTC through April 1 at 04:59:59 UTC in 2025. The gift and reward menus stayed available through April 8 at 04:59:59 UTC. The local server follows those dates and reads the visitor record and event points from the save.

## Give a gift

The Backroom sends `/my-room/visitor-gifts` with the event ID, present ID and quantity. Each accepted order spends the visitor's event points and immediately adds friendship. The special gift allowance resets at the local server's daily reset, midnight UTC.

| Present | Available | Event points per gift | Friendship per gift | Daily limit |
|---|---|---:|---:|---:|
| Candy bouquet | Monday, Friday | 1,000 | 1,800 | 5 |
| Ice cream | Tuesday, Thursday | 1,000 | 1,800 | 5 |
| Cake | Wednesday, Saturday | 1,000 | 1,800 | 5 |
| Chocolate box | Sunday | 1,000 | 1,800 | 5 |
| Candy bottle | Every day | 500 | 400 | Unlimited |
| Candy | Every day | 100 | 60 | Unlimited |

## Collect friendship rewards

`/my-room/claim-friendship-reward` takes the event ID and collects every earned, unclaimed step. For example, the first 1,000 friendship points earn 100 free gems, 3 Hero Spirit Stones and 50 stamina. Step 50 requires 165,000 points. Each additional 10,000 points earns 20,000 gold, 20,000 experience and one awakening material. Claiming a repeat spends that interval and carries the remainder into the next level. Earned wallpaper and music appear in the Backroom media list.

A reconnect can replay the same gift or claim safely. Out-of-season saves and saves without the visitor record cannot spend points or collect rewards. This implementation covers giving gifts and collecting friendship rewards for an enrolled visitor. The original calendar has already ended.
