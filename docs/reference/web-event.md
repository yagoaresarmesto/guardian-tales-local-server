# Web Event point rewards and exchange shop

**Implemented, needs data.** The installed Global build contains one Web Event, Yutnori. Its 48 point milestones and nine shop offers work against an eligible saved `UserEvent.WebEvents` record. The original points, cash, token balance and board state belong to that event. Its separate board and settlement service would need to produce that state for a fresh player to earn the balances.

| Native request | Saved progress used | Result |
| --- | --- | --- |
| `/live-event/claim-web-point-rewards` with `EventId`, `Step` | Points meet the next milestone | Grants the milestone items and advances the last claimed step. |
| `/live-event/claim-all-web-point-rewards` with `EventId` | Points meet one or more outstanding milestones | Grants each earned tier once. The top tier is step 48 at 200,000 points. |
| `/live-event/buy-items-by-web-event-cash` with `EventId`, `BuyShopId`, `Count` | Sufficient Web Event cash and remaining stock | Exchanges cash for items and increments the offer counter. Six offers have finite stock. The other three can be bought while cash lasts. |

The Global schedule for season 2000342 has a four-second placeholder play window on January 1, 2020 in the table's UTC+9 timezone. The last second of reward grace follows immediately afterward. The Korean release has a separate February 2026 schedule. The Global backend checks its own dates and only spends already-earned currency. The local save used for testing had an empty Web Events collection.

Native senders 65495–65497 supply the three request shapes. The reward and shop UI methods 159251, 159255 and 159256 check the claim period. The shop uses the same `PurchaseCounter2` resource as an ordinary live event. Yutnori's separate point and shop tables spell the reward item key `itemid`. Its milestones grant items and its shop spends cash directly.

Signed packet tests check tier order, insufficient cash, depleted stock, malformed orders, calendar closure, atomic rollback and request replay. A temporary copy of an imported save used the actual client calendar and data with a fixture record containing 200,000 points and 1,268 cash. All 48 milestones and nine offers redeemed successfully. The running game and the external web board were outside this test.

