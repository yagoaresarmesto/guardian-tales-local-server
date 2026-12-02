# Local profile summary and decoration

The guild member panel's `/user/get-user-summary` read serves the saved local
player. It returns the player's Arena trophy and rank, the local guild view,
and six personal scarecrow scores when the player is in a guild.

| Request | Local behavior |
|---|---|
| `/user/open-profile-sticker-pack` | Returns the earned sticker packs saved for this account, including packs acquired through the supported Kama-ZONE shop. |
| `/user/set-profile-board` | Saves a board listed under one of the account's earned packs. |
| `/user/set-profile-stickers` | Saves the stickers' catalog IDs, placement, rotation, text and layering. The installed Global catalog allows up to 20 stickers and one text sticker. |

Reopening the card loads the saved design. Server-only profile reads are
restricted to the local player. The imported save has no recorded sticker
packs. Automated editing tests used an eligible fixture with owned packs,
verified that the design survives a reconnect, and checked that a retry of an
old request preserves the newer design.
