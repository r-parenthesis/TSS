# Predicting the next formation (tss_formation_seq.py)

Records formations as they appear and narrows down candidates for the next formation (script number) and its direction.
`tss_p2_agent.py` runs it automatically in normal matches and shows a prediction each time a formation appears.

## Rules used (from analysing the P ROM)

| Item | Rule |
|---|---|
| Groups | scripts 0-31 form 8 groups of 4 (group g = scripts 4g to 4g+3) |
| Within a group | the 4 scripts are shuffled and used in order; when all are used, shuffled again ($02B018). No script repeats within 4 |
| First 8 formations | one of 8 fixed group orders ($02BD72) |
| From the 9th formation | groups 2-7 are shuffled and used 6 at a time ($02AFC2) |
| Special bubble formations | come with a warning. Do not advance the order above. Warning formations with an orb do advance it |
| Direction | 0, 1, 0, 1 ... per formation, bubbles included (the first formation of a round is 0). **Always certain** |
| Warning | a counter ($x250) decreases by 1 per formation; trying to decrease it from 0 gives a warning, and it is reset to 4-12. It does not decrease during fever. If the previous formation was a perfect, it decreases by 1 more (stops at 0). On a warning, 1/2 a bubble formation (4 kinds), 1/2 a normal formation with an orb |

## Prediction methods

**1. Rules only (rules)**
- First 8 formations: keep only the tables whose beginning matches the groups seen so far, and give the probability of the next group.
- From the 9th formation: groups not yet seen in the current set of 6 are equally likely.
- Within a group: scripts not yet seen in the current set of 4 are equally likely.
- Warning: the counter value is tracked probabilistically (perfects and fevers included).
- 1P and 2P have the same order of normal formations (excluding bubbles). If the other side is ahead, its order makes the next formation certain.

**2. Reproducing the random numbers (seed; default)**
- Formation random numbers are just read in order from a 256-byte table in the BIOS ($C04200). This table is the same in every Neo Geo BIOS.
- At round start, two values are read from another random read position ($10B924, 0-255) to set the positions for formations and warnings ($016B2A).
- So the round's formation order and warning contents are **one of 256 possibilities**.
- All 256 are reproduced, and those that disagree with the formations seen are eliminated.
  - About 35 remain after the 1st formation, a few after the 2nd-3rd, and usually one after the 3rd-6th.
  - From then on, the next formation and the order of later normal formations are certain.
  - When warnings come is also certain, from the record of perfects and fevers.
- If all hypotheses are eliminated (disagree with observations), it switches automatically to method 1.

## Checking the results

| Data | Predictions | Direction right | Actual in candidates | Certain and right | Mean number of candidates |
|---|---|---|---|---|---|
| MAME (AI vs CPU, 10 minutes) | 143 | 143 | 143 | 128 | — |
| past records (no random rewriting, 7 files), seed | 4150 | 4150 | 4150 | 3170 | about 2.2 |
| same records, rules | 4150 | 4150 | 4150 | 428 | about 8.3 |
| records with rewritten random numbers (ml/cr, ml/rt, 11 files), seed | 11129 | 11129 | 10587 | 3633 | — |
| same records, rules | 11129 | 11129 | 11129 | 1313 | — |

- Records sometimes start midway through a round (files are split every 10 minutes). In that case prediction starts from the beginning of the next round.
- All seed predictions that were not "in candidates" (misses) are from the `ml/cr` records. Those were made with Lua's `CONFIG.randomize = true` (for collecting records, rewrites the random position after the round starts).
- In normal games without rewriting there were no misses.
- When using `CONFIG.randomize`, add `--no-seq` or expect occasional misses.

## Display in the agent

```
[seq] 2P #6: 14/1[P]  (predicted: sure hit)
[seq]    next 2P: dir=0 warn=100% [32:50% 34:50%] (seed hyps=2)
[seq] 2P #7: 36/0[WP]  (predicted: in candidates 50%)
[seq]    next 2P: dir=1 warn=0% [7:100%] (seed hyps=1)  later: [3, 31, 13, 10, 20]
```

- **`14/1[P]`**: script 14, direction 1 appeared. Marks:
  - W = came with a warning
  - F = during fever
  - P = the previous formation was a perfect
- **`next`**: prediction of the next formation.
  - dir = direction
  - warn = probability of a warning
  - `[script:probability ...]` = candidates (special bubble formations are shown as 32-35)
  - hyps = number of remaining random hypotheses
- **`later`**: when the hypotheses are narrowed to one, the order of later normal formations (excluding bubbles).
- In the demo, practice menu and practice 1P (`--perfect-demo` / `--perfect-menu` / `--practice-1p`), formations are spawned by writing, so prediction stops automatically. `--no-seq` also stops it.

## Using it from a program

```python
from tss_formation_seq import SeqTracker
tr = SeqTracker()
tr.update(ram)                 # every frame (64KB RAM)
p = tr.predict(side=1)         # 2P's next: {"dir", "warn", "cands": [(script, probability), ...], "mode", "hyps"}
tr.forecast(side=1, depth=6)   # if narrowed to one, the later normal formations
```

- The same object is also in `PerfectPlayer.seq`.
- Intended uses include moving ahead to the plan's waiting position once the next formation is certain (not yet built in).

## Checking with records

```bash
python3 tss_formation_seq.py rec/*.tssrec          # show prediction and actual for each formation
python3 tss_formation_seq.py -q --rules rec/*.tssrec   # rules-only method, summary only
```
