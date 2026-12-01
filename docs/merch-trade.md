# Merch sales and the World Exploration exchange

**Bag → Sell** sends `/merch/sell/v2` with a lowercase `items` map of inventory IDs to quantities. Individual merch sells for gold according to its level, original rarity and current rarity. The client adds the applicable level and evolution gold costs and applies the installed retail rate of 50%. A fresh Normal merch sells for 450 gold. Merch upgraders use their own gold value and can be sold in partial stacks.

The bag asks for confirmation when a selected copy is equipped or used in a party preset. A successful sale clears those slots and credits the gold together. Locked copies and Training Room assignments block the sale. A rejected batch leaves the selection and balance intact.

**World Exploration Resource Exchange** sends `/exchange/merch` without any item selection. It converts all eligible resources into World Exploration Coins. The local server follows the five rates published for the closure of World Exploration. [Global update notes](https://www.guardiantales.com/news/4462?lang=en)

| Resource | World Exploration Coins per unit |
| --- | ---: |
| Princess' Edict | 240 |
| Crafting Accelerator | 120 |
| Mystic Thread | 60 |
| Any of the eleven World Exploration blueprints | 20 |
| Clay, Circuit Board or Dye | 8 |

Both operations retain a request receipt, so reconnecting after a sale or exchange cannot spend the same resources twice. The installed client defines the batch exchange request. A direct caller for it in the current menus has not been confirmed.
