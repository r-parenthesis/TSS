# Changes from commit 0c5171a to the current version

Base: 0c5171a ("count hits correctly, starting at the start of each round").
Applies to both `agent_jp` and `agent_en`; only the comment language differs.

Each item names the command-line option that turns it off or changes it. With no options, everything is on.

---

## 1. Plans (perfects) — `tss_perfect_play.py`

### 1.1 Returning to the plan after a dodge (commit 52bb725)
- After a dodge, the agent predicts whether going straight back to the plan would be hit or come too close. If waiting in place is better, it waits.
- `_verify_dodges` also tries waits, and checks the whole dodge window.
- `SHIFT_AFTER` and `DODGE_TAIL` are longer.

### 1.2 In-game time cap (`LOGIC_CAP`)
- The in-game time ($10BB0A) stops at 59999 (999.98 s) and never increases after that.
- Plans used to freeze at that point, because plan time stopped advancing.
- After the cap, the frames counted since the cap are added (`PerfectPlayer._logic`).
- The agent's own elapsed time (`logic_t`) also advances by 1 per frame at the cap.

### 1.3 Reaper check while a plan runs (`DEATH_RUN`, `--no-death-run`)
- Every 4 frames (`DEATH_RUN_EVERY`), the agent predicts whether a reaper reaches the player along the rest of the plan's path.
- If it comes within a 4-dot gap (`DEATH_RUN_MARGIN`) within 45 frames (`DEATH_RUN_SOON`), the agent gives up the perfect and returns to normal play.
- New stat: `death_aborts`.

## 2. Normal play — `tss_p2_agent.py`

### 2.1 Safe spots and clearing incomplete formations (commit 52bb725)
- `safe_spot`: moves to a safer place when no attack hits soon (`SAFE_SPOT`, off by default).
- `track_formation` finds incomplete formations: the plan was given up, or the chain stopped with zako left. The agent shoots the remaining zako before going to the next waiting position (`CLEAR`, `--no-clear`).

### 2.2 Clearing only when it is safe (`clear_goal`)
- The agent looks ahead at moving straight to the shooting position and staying there.
- It does not go if the gap is too small:
  - to attacks: 10 dots (`CLEAR_ATT`)
  - to zako: 6 dots (`CLEAR_ZAKO`)
- It does not chase zako closer than 16 dots (`CLEAR_NEAR`); the dodge logic handles those.
- It tries at most 3 candidates (`CLEAR_TRIES`) and rechecks every 6 frames (`CLEAR_EVERY`).

### 2.3 Choosing the escape direction from reapers (`DEATH_ESCAPE`, `--no-death-escape`)
- For each candidate move, the agent assumes it stays in place afterwards and predicts when a reaper would reach it. Later is better.
- It looks up to 180 frames ahead (`DEATH_ESC_LOOK`) and groups the arrival times in steps of 15 frames (`DEATH_ESC_STEP`).
- It also compares the room to the edges, up to `DEATH_ROOM` = 32 dots.

### 2.4 Arrival time cap (`DEATH_ESC_CAP` = 60, `--death-esc-cap`)
- An arrival time of 60 frames or more counts the same everywhere.
- Without the cap, the corner farthest from the reaper always looked best, and the agent fled into corners.

### 2.5 Two-stage lookahead (`DEATH_ESC_TWO`, `--no-death-esc-two`)
- If a reaper would arrive before the cap after the first-stage move, the candidate's value becomes the best arrival time over continuing in each of 8 directions.
- This avoids moves into places with no way out.

### 2.6 Moving to the reaper's turning-circle center (`DEATH_CENTER`, `--no-death-center`)
- A reaper can only turn so much per frame, so it can never reach the center or inside of its turning circle (confirmed in the simulator).
- The radius is about 61 dots at the initial speed, and about 27 dots at maximum speed.
- The agent adds a candidate move: head for the center of the nearest reaper's current turning circle (the circle that turns toward the player's side), then stay there. This candidate is compared by lookahead like the others.

### 2.7 Keeping on toward the center (`CENTER_HOLD` = 40, `--center-hold 0` turns it off)
- Once chosen, the agent keeps heading for that center until it arrives, for at most 40 frames.
- It only switches if another candidate gets hit later. Re-choosing every frame made it jitter in place and get caught.

