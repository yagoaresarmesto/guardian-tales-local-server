# Game mail

The envelope in the lobby opens the local account's ordinary inbox. A new guest starts with an empty inbox. Existing snapshots with the four standard startup reads also start empty. A private snapshot can include its own `/inbox/list` response as an additional entry under `startup_reads`. The response uses `body_type: 1` and a `value` object containing the original `InboxItems` array.

| Action | Server call | Local behavior |
| --- | --- | --- |
| Open the envelope | `/inbox/list` | Shows this account's available letters, newest ID first. A `LastInboxItemId` cursor requests older entries. |
| Collect one letter | `/inbox/open` | Reads the saved attachments for the selected `InboxItemId` and records receipt. Expired letters cannot be collected. |
| Collect all | `/inbox/open-all` | Collects available ordinary letters in one transaction. Reconnecting and retrying an earlier claim preserves the resulting inventory. |

Item and hero rewards come from the letter and the installed client tables. An already-owned hero converts to the Hero Crystals configured for that hero's category. The reward popup receives the items and newly added heroes. An unsupported attachment leaves the entire selection available for another attempt. Ad letters use a separate service, and publisher mail is managed by the publisher inbox.
