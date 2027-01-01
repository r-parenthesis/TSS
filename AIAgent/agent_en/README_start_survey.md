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
- With `--record folder`, the whole console log is also written to `agent_log_<date>_<time>.txt` in the same folder
  (2026-12-19; turned off by `--no-log-file`). Reasons such as why a plan was stopped can be checked even after the console is closed.
  Please upload it together with the record files as well.
- Upload the files after closing MAME; the agent may stay open. These two files are closed while the agent waits for MAME to connect
  (2026-12-26). Before, they stayed open until the agent ended, and some uploaded logs were empty (0 bytes), probably because they
  were uploaded while still open.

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

## Choosing plans by the player's side (2026-12-15)

Following the results above, when a formation appears and the player is far from the plan's waiting position, the agent
now switches to a plan that succeeds more often when started from the player's side (`PerfectPlayer.side_pick`).

- The switch is made when starting a normal formation without an orb (not in formations with equal health or during a
  fever, as the counts were not measured in those states). If the player is within `SIDE_NEAR` (8 dots) of the main plan's
  waiting position, the main plan is kept, unless a `SIDE_STARTS` point where the counts were measured is closer than the
  waiting position: then the counts decide (2026-12-21. Before this, in formations where the MAME side-demo position
  (20 dots, $7200) was within 8 dots of the waiting position, the main plan kept being used although it fails from there).
- Within `SIDE_CENTER_DOTS` (4 dots) of the center line the side is not decided (the main plan is kept). Outside it, the
  side the formation comes from is `same` and the other side is `opp`.
- If the main plan's success count on that side (`chars_side`) is below `SIDE_KEEP` (3), the agent uses the plan with the
  most successes on that side among the plans usable for the character (excluding plans for the star coin or for being
  hit), only if it has more than the main plan.
- The counts are measured by `tss_plan_faster.py sides`, starting with the player at 3 spots on that side (`SIDE_STARTS`:
  12 dots from the center line at Y $6400, 20 dots at Y $7200, 36 dots at Y $8000), and are written to `chars_side` in the
  library. 34,373 pairs were measured for characters 1-12. With the switch, the total successes out of 3 rise from 1,636 to
  3,556 on the same side (1,249 pairs) and from 1,844 to 4,283 on the opposite side (1,511 pairs) (simulator).
- The reaper check is done only on the one plan chosen, so the look-ahead does not grow. The switch itself takes about
  3.6 µs.
- The log shows `[perfect] formation ...: the player is on the ... side` lines, and `[agent] plans chosen by the player's
  side: N` at disconnect. Survey records (`plan`) get `"picked"`.
- `--no-side-pick` turns the switch off. `--perfect-demo-side SIDE[:DOTS[:Y]]` (default 20 dots, Y $7200) starts the demo
  with the player on that side.

### Check with the MAME demo (character 3, player at 20 dots from the center line, Y $7200)

32 pairs per side were picked from formations (below 32) whose plan changes with the switch, and 4 runs of 600 s each
were made without the reaper (NODEATH). Perfects with the switch and with `--no-side-pick` (main plan kept):

| Player's side | With the switch | Main plan kept | Pairs better | Pairs worse |
|---|---|---|---|---|
| Same side | 295/342 (86%) | 136/286 (48%) | 18 | 2 |
| Opposite side | 307/354 (87%) | 133/280 (48%) | 19 | 0 |

The 2 worse pairs (10/0@14: 8/11 vs 9/9, 3/1@12: 9/12 vs 11/11) differ only slightly.

### Check in a match (MAME, 1P = character 12 of version 1.3.0, 2P = character 3)

A match with the switch (vs2) was run to about the same number of frames (596 formations) as the match in "First results"
above (vs1, without the switch).

