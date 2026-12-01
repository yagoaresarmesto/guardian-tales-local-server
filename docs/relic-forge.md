# Expedition relic forge

The local server handles **Break Down** and **Evolution** at the Expedition forge. Both actions use the installed client's `expedition.Relic` grade rules and `items` definitions for the four relic families.

| Relic rarity | Break Down gives | Evolution costs |
| --- | --- | --- |
| Normal | 1 Arcane Stone | — |
| Rare | 10 Arcane Stones | — |
| Unique | 30 Arcane Stones | 15 Superior Arcane Stones to reach Legend |
| Legend | 5 Superior Arcane Stones | 25 Superior Arcane Stones to reach Epic |
| Epic | 13 Superior Arcane Stones | — |

**Break Down** sends the selected inventory IDs as `ItemIds` to `/item/decomposition-relic`. The client shows a confirmation for equipped relics and saved parties. The server removes the chosen copies, clears those equipment slots and credits the totals in the same transaction. Unlock a protected copy and remove any socketed jewel before breaking it down.

**Evolution** sends one inventory ID as `RelicId` to `/item/evolve-relic`. The upgraded relic keeps that ID, its family, locks and equipment assignments. Its basic stats retain their types and can improve. Unique to Legend adds a third basic stat. Existing sub-options carry over, including the roll's position within the new Mystic Resistance range. A relic that has never been endowed keeps its sub-options empty. A pending option-change preview for the old rarity expires.

The client provides the allowed stat ranges and weights for the new slot. The offline implementation draws uniformly within the permitted level range for a basic stat after applying the previous value as its minimum. The retail server's probability distribution within that range is unknown.

Both forge responses include the updated user inventory. Replaying a request after reconnecting returns the current inventory without charging or crediting the action again.
