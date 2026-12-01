# One-Act Play rewards

Heavenhold and the Lobby Village theatre both send `/user/claim-one-act-play-rewards` after an episode, with its numeric `OneActPlayId`. The client reads `AddedItems` to show the reward. The local server saves the currency change and the episode's bit in `UserClaimedReward.OneActPlay` together. Imported claim flags also count, including when the original unlock item is gone.

The Global 3.57 catalog contains 42 released, visible episodes eligible for the theatre's unlock checks.

| Category | Episodes | Unlock condition | First-view reward |
| --- | ---: | --- | --- |
| Comic | 18 | Complete the listed story quest | 10 free gems |
| Novel | 10 | Complete the listed story quest | 10 free gems |
| X-Log | 10 | Own the episode's recording | 50 free gems |
| Visitor Book | 4 | The opening episode is available immediately. Each later episode needs its own item. | 10 free gems |

The source also contains six hidden chapter endings and a comic reserved for a later Global version. The local theatre follows the installed visibility, version and release-date rules.
