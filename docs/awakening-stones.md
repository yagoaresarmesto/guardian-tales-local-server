# Awakening Stones

Open the Bag's Awakening Stone synthesis menu to turn an owned stack into the next grade. The client sends the inventory ID of the selected stack and the number of stones to make. On success, the local backend saves the updated stacks and the weekly usage for the resulting grade together. The weekly allowance resets on Monday at 00:00 UTC, matching the reset timestamps on the imported Global save.

| Output | Source | Cost per output | Weekly allowance |
|---|---|---:|---:|
| Mid-grade Awakening Stone | Low-grade Awakening Stone | 2 | 210 |
| High-grade Awakening Stone | Mid-grade Awakening Stone | 2 | 140 |
| Low-grade Dream Stone | High-grade Awakening Stone | 5 | 63 |
| Mid-grade Dream Stone | Low-grade Dream Stone | 2 | 42 |
| High-grade Dream Stone | Mid-grade Dream Stone | 2 | 21 |
| Legendary Awakening Stone | High-grade Dream Stone | 5 | 7 |
| Latent Awakening Stone | Legendary Awakening Stone | 10 | 1 |

These are the values in the retained Global 3.57.0 item table. The client slider accepts up to 100 outputs per request. Feature 35 in the same build supplies the unlock quest for the synthesis and exchange menu.

| Server call | Behavior |
|---|---|
| `/item/evolve-material` | Follows the source stone's `EvolveTo` and `EvolveRequiredAmount`. Applies the destination's `EvolveLimitCount`. |
| `/item/exchange-material` | Retained same-grade exchange for different stone types. Charges the destination's per-stone gold and material prices and uses its separate exchange allowance. Global removed the old swap tab when it introduced grade-integrated stones. |
| `/exchange/material` | The old-save conversion prompt collects existing ATK, DEF and HP stones in all three grades. It converts each one into one unified stone of the same grade. It preserves Dream, Legendary and Latent stones. A repeat with the same request ID preserves any newer drops. |

The client uses `AwakenstoneEvolveMenu.GetValidCount`, `AwakenstoneExchangMenu.SetSlider` and `MaterialConversionLimiter.GetCount` to calculate the selectable quantities. Its `MaterialExchangeUtils.IsLegacyMaterial` recognizes nine retired item IDs (60001–60009), and its legacy completion callback reads `AddedItems`. The conversion and weekly schedule are also described in the official updates. [World 19 update](https://guardiantales.com/news/4531) · [Awakening Stone weekly exchange update](https://www.guardiantales.com/news/3457?lang=en)
