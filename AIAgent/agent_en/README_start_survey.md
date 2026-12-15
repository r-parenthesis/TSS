# Survey of the player position when formations appear (tss_start_survey.py)

A study for "choosing the plan by the player position (which side of the center line) when a formation appears"
(2026-12-15). The agent's behaviour does not change; it only records.

## What is recorded

One record each time a formation starts:

| Field | Content |
|---|---|
| `sc`, `dir`, `speed` | The formation (script, direction, speed) |
| `x`, `y` | The player position on the frame the formation started |
| `side`, `off` | The player's side seen from the formation's direction. Formations with direction 0 come from the left of the screen, so X < $B400 is the "same" side (`same`) and X > $B400 the opposite side (`opp`). Direction 1 is the reverse. Within 4 dots of the center line: `center`. `off` is the offset from the center line (dots, positive on the opposite side) |
| `key`, `gx`, `gy`, `gside`, `dist`, `prepared` | Key of the started plan, its waiting position and side, the distance from the waiting position (dots), the formation the player was moving ahead for |
| `near`, `window`, `last` | Counts of the categories of thought frames in the 60 and 180 frames before the formation started, and the category of the last frame (table below) |
| `outcome`, `why` | Result: `perfect`, `fail` (reason), `skip` (reason for not starting the plan: `reaper`, `boss`, `charge`, `side rule`, `no plan` etc.), `round_over` |

Frame categories:

| Category | Meaning |
|---|---|
| `toward` / `at` | Moving to the waiting position / at the waiting position |
| `dodge` | There is a waiting position, but the player moved in another direction (dodging danger etc.: the lookahead chose otherwise) |
| `plan` / `perfect` | Running the previous formation's plan / other moves of the plan side (star coin chase etc.) |
| `stun` | Stunned |
| `over:<goal>` | Another goal of normal play replaced the waiting position (`boss`, `lure`, `away`, `chase`, `safe` etc.) |
| `noprep:<why>` | No waiting position. `low_p`: the prediction of the next formation is too uncertain, `no_pred`: cannot predict, `no_plan`: no plan for the predicted formation, `state`: not the usual in-round state, `off`: not set to move ahead |

Frames holding A for a charge shot are also counted separately as `charge`.

## Where the records go

- To the log (stderr) as `[survey] {JSON}` lines.
- With `--record folder`, also to `start_survey_<date>_<time>.jsonl` in that folder (one record per line).
  Please upload it together with the record files of test plays.

## Summary

```
python tss_start_survey.py report start_survey_20261215_113544.jsonl
```

Given logs (`p2.log` etc.), it reads the `[survey] ` lines. It shows the perfect rate by the player's side, by the
distance from the waiting position, and by the combination of the waiting position's side and the player's side; the
reasons for not starting plans and for failures; and the main reason in the last 60 frames for formations started
`--min-dots` (default 33) dots or more from the waiting position.

## First results (MAME, 1P = character 12 of version 1.3.0, 2P = character 3, 2026-12-15)

Round 1 was a DEATH K.O. by 1P (in-game time 684.70 s; bombs at the K.O.: 1P 2, 2P 0). Round 2 went on for a long time,
so it was stopped around frame 175000. 594 formations up to then:

- Of the 439 formations without a started plan, 371 were the reaper check, 49 charging, 13 the side rule of formation 16.
- Perfects of the 155 started plans: player on the same side 25/67 (37%), center 11/28 (39%), opposite side 18/60 (30%).
- By the waiting position's side and the player's side (formations with a started plan):

  | Waiting position \ player | same | center | opposite |
  |---|---|---|---|
  | same | 16/47 (34%) | 2/10 (20%) | 2/21 (10%) |
  | center | 5/10 (50%) | 9/16 (56%) | 6/14 (43%) |
  | opposite | 4/10 (40%) | 0/2 | 10/25 (40%) |

  Starting a plan whose waiting position is on the same side while the player is on the opposite side drops the
  success to 1 in 10.
- Main reason in the last 60 frames for the 58 formations started 33 dots or more from the waiting position
  (13 perfects, 22%): dodging danger (`dodge`) 21, no waiting position because the next formation's prediction was
  uncertain (`noprep:low_p`) 17, running the previous formation's plan 12, boss 6. By frames: `noprep:low_p` 30%,
  `dodge` 21%, `toward` 21%, `plan` 14%, `over:boss` 9%.

This is from one match only; decide after collecting more.
