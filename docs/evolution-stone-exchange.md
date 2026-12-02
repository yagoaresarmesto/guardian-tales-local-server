# Evolution Stone exchange

The Bag's exchange sends `/item/exchange-evolvestone` with an `ExchangeStones`
map from owned inventory stack IDs to the selected quantities. The current
client trims the combined selection to a whole crystal within each rarity.
The installed Global catalog sets the rates at 80 rare Evolution Stones,
40 unique Evolution Stones, or 20 Myth Stones per Hero Crystal. The server
validates the selected quantities, debits the stacks and credits the crystals
together. A retry returns the saved inventory with zero additional payout.

The Shop's migration shortcut sends `/exchange/evolve-stones` with an empty
body. It converts the 29 retired personal rare Evolution Stone types into the
unified rare stone at one for one while preserving the player's existing unified
balance, normal and unique Evolution Stones, and Myth Stones.

Signed fixture tests cover a mixed-rarity selection, two stacks contributing to
one crystal, a repeat after reconnect and the retired-stone migration.
[Global Season 3 migration](https://www.guardiantales.com/news/4480) ·
[Myth Stone exchange](https://guardiantales.com/news/4705)
