# Hero Limited Reset

The local server supports **Limited Reset** on a hero while the saved account has an active `HeroRevert` buff. The Android 3.57.0 catalog contains a 14-day Hero Revert item (350008). Receiving or activating that item is a separate operation.

The game sends the selected hero's inventory ID as `CharacterId` to `/user/account-buff-recall-character-growth`. A successful response contains the updated `User` and an `AddedItems` list for the refund preview.

| What the hero spent | What the account receives |
| --- | --- |
| Hero experience | The selected hero's saved `Experience` as hero XP (asset 70004). |
| Awakening stones | The stone costs for the opened nodes in that hero's own awakening tree. Nodes opened for free in the local editor refund zero stones. |
| Awakening gold | The hero's recorded `AwakeningTreeGold` as gold (asset 70001), including the effect of any discount when the nodes were opened. |

The client checks the buff expiry, the training assignment across all forms of the same hero, the hero's saved `UseRecallItem` flag and whether there is anything to refund. The in-game help associates the flag with previous Hero or Awakening Reset and the Knight's Season 3 Jumping Ticket. The local handler reads the flag from the save. The older local reset implementations have no verified flag update.

The 3.57.0 client supplies the request fields, eligibility checks and refund preview. The persisted changes are reconstructed from its Limited Reset description. The hero returns to level 1 with an empty awakening tree. Unclaimed level and awakening knowledge objectives use the resulting progress. Previously paid knowledge reward flags stay recorded. A repeated packet returns the original refund and the current user state without crediting inventory again.

Three signed packet tests cover an active buff, a discounted awakening, a free node, an XP-only reset, eligibility failures, balance overflow and reconnect retries. A read-only copy of an imported account rejected the action with its original buff state. With a temporary future expiry in memory, a single reset refunded 20,532,579 hero XP, 1,635,600 gold and 4,497 stones across seven types. The copied hero changed only its experience, awakening mask and awakening gold. In-game verification still requires an account with an active buff.
