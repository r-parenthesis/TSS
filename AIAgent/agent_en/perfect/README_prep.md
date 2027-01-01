# Moving ahead to the next formation's waiting position, and decoy (--prep / --decoy)

## What it does

**--prep (move ahead to the waiting position)**
- Predicts the next formation (script, direction) with `tss_formation_seq.py`.
- The next formation's speed is $x212 + $x228 (+3 during fever, max 20). The value at the moment of choosing matched the value one frame before 98% of the time.
- If there is a plan for that formation, the player moves, while not running a plan, to the player position at the plan's start (`px`, `py` in the library).
  - Only candidates with a predicted probability of 50% or more are used.
  - If there is no plan for that speed, the position of a plan at a nearby speed is used.
- On frames where the game has already chosen the next formation but it has not started (state 2), the chosen formation itself is the target.
- The avoidance processing is used as is. Under equal safety conditions, the direction toward the goal is preferred over the size of the gap.
  - `--prep-gap DOTS` changes that threshold gap (default 6 dots).
  - While charging a shot it is 3 dots, and staying away from the edges comes first ("Staying away from the edges while charging" in `README_charge.md`).
- With `--prep-hold-fire`, firing stops once at the waiting position, only when there are no zako on your field.
  - This is because plans were made in the state "no shots out at the start".
  - In tests, however, the perfect rate actually dropped.

**--decoy (decoy; used with --prep)**
- Sent attacks aim at the player position at the time they appear and do not chase afterwards.
  - X is the player X plus a random offset (±Hit count x 4 dots), Y is the player height.
  - Attacks appear each time a zako is destroyed in the opponent's chain.
- So while the opponent's (1P) chain continues (30 frames after $C50F increases), the player stays 48 dots to the side of the waiting position.
  - This is only while zako of the current formation remain on your field.
  - When the chain stops or the current formation's zako are gone, the player heads to the waiting position.
- From when the current formation's zako are gone until the next formation starts there are usually only 21-23 frames. The decoy can only be used while the current formation remains.

## Bugs fixed at the same time (enabled by default)

1. **In actual matches, plans did not start for 70% of formations**
   - Previously, "the state where the script position becomes the script start + 2" was taken as the start of a formation.
   - Scripts with initial wait 0 (70% of all) also spawn the first group within the loading frame, so this state is never seen.
   - In the records, 397 of 556 starts were missed. It does not happen in the demo (which spawns formations by writing), so it went unnoticed.
   - Now "the frame where state 2 (next formation chosen) ended" is the start.
   - If the first group is not out yet, that state is plan frame 0; if it is already out, plan frame 1.
2. **The previous formation's perfect bonus was counted as success of the next formation**
   - The bonus is added when the next formation is chosen and can overlap the plan start ("bonus at t=1").
   - The first 5 frames are no longer counted.
3. **Plans for special bubble formations 36-39**
   - They use the same scripts as 32-35, so the plans for 32-35 are now used.

## Tests in MAME (AI vs CPU, 2400 seconds each, 3 settings at once)

| Setting | Plans started | Perfects | Rate |
|---|---|---|---|
| --prep --decoy | 662 | 251 | 37.9% |
| --prep | 588 | 242 | 41.2% |
| neither (default) | 592 | 261 | 44.1% |

These are totals over 4 tests. The settings differed between tests.
- Tests 1 and 2: with `--prep-hold-fire`, plan abort judgement at 40 dots
- Test 3: no stopping of fire, plan abort judgement at 40 dots
- Test 4: no stopping of fire, plan abort judgement `--danger-path`

**Findings**

- **Moving ahead to the waiting position did not raise the perfect rate.**
  - With --prep, the share of starts with the player within 8 dots of the waiting position rose to about 30% (2-5% without).
  - Starts within 8 dots succeed 50-60% of the time.
  - Overall, though, the rate was the same as or slightly lower than without.
- **Most failures (about half of plans) were plans abandoned because a sent attack approached (danger).**
  - The attack kinds were 10-12.
  - Staying still at the waiting position makes attacks aimed there more likely.
  - Wherever the player is at plan start, the plan has its own approach, so the start position seems to matter little.
- **The decoy did not reduce plans abandoned for attacks.**
  - The aim offset of attacks reaches nearly ±100 dots with high Hit counts; a 48-dot decoy seems insufficient.
  - Attacks actually appear only at some points of the opponent's chain.
  - The time to return before the next formation starts is also short.
- `--danger-path` (abandon only when an attack actually approaches) did not reduce abandons much either.

**So --prep, --decoy and --danger-path are not used by default.**
The fixes for bugs 1-3 above are enabled by default.

## Ideas for the future

- Do the decoy with lookahead of the game's routines (`tss_sim.GameSim`).
  - Look ahead the attacks from the opponent's chain and where they land, and choose a position that does not lead them to the waiting position.
- Combine with "dodge attacks and return to the plan" (the earlier proposal).
  - If the plan can dodge and return instead of being abandoned for attacks, the disadvantage of waiting at the waiting position disappears.
- `--prep` has settings not yet explored.
  - Head to the waiting position only after the current formation's zako are gone (fire as usual until then).
  - Move around near the waiting position.
