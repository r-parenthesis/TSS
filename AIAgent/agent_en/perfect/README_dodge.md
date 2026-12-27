# Dodging and returning to the plan (tss_dodge.py)

Used by default when running with `--rom` (disable with `--no-dodge`).

Previously, when a dangerous object came within 40 dots midway through a plan, the plan was abandoned at once. Dangerous objects are reapers, sent attacks and boss-related objects. Now the judgement goes in this order.

1. **Look ahead whether continuing the plan gets hit**
   - Run a copy of the plan controller in the simulator and advance the game 24 frames with that input.
   - If life does not drop, continue as is. Re-check every 3 frames.
2. **If it gets hit, dodge**
   - Among the directions and lengths allowed at the current time by the "allowance table" below, choose one that the lookahead says does not get hit.
   - While dodging, do not fire; keep pressing that direction.
   - Then return to the plan. The controller continues from where it should be, counting the frames spent away.
3. **If none works, abandon the plan as before**
   - Return to normal evasion.

This judgement begins in the frame after the start of a plan. When that would be too late, it is made in the frame that starts the plan (since
2026-12-26; see "Preventing hits at the start of a plan" below).

## Allowance table (perfect/tss_dodge_profiles.json)

A table per plan, checked in the simulator.
- At times every 12 frames from the plan start, leave by pressing one of 6 directions for 10 or 20 frames, then return to the plan.
  - The directions are left, right, up, down, up-left, up-right.
- Combinations that still give a perfect without being hit are recorded.
- At run time, only those allowed at both of the two surrounding times are used.
- Tables were made for 306 plans. At 90% of the checked times, some direction allows dodging.
- During luring, pre-shooting and just before detonation, it is "none allowed".

Example (`python3 tss_dodge.py show 21/0@15`):

```
21/0@15: the formation ends at 216 F
    48 F: L10 L20 R10 R20 U10 U20 D10 D20 UL10 UL20 UR10 UR20
    72 F: L10 R10 U10 U20 D10 UL10 UL20 UR10
    84 F: L10 U10 UL10
    96 F: (none allowed)
   108 F: U10 UR10
```

**When you add or change library plans, rebuild the table.**
- Only keys without a table are built, so additions finish quickly: 10-70 seconds per plan.
- For keys whose plan differs from the one the table was built from, the table is not used at run time (only the lookahead of whether to continue the plan is done).

```bash
python3 tss_dodge.py build --rom twinspri.zip --bios neogeo.zip --jobs 4
```

To rebuild specific keys, add `--keys 21/0@15,13/0 --redo`.

## Preventing hits at the start of a plan (`START_CHECK`, `RESUME_NOW`, `--no-start-check`, 2026-12-26)

The judgement above begins in the frame after the start of a plan. The first frame just returned the plan's input.

- **Problem**: many plans do not shoot at the beginning. When normal play is in the middle of shooting down an attack, the firing stops and the attack
  survives. Even if the next frame finds out that the plan would be hit and gives it up, the agent could be hit.
  - Example: record `20261219_230746`, frame 21668. In the bottom-right corner, the plan of formation 11 started while a normal attack falling from
    right above was being shot down. The plan ended after 1 frame, but the pause in the firing let the attack survive, and the agent was hit
    (life 40 -> 16).

There were two causes, and both are fixed.

1. **The move was not chosen again right after coming back** (`tss_p2_agent.Agent.RESUME_NOW`)
   - When a plan ended after 1-2 frames, normal play went on with the move it had chosen before the plan. That move had been chosen because "it is not
     hit if the firing goes on", so it is hit once the firing has paused. In the example too, moving down at once while shooting would have been safe.
   - Now normal play chooses its move again as soon as it comes back from a plan (or from luring a reverse attack to send a boss attack). It already did
     so after plans that ran for 3 frames or more.
2. **There was no judgement in the frame that starts the plan** (`PerfectPlayer.START_CHECK`)
   - In a corner with few ways out, a single frame of the plan can be enough to make a hit unavoidable, however the agent moves afterwards.
   - Now, if a dangerous object is near in the frame that starts a plan, the lookahead checks whether a way out remains after one frame of the plan
     (9 directions are tried in turn, stopping at the first one that is not hit).
     - It remains -> start as before.
     - It does not -> make the judgement above (go on, dodge or give up) at once instead of in the next frame. When giving up, the plan is not started,
       and normal play goes on, shooting and evading. The log shows `one more frame of the plan would leave no way out: decide now`.

