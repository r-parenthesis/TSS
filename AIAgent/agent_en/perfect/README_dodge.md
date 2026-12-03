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