### 2.8 Bombing reapers early
- `DEATH_BOMB` = 12 (`--death-bomb-frames`): if a reaper reaches the player within 12 frames whatever the move, the agent bombs without waiting for a real-hit prediction.
- A bomb destroys the reaper about 17 frames after it is pressed, and pressing at least 2 frames before contact prevents the hit.
- `DEATH_BOMB_CHOSEN` (`--no-death-bomb-chosen`): the agent also bombs when the chosen move's first-stage arrival is within 12 frames.

### 2.9 Lure positions with a reaper present (`DEATH_LURE_IN` = 24 dots, `--death-lure-in`)
- The lure position and the away-from-the-falling-column position are kept 24 dots inside the edges, because corners leave no room to escape.

### 2.10 Avoiding corners without bombs (`NOBOMB_CORNER` = 32 dots, `--nobomb-corner`)
- With no bombs, the agent prefers positions after the move that are farther from corners, even when no reaper is present.
- The corner distance is the larger of the distance to the nearest side edge and the distance to the nearest top or bottom edge. Being along one edge is not a corner.

### 2.11 Counting stiffness and stun as hits (`HIT_STATES_REAL`, `--no-stun-hit`)
- At low life (life 4, for example), touching a zako does not reduce life. Instead the player enters knock-back stiffness ($105940 = 5) and then stun (6).
- If the lookahead enters these states, the agent counts it as a hit even without life loss.

### 2.12 Bombs during stiffness and stun (`STUN_BOMB`, `--no-stun-bomb`)
- If B is held at the moment stiffness or stun ends, a bomb comes out.
- Every 4 frames, the agent looks 120 frames ahead at two options: mashing only, and mashing with B mixed in on every other frame.
- It mixes B in only when mashing alone gets hit, and B prevents the hit or delays it by 60 frames or more.

### 2.13 Invincibility after stun (`INV_DEATH`, `--no-inv-death`)
- For about 64 frames (about 1 s) after stun ends, neither reapers nor zako hit the player.
- The remaining time is player +$7C (**$10597C**, word). It drops by 1 per game logic run, and is $FFFF when unused.
- The reaper arrival prediction (`death_arrival`) does not count overlaps during this time as hits.
- This affects escape, early bombs, the turning-circle center, the two-stage lookahead, and the reaper check during plans.

### 2.14 New stats
- At the end, the stats also report:
  - stun bombs
  - early reaper bombs
  - two-stage escapes
  - moves toward the reaper's center, and center holds

## 3. Lookahead (simulator)

### 3.1 Recording the player state (`tss_sim.py`, `tss_fastsim.py`, `fastsim_src/_tss_fastsim.c`)
- Each lookahead frame record (`last_boxes`) now has `"pstate"`, the 2P player state at $105940. Item 2.11 uses it.
- `_tss_fastsim.c` changed, so fastsim must be rebuilt.

### 3.2 Coin X fix on the 1P side (`tss_side.py`)
- On the 1P side, the coin object (slot $1F00) had its +$64 shifted as if it were an X coordinate.
- +$64 is actually an animation table index. Shifting it made the lookahead stop on animation frames, so later hits were not seen.
- Now only the coin's X (+$02) is shifted (`COIN_SLOT`, `COIN_X`).

---

## Test results (2P = this version, 1P = v1.2.1, 5 rounds)

| Test | Changes added at that point | 2P result | Notes |
|---|---|---|---|
| fdeath4 | 2.11, 2.12 | 3-2 | Losses came from late bombs |
| fbomb1 | 2.8 (DEATH_BOMB) | 4-1 | |
| flure1 | 2.9 | 3-2 | |
| fcap1 | 2.4 | 2-1 | Partial run |
| fcenter1 | 2.5, 2.6 | 4-1 | Loss from jitter plus no early bomb |
| fhold1 | 2.7, DEATH_BOMB_CHOSEN | 0-2 | Stopped early; 2.13 not included |

**What both fhold1 losses had in common**
1. With a reaper present, the agent skipped the plan (formations 12/0 and 18/0).
2. It went to shoot the remaining zako of the now-incomplete formation.
3. It touched a zako and was knocked back. Bombs cannot be used during stiffness.
4. The reaper caught it while it was still stiff, with 2-3 bombs left.

**The invincibility change (2.13) has not been tested in matches yet.**