- **Both are needed**: with only 1, the agent is hit 13 times in the "125 artificial scenes" below. With only 2, it is hit in 18 of 18 runs of the scene
  in the example.
- **When it happens**: case 2 occurs almost only when the agent is in a corner. States with one attack placed right above the agent were checked with the
  lookahead. A 2-frame pause in the firing alone made the hit unavoidable in 25 of 27,973 states within 5 dots of a corner, and in 0 of 8,390 states at the
  recorded positions.
- `--no-start-check` restores the previous behavior of both.

### Tests (previous / new version)

| Test | Hits | Bombs | Other |
|---|---|---|---|
| The scene in the example, 18 runs each | 18 / 0 | 0 / 0 | |
| The scene in the example with the real clock, 24 runs each | 6 / 0 | 0 / 0 | |
| 125 artificial scenes (the agent is in a corner, a formation starts 1-8 frames before an attack arrives) | 13 / 0 | 42 / 40 | no scene got worse |
| 50 recorded scenes in which the plan is given up or a dodge begins at the start, 35 variations each | 13 / 12 | 0 / 0 | perfects of that formation 565 / 565, all perfects 1094 / 1102, attacks sent 22766 / 22805 |
| 113 recorded scenes with something dangerous near at the start in which the plan goes on | 0 / 0 | 0 / 0 | same result in 112 scenes |
| 22 scenes with bombs or hits in earlier test plays, 4 runs each | 0 / 0 | 16 / 16 | same result in all 88 runs |
| 72 scenes in the middle of a round, 3 runs each | 0 / 0 | 3 / 3 | same result in 206 of 216 runs; perfects 249 / 250, attacks sent 4548 / 4565, K.O. of 1P 148 / 147 |
| 71 formations with an orb for 2P, 3 runs each | 0 / 0 | 5 / 5 | same result in 212 of 213 runs; orbs destroyed 191 / 191 |
| 24 matches each at the real pace (3,000 frames) | 0 / 0 | 0 / 0 | perfects 90 / 88, attacks sent 1624 / 1647, boss attacks 29 / 31, mean reply time 0.36 / 0.36 ms |

- Except for the tests marked "real", the clock was stopped (no candidates are dropped by time limits), so that both versions run under the same
  conditions.
- The hits in the test with varied starts come from the first inputs, which were fixed to vary the start and led towards an attack. The 12 cases of the new version are
  also hit with the previous version.
- The mean reply time over all 72,000 frames of `20261226_102717` and `20261226_170117` is 1.23 / 1.23 ms. In the 35 frames that start a plan with something dangerous
  near, the mean is 2.0 / 2.6 ms and the maximum 10.8 / 11.5 ms.
- Replays of records (`20261226_102717`, `20261226_170117` and `20261226_232922`, 76,476 frames): with `--no-start-check`, all replies are the same as those of
  the previous version. The replies of the Japanese and the English version are also all the same.

## Tests in MAME (AI vs CPU, one run each)

| Setting | Plans started | Perfects | Plans abandoned for attacks | Hits |
|---|---|---|---|---|
| `--rom`, no dodging | 103 | 51 (**50%**) | 48 | 3 |
| `--rom`, dodge and return | 94 | 65 (**69%**) | 16 | 3 |
| no `--rom`, no dodging | 177 | 80 (45%) | 80 | 8 |
| no `--rom`, `--dodge` (simple judgement) | 156 | 66 (42%) | 61 | 13 |

- With `--rom`, the perfect rate rose from 50% to 69%. Plans abandoned for attacks fell to about a third. Hits did not increase.
  - What helped was mainly the "continuing does not get hit" judgement of (1). The plan was continued by this judgement 46 times.
  - Actual dodges in (2) happened 20 times. Of the 11 plans that dodged, 3 ended in a perfect.
- Without `--rom`, the simple judgement (move away from the dangerous object at its current movement) increased hits and did not raise the rate. So it is not used by default without `--rom`.
- Each setting is a single run, so the numbers vary by about ±5-7%.

## Possible future improvements

- The success rate after dodging is low (3/11), so extend the lookahead from 24 frames to the end of the formation.
  - Choose by whether the plan succeeds to the end (0.1-0.3 s each; expected to be practical when parallelized with `--workers`).
- Supplement the table with "sections where the human dodged in human models" (needs a practice setting that keeps attacks).
