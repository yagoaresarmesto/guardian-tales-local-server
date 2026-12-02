# Speedy Quiz

Speedy Quiz opens from Events during a scheduled Global edition. All three Global editions preserved in Android 3.57.0 have ended. The last one accepted answers through January 20, 2026 at 04:59:59 UTC and season reward claims through January 27 at 04:59:59 UTC.

| Global edition | Play period (UTC) | Questions per game | Regular / fifth correct answer | Perfect game |
| --- | --- | ---: | ---: | ---: |
| 1 | July 22 – August 5, 2025 | 20 | 5 / 10 | 120 |
| 2 | November 11 – 25, 2025 | 10 | 20 / 40 | 240 |
| 3 | January 6 – 20, 2026 | 10 | 20 / 40 | 240 |

The installed `quizevents` table holds five editions, 273 questions, 819 possible answers and 127 daily or season milestone rows. Editions 5001 and 5002 carry Japanese schedules and placeholder 2021 Global dates. The local backend uses the configured Global dates. The installed daily allowance is three attempts. The original November update increased the limit from two to three. [Global release notes](https://www.guardiantales.com/news/4725)

| Server call | Request | What the player sees |
| --- | --- | --- |
| `/live-event/enter` | Empty | Creates an eligible event record during play and refreshes the daily counter and best score when a new day begins. |
| `/live-event/set-up-quiz-board` | `EventId` | Start spends one daily attempt and deals distinct questions from the edition's pool. Starting another game abandons the previous unfinished board. |
| `/live-event/quiz-answer` | `EventId`, `quizSetId`, `answerId` | Checks the next question and scores its selected answer. The game client starts the 15-second timer when it shows the question and submits answer zero on timeout. Each accepted submission advances one question. |
| `/live-event/claim-quiz-rewards` | `EventId`, `QuizEventRewardType` | Claims all earned steps on the selected track. Daily is 1 and Season is 2. Daily claims close at the end of play. Remaining season claims open through the edition's reward deadline. |

Only a finished game contributes points. The daily track keeps the highest finished score that day. The season track adds every finished game's score. Player progress, unique equipment and item grants are saved with the request receipt. A retry of the same packet returns the original outcome.

The client reads `QuizBoard.QuizSetIds`, `CompletedQuizCount` and `NowPoints` after setup and each answer. The saved event has `DailyPlayCount`, `DailyPoints` and `SeasonPoints`. Native methods 65499–65501 provide the request signatures. Methods 175491 and 175473 read the board, method 175503 submits the timeout, and method 175343 displays the granted items and heroes.

Signed tests cover shuffled boards, order and choice validation, a timeout, every-fifth scoring, two games at different scores, the daily limit, rollover, reconnect, retries and reward grace. Signed requests against an in-memory copy of an imported account completed all three Global editions at their historical dates. Separate clone-only milestone checks exercised the final reward steps, including the first edition's hero. In-game rendering during an active edition remains unverified.

