# Android dispatch and resident recruitment

| Packet under `/lobby-village/` | Local behavior |
| --- | --- |
| `prepare-dispatch` | Opens one of the dispatch base's stock departure events. Returning to the base preserves that event. |
| `start-dispatch` | Checks the opening event and choice, charges the discounted SP price, saves the departure reward group, selects a return event and starts the building clock. |
| `finish-dispatch` | After the recorded end time, accepts the matching return choice or a null choice for an event with no options. Charges the return price, grants the rewards and frees the base. |
| `summon-villager/v2` | Uses the inn level, the chosen recruitment group, discovered FaceBreak followers, owned residents, group price, rarity weights and ten-attempt guarantee. Auto recruitment stops at the first new resident or when SP runs out. |
| `summon-settler` | Consumes the owned migrant invitation selected by its inventory ID and adds its resident to the village. The Global build has one obtainable invitation, item 330001 for settler 1. |

The Global client contains one dispatch rule with ten departure events. Its base duration is twelve hours. Buildings in the same section affect the duration, SP price and likelihood of a return event with choices. Assigned residents add rarity and specialization bonuses. The signed response lists the opening-choice rewards separately for the client's results popup. The local server rolls each candidate independently using its listed percentage. The original host's random draw algorithm has not been recovered. [Official Dispatch Outpost update](https://www.guardiantales.com/news/4604?lang=en)

The recruitment ticket and paid resident draws are separate features. In this build each follower group defines its SP cost, minimum inn level, minimum known group members, success chance and rarity weights. On a successful local draw, the server chooses among available rarity tiers using those weights, then chooses a missing discovered member within that tier. [Official recruitment update](https://www.guardiantales.com/news/4582?lang=en)

Signed tests cover the full dispatch cycle, finish events with and without a choice, timing and wrong-choice rejection, failed and guaranteed recruitment, ticket consumption and retries. A signed replay on the imported save's in-memory copy completed a dispatch at its existing base. The copy already owned the available settler and all discovered eligible followers, so the positive recruitment replay removed one of each from the copy and supplied a test invitation.
