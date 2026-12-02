# Heavenhold Civil Affairs Center

The local server saves the four daily complaints, objective counts, service points and refusal timer in the modern Heavenhold village. Open the Civil Affairs Center to take requests. Complete their objectives in the village, claim each finished request and collect the service rewards. The fourth milestone awards 20 gems. [Civil Affairs Center update](https://www.guardiantales.com/news/4569)

| Packet under `/lobby-village/` | What it does |
| --- | --- |
| `refresh-complaints` | Returns the current board. At the daily reset it draws four eligible complaints and resets service milestones. |
| `accept-complaints` | Accepts one or more requests from the current board. |
| `refuse-complaints` | Spends one refusal per replaced request. It keeps the other slots and excludes cards already on the board from the replacement draw. |
| `charge-refuse-count` | Restores available refusals according to the saved timer. The installed counter allows three refusals and recovers one every six hours. |
| `add-interaction-count` | Records a matching objective. Specialist purchases charge their displayed price and resolve their stock weighted rewards or lucky bags. Both migrant dialogue outcomes advance the event. |
| `claim-complete-complaints` | Checks each required interaction, pays each finished complaint, increases the lifetime completion count and earns one daily service point per complaint. |
| `claim-service-point-rewards` | Pays the outstanding milestones together. The installed Global catalog awards 40,000 EXP, 20,000 gold, 30 powder and 20 gems across the four steps. |

The installed Global tables contain 64 requests and define Civil Affairs Center level requirements, event availability, objective targets, specialist prices and rewards. The local server draws uniformly from eligible requests. The production server's base selection weights have not been recovered. The local daily board rolls over at midnight UTC. The client supplies neither a permanent settler ID nor an item reward for choosing to accept a migrant in the complaint dialogue. Permanent ticket-based recruitment is a separate village action.

The signed packet tests cover retries, invalid choices, atomic purchase and claim failures, refusal recharge and daily rollover. A replay on an in-memory copy of the imported Global account completed all four saved requests and claimed all four daily milestones.