| | vs1 (no switch) | vs2 (switch) |
|---|---|---|
| Round 1 | 1P DEATH K.O., 684.70 s, bombs 1P 2, 2P 0 | 1P DEATH K.O., 912.35 s, bombs 1P 2, 2P 0 |
| Round 2 | stopped around frame 175000 | 1P DEATH K.O., 708.02 s, bombs 1P 2, 2P 0 |
| Perfects of formations whose plan was started | 54/155 (34%) | 70/174 (40%) |
| Formations started 33+ dots from the waiting position | 13/58 (22%) | 30/81 (37%) |
| Waiting position on the same side, player on the opposite side | 2/21 (9%) | 12/18 (66%) |
| Plans chosen by side | - | 7/25 (28%) |

Most failures of plans chosen by side had reasons the demo does not have: zako lost outside the chain, the reaper check,
predicted contact on the way to the star coin, charge attacks. Trying the first 18 cases in the simulator from the player's
position in the match, 5 starts each, the chosen plans succeeded 64/90 and the main plans 31/90, so the switch itself works.
In 34/1@15, however, the player was 47 dots from the center line (outside the measured range of 36 dots), and the main
plan succeeded 5/5 against 1/5 for the chosen plan. Each is a single match, so more cases are needed before judging.

## Right after contact, choose by the counts right after contact (2026-12-15)

When a formation appears while movement and shots are slowed after touching formation zako (the player's +$78 is not 0;
this includes the knock-back and stun), the side switch uses the success counts right after contact (`chars_side_slow`)
instead of the normal counts (`chars_side`) (`PerfectPlayer.is_slow`, `side_pick(..., slow=True)`).

- The counts right after contact are measured by `tss_plan_faster.py sides --what slow`, starting with the timer +$76 at
  299 (when control comes back) and the player at the 3 spots on that side (`SIDE_STARTS`). 34,376 pairs were measured for
  characters 1-12.
- If the timer is below `SLOW_PICK_MIN` (150), the slowdown ends during the plan, so the normal counts are used.
- The other conditions of the switch (normal formation without an orb, more than 8 dots from the waiting position, more
  than 4 dots from the center line, main plan's count on that side below 3) are the same as for the normal switch.
- Total successes right after contact (out of 3) in the simulator, with the player at 20 dots from the center line and
  Y $7200 (characters 1-12, 11,256 pairs per side):

| Player's side | Main plan | Chosen by normal counts | Chosen by counts right after contact | Pairs whose plan changes |
|---|---|---|---|---|
| Same side | 13,730 (41%) | 14,156 (42%) | 20,478 (61%) | 3,563 |
| Opposite side | 14,248 (42%) | 14,853 (44%) | 21,053 (62%) | 3,493 |

- The switch line in the log gets ` right after contact`, and `(right after contact: N)` is printed at disconnect. Survey
  records (`plan`) get `"slow"`.
- `--no-slow-pick` makes the agent choose by the normal counts right after contact too. `--perfect-demo-slow [TIMER]`
  (default 299) starts each demo formation right after contact (+$78 set to 1, +$76 to TIMER).

### Check with the MAME demo (character 3, player at 20 dots from the center line, Y $7200, right after contact)

32 pairs per side were picked from formations (below 32) whose plan changes when chosen by the counts right after
contact, and 4 runs of 600 s each were made without the reaper (NODEATH). Every formation started with the player right
after contact (timer 299, `--perfect-demo-slow`). Perfects when choosing by the counts right after contact and with
`--no-slow-pick` (side switch by the normal counts):

| Player's side | By counts right after contact | By normal counts | Pairs better | Pairs worse |
|---|---|---|---|---|
| Same side | 312/366 (85%) | 66/258 (26%) | 24 | 1 |
| Opposite side | 252/320 (79%) | 55/236 (23%) | 22 | 1 |

The worse pairs are 11/1@14 (8/12 vs 11/11) and 31/0@13 (2/9 vs 8/8). Some pairs fail either way (1/0@15, 27/0@13,
30/1@15).
