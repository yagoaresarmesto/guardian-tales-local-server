# Solo Raid (Boss Rush)

Boss Rush uses three consecutive steps. During a scheduled Global season, start a Challenge, select a boss and difficulty for the current step, and choose a team from the ten Boss Rush party slots. Each hero can fight once per challenge. Abandoning a battle makes that step available to retry. Completing step three or pressing Conclude totals the completed steps. Your highest total for that season becomes your personal record.

| Game action | Server call | Local behavior |
| --- | --- | --- |
| Open Boss Rush | `/single-raid/enter` | Returns the current season, run, claimed rewards and best record. |
| Start a Challenge | `/single-raid/challenge` | Creates the three steps. Reopening an unfinished challenge resumes it. |
| Choose Trials | `/single-raid/set-rules` | Saves the selected rules per step and boss. Checks the season’s available trials, boss exclusions and mutually exclusive trial tiers. |
| Enter a scored battle | `/single-raid/start-stage` | Checks the difficulty belongs to the available step and fixes the selected heroes and rules for this fight. |
| Finish or leave | `/single-raid/end-stage` | Scores a completed fight. The return-to-lobby request also works after the stage has closed. |
| Finish a Challenge early | `/single-raid/conclude` | Records the completed steps and keeps the higher personal best. |
| Open rankings | `/single-raid/get-rankings` | Displays the local player’s personal best with its teams and trials. |
| Collect threshold rewards | `/single-raid/claim-rewards` | Pays the selected, earned reward tiers from the season’s own reward group. The claim and inventory changes are saved together. |
| Practice | `/single-raid/start-practice`, `/single-raid/end-practice` | Returns a score for a preserved boss independently of challenge progress. |

The local score uses the existing practice formula. Damage is capped at the boss’s HP. The base score scales with damage, a kill adds the authored kill bonus and a bonus for time remaining, and the difficulty and trial multipliers apply to the sum. A battle finishing after the scoring window earns no points.

The 3.57 Global data contains 87 regular seasons and five event seasons, covering 1,853 playable challenge IDs. The last regular scoring window closed January 18, 2026. The last event scoring window closed August 18, 2026, and reward claims closed August 25. On December 1, 2026, the installed calendar has no active Boss Rush season. Historical practice calls still work. The client decides whether to show their entry button.

This is single-player scoring with repeatable challenges. The local rankings show one account. Historical weekly entry quotas and online division standings are outside this implementation. Validation covered signed request sequences and a three-team challenge on an in-memory copy of an imported account with the clock set inside the shipped event window.
