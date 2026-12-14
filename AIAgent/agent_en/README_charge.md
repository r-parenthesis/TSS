# Extra attacks with a charged shot (tss_charge.py)

When the opponent (1P) is about to get a formation whose perfect takes long or has a high contact risk,
the agent keeps A pressed to charge, releases it at level 2, and sends extra attacks (2026-12-14).

Now it aims at the opponent's **formation 12** and the **bubble formations 32-39**.

The first 4 zako of formation 12 stop once at the bottom of the screen,
then start moving again toward the opponent's player. **At the frame the 4th of them starts moving again**, the extra
attack should reach the position where the opponent's player is at that frame in the perfect plan. If that is not
possible, reaching it before the 4th zako, moving again, disappears is enough, and the attack is sent to reach as early
as possible in that window.

The plans for the bubble formations assume taking the star coin that comes with the formation. The extra attack should
reach the position where the opponent's player is in the perfect plan at **the first frame the opponent can take the
coin** (49).

There is no simulator look-ahead (one takes several to over ten ms, too long together with the other processing).
Everything is decided by reading a little RAM every frame.

`tss_p2_agent.py` uses it by default (`--rom` is not needed).

| Option | Meaning |
|---|---|
| `--no-charge-ex` | do not use it |
| `--charge-config FILE` | another settings file (default `perfect/charge_ex.json`) |

## How charging works (game)

- Gauge `$10D088`, its max `$10D08A` (`$1000` per level; the max is at most `$3000`).
- Pressing A fires a shot and resets the gauge to 0. While A is held, the gauge rises at a per-character rate
  (table at P ROM `$00E536`) up to level 1, and by `$40` per frame beyond it.
- Releasing at level 2 fires the level-1 charged shot plus extra attacks (the max drops by `$1000`).
- With the max at `$3000`, holding on reaches level 3 64 frames after level 2 (level 3 is a boss attack or more extra
  attacks). With the max below `$3000`, level 2 can be held.

## The aimed frame (formation 12)

The frame the 4th zako starts moving again (`aim`), with the frame the zako appear = 0. Measured in the simulator
(changing the direction and the player position changed it by at most 1 frame).

| Speed | 8 | 9 | 10 | 11 | 12 | 13 | 14 | 15 | 16 | 17 | 18 | 19 | 20 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 4th zako moves again | 321 | 284 | 257 | 233 | 213 | 197 | 184 | 171 | 160 | 150 | 144 | 135 | 131 |
| 4th zako disappears (examples) | 461-491 | 410-436 | 369-394 | 344-345 | 306-315 | 284-292 | 264-271 | 246-253 | 229-236 | 215-222 | 211-212 | 199 | 192 |

- **Position to reach**: the position, at the frame the 4th zako moves again, on the player path (`tss_plan_paths.json`)
  of the first plan the library (`tss_perfect_lib.json`) uses for the opponent's character (per speed, direction and
  opponent's character).
- **Frame the 4th zako disappears**: the 4th zako goes straight toward where the opponent's player is when it starts
  moving, so it was measured with the opponent's player at that position.

## The aimed frame (bubble formations 32-39)

In formations 32-35 (36-39 are the same scripts), a star coin comes with the formation. With the frame the formation
appears = 0, the coin goes as follows (measured in the simulator; the same for every speed 8-20, script 32-35 and
direction 0/1).

| Frame | 0 | 40 | 49 | 80 | 120 |
|---|---|---|---|---|---|
| Coin | appears carried (points face) | turns to the star face | released (can be taken) | points face | star face |

While carried (up to 48), it cannot be taken even with the opponent's player over it (checked in the simulator by
changing the frame the player is put over it; the earliest take is 49). So:

- **Aimed frame**: 49 (`aim`; the same for every speed)
- **Position to reach**: the position at frame 49 on the plan's player path (per speed, direction and opponent's
  character; for 36-39, the plans of 32-35 when the script has none of its own)
- **If that is not possible**: reaching it by 79 (the star face ends) is enough

The bubble formations come after a warning. At the **warning start** (the frame `$10C50A` becomes 3), `$10C509`
(script), `$10C50B` (speed) and `$10C50C` (direction) already hold the next formation (matching the formation that
really started in all 29 cases in the records). So the decision is made at the warning start (`"cue": "warning"`).

- From the warning start until the formation starts (`$10C50A` leaves 2): 121, 121, 121, 122, 123, 135, 138, 140, 154
  frames in the records. In the simulator with the opponent idle it was 121-122, **unchanged with own extra attack on the
  opponent's field**. The start is expected at the warning start + 121 (`predict` of `warning_to_start`).
- Release time = expected start + 49 - frames to reach + `adjust`. Characters whose attack takes longer than 49 frames
  to reach release before the formation starts.
- If the release time is after the expected start, the agent waits to see the real start and redoes the release time
  (so a later start can still be matched).
- If level 2 + frames to reach is too long, and charging from the warning start cannot reach by 79 - 4, nothing is sent.

### Charging before the warning (`pre_warning`; not used now)

When the warning counter (`$10C250`) was 0, a warning came 20-40 frames after the field was cleared in 30 of 32 cases in
the records. With `"pre_warning": {"enabled": true}` in `charge_ex.json`, characters that cannot be in time when charging
from the warning start estimate the warning start from the zako left (`start_after_n`; after 0 are left, minus that
time) and begin charging before the warning.

- The script is not known yet, so the median frames to reach over the bubble formations 32-35 is used; when the warning
  starts, the release time is redone for its script.
- Only about 1/3 of the warnings bring a bubble formation, and it could not be told from the RAM before the warning. If it
  is not a bubble formation, the shot is released as soon as level 2 is reached (an aimless charged shot; while charging,
  normal shots and perfect plans are not used). So the default is `false` (not used).

## How the timing is decided

1. **The opponent's next formation**: the game keeps the order used to choose formations in RAM.
   - Group order: `$10C530`- (next position `$10C508`)
   - Script order per group: `$10C560`- (4 each)
   - Number used per group: `$10C550`-

   Read during the opponent's formation (`$10C50A` 0 or 1), they give the next normal formation. In the records, the
   script and direction were always right when no warning came. The direction alternates per formation; the speed is
   `$10C212` + `$10C228` (+3 in a fever, up to 20). When the warning counter (`$10C250`) is 0, a warning may come, so
   the decision is made at the warning start (if no warning comes, when the formation starts).
2. **Time until the next formation starts**: after the opponent's formation has finished spawning (`$10C50A` = 1),
   estimated from the number n of zako left on the opponent's field (`start_after_n`; 10%, 50%, 90% in the records).

   | n zako left | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 8 | 10 | 12 |
   |---|---|---|---|---|---|---|---|---|---|---|
   | 10% | 21 | 27 | 31 | 33 | 36 | 36 | 43 | 64 | 74 | 121 |
   | 50% | 23 | 34 | 42 | 52 | 61 | 86 | 82 | 132 | 139 | 204 |
   | 90% | 43 | 60 | 77 | 97 | 175 | 192 | 217 | 271 | 273 | 335 |

3. **Start charging** so that the aimed frame falls in the time the shot can be released at level 2:
   - Gauge max full (`$3000`): up to 60 frames after reaching level 2 (`HOLD_FULL`; level 3 after 64 frames)
   - Not full: wait at level 2 up to 120 frames (`HOLD_EXTRA`; no normal shots while charging)

   Charging starts when the 90% value of the time until the start, for n zako left, is at most
   "frames to level 2 + frames level 2 can be held + frames to reach - aimed frame"
   (starting earlier tends to release before the formation starts).
4. **When the opponent's formation starts** (the frame the direction `$10C50C` has changed and `$10C50A` is neither 2
   nor 3; with a warning, the direction changes at the warning start), the release time is redone.
   - Release time = start + aimed frame - frames to reach + `adjust`
   - If that has passed, release as soon as level 2 is reached.
   - If not charging, start charging now if the attack can still reach by the last frame of the window.
   - If the formation that started is not the aimed one, release as soon as level 2 is reached (if a warning starts
     while charging for formation 12 and a bubble formation comes, release for the bubble formation).

While charging, perfect plans are not used (a running plan is stopped, and no plan starts for own formations that start
meanwhile; no new plan starts when charging is likely to start within 120 frames).
Movement comes from the normal movement (dodging danger); only A is kept pressed. If the charge is lost (e.g. stun), it
stops.

## Settings (perfect/charge_ex.json)

```json
"targets": {
  "12": {
    "aim": {"8": 321, "9": 284, ..., "20": 131},
    "where": {"8/0": {"1": ["7b50,81f0", 465], ...}, ...}
  },
  "32": {
    "cue": "warning",
    "aim": {"8": 49, ..., "20": 49},
    "where": {"8/0": {"1": ["5c30,7700", 79, "6000,7800"], ...}, ...}
  },
  "36": {"same_as": 32},
  "38": {"same_as": 34, "where": {"12/0": {...}, "12/1": {...}}},
  ...
},
"warning_to_start": {"predict": 121},
"start_after_n": {"0": [21, 23, 43], "1": [27, 34, 60], ...},
"chars": {
  "3": {"name": "ヤン / Yan", "rate": 104, "adjust": 0, "land": {"5000,86b0": [113, 108, 104], ...}},
  ...
}
```

| Item | Meaning |
|---|---|
| `targets.<formation>.aim` | aimed frame per speed (the frame the zako appear = 0) |
| `targets.<formation>.where` | "speed/direction" -> opponent's character -> [position to reach `"X,Y"` (hex), last frame to reach it (formation 12: the frame the 4th zako disappears; bubble formations: 79), (bubble formations only) the position `land` was measured at (rounded to `$800`)] |
| `targets.<formation>.cue` | `"warning"`: decided at the warning start (bubble formations). Without it, decided from the zako left on the opponent's field |
| `targets.<formation>.same_as` | the same as that formation (a `where` here replaces only those entries; 36-39 -> 32-35) |
| `pre_warning.enabled` | `true` to start charging before the warning (default `false`) |
| `warning_to_start.predict` | expected frames from the warning start until the bubble formation starts (121) |
| `start_after_n` | frames from n zako left until the next formation starts (10%, 50%, 90%) |
| `chars.<number>.rate` | gauge gain per frame up to level 1 (the P ROM table value) |
| `chars.<number>.land` | position `"X,Y"` -> frames from release until the attack reaches it (base speed L = 8, 14, 20; linear in between) |
| `chars.<number>.reach` | `"y"`: judge whether the attack reached the aimed position by Y (the height in the field) only (Yan, Griffon, de Kesbey) |
| `chars.<number>.adjust` | **per-character adjustment** (frames). Positive releases later (reaches later), negative earlier |
| `level` | charge level (2) |

Character numbers are 0-12 (0 Load Ran, 1 Mackey & Pentel, 2 Arthur, 3 Yan, 4 Griffon, 5 Ria, 6 Tinker & Rinker,
7 Nanjamonja, 8 de Kesbey, 9 Sprites, 10 Dark Ran, 11 Mevius, 12 Memory Queen).
Load Ran has the same extra attack as Dark Ran, so its values are used (`same_as`).

### How land was measured

In the simulator, with the opponent's player put at the position, the frames from release until the extra attack came
within `$1000` of the opponent's player both vertically and horizontally were measured 12 times, with different random
states and own player positions.

For some characters, the extra attack's motion uses random numbers, and the frames to reach change a lot even at the same
position. For example, Yan's horizontal speed is random: if it passes near the opponent's player it reaches in about 30
frames; otherwise it goes to the edge, comes back, and reaches in about 106 frames. So `land` holds the value that, when
the release is timed for it, gets the most samples between the aimed frame and the 4th zako's disappearance (the shortest
window that uses the position; the smaller value on ties). With that value, the share reaching within the window (of 12
samples; averaged over positions and L) is:

| Character | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Share within the window | 100% | 94% | 95% | 94% | 92% | 100% | 93% | 74% | 100% | 100% | 100% | 100% |

The bubble formation positions (25 positions rounded to `$800`) were measured the same way. The window is from the
aimed frame 49 to 79 - 4 = 75 (26 frames). With that value, the share reaching within the window (of 12 samples;
averaged over positions and L) is:

| Character | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Share within the window (bubble formations) | 91% | 96% | 84% | 78% | 64% | 97% | 80% | 67% | 83% | 98% | 99% | 75% |

For **Yan, Griffon and de Kesbey** (`"reach": "y"`), the extra attack moves far sideways by random numbers, so whether
it reached the aimed position is judged by Y (the height in the field) only (within `$1000` of the opponent's player's
Y). `land` was measured again that way (then, at most positions, the frames to reach were the same regardless of the random
state and own player position; de Kesbey's sometimes does not reach positions high on the screen). The log after a release (`reached the plan position ... (Y only)`) is judged the same way.

To add another formation to `targets`, measure its aimed frame, position and the frame matching the 4th zako's
disappearance, and measure `land` at those positions.

## Log

Formation 12 (from a MAME match):

```
[charge] f18735: start charging (character 3, gauge max 0x3000): 0 zako left on the opponent's field, its next formation 12 likely starts in 21..43 frames (ok -60..56)
[charge] f18962: the extra attack reached the plan position (7050,8820) 34 frames after the release, +143 into the opponent's formation 12 (aim +131, +12; in the window up to +192); came near the opponent's player: 36 frames after the release, +145 (X 0x6e20, Y 0x7c90)
```

Bubble formation (from the simulator; character 11):

```
[charge] f317: the opponent's warning started: its next formation is 34/0 (speed 14), likely starting at +121: aim to reach (75e0,7970) at +49 into it (by +75 at the latest; land 43, adjust +0, charge 117); start charging at +8, release at +127
[charge] f325: start charging (character 11, gauge max 0x3000): release at +119 (the opponent's formation 34 likely starts at +113)
[charge] f438: the opponent's formation 34/0 (speed 14) started 113 frames after charging began: release at +6
[charge] f444: release at level 2 (gauge 0x20c0), on time; +6 into the opponent's formation 34
[charge] f495: the extra attack reached the plan position (75e0,7970) 51 frames after the release, +57 into the opponent's formation 34 (aim +49, +8; in the window up to +79); came near the opponent's player: 51 frames after the release, +57 (X 0x75e0, Y 0x7970)
```

- `reached the plan position ... (aim +49, +8; in the window up to +79)`: the difference between when the attack
  reached the plan position and the aimed frame (positive = late), and whether it reached by the last frame of the
  window. A guide for setting `adjust`.
- `came near the opponent's player`: when it came near the opponent's player (for reference).
- When it cannot be in time, `too late to charge (...): skip` is logged and nothing is sent.
- At the end of a match, `[agent] charge attacks: {...}, reaching the plan position vs aim (frames): ..., in the window
  N/M` shows the counts and the list of differences.

## Tests

### Simulator (formation 12)

The opponent got a previous formation (5, 18, 26), and RAM was rewritten so that the next normal formation is 12 and the
game starts formation 12 by itself (the opponent shoots while moving left and right; when formation 12 starts, the
opponent's player is put at the plan position). All characters, L = 8, 14, 20, speeds 8, 12, 16, 20.

| Gauge max | Within the window | Out |
|---|---|---|
| `$3000` | 395/432 | late 30, early 7 |
| `$2000` | 137/144 | 7 |

Speed 20 was the worst (77%). `update()` took 3.6 µs on average, 47 µs at most.

After Yan, Griffon and de Kesbey were changed to Y only (L = 8, 14, 20, speeds 12, 16, 20, previous formations 5, 18):
54/54 within the window.

### Simulator (bubble formations)

The opponent got formation 5 with the warning counter set to 0, so a warning came when it was cleared. At the warning
start, the script (32-35) and the speed were rewritten (not the direction; rewriting it delayed the start a lot). All
characters, L = 14, speeds 8, 14, 20, gauge max `$3000`. Every start was 121 frames after the warning start.

Yan, Griffon and de Kesbey are judged by Y only. In the test, the opponent's player was put at the plan position from
the warning start.

| Character | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Within the window | 0 | 0 | 9 | 7 | 0 | 0 | 2 | 10 | 11 | 0 | 12 | 0 |
| Out | 0 | 0 | 3 | 4 | 0 | 1 | 2 | 2 | 1 | 0 | 0 | 0 |
| Not sent (cannot be in time) | 12 | 12 | 0 | 1 | 12 | 11 | 8 | 0 | 0 | 12 | 0 | 12 |

- Charging from the warning start is in time only when frames to level 2 + frames to reach is at most 196. At positions
  that take long to reach (the aimed positions are mostly in the upper part of the screen), many characters cannot be
  in time.
- Yan, Griffon and de Kesbey were -2 to +2 frames off the aim (the outs are 1-2 frames early).
- Nanjamonja's outs (+85, +118) are its extra attack taking the long way by random numbers.
- Sprites reaches level 2 a little late even when charging right at the warning start, and reaches at +16 to +26
  (within the window).

The same test with `"pre_warning": {"enabled": true}` (in the test, the warning always brings a bubble formation):

| Character | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Within the window | 8 | 3 | 9 | 7 | 4 | 12 | 2 | 10 | 12 | 4 | 12 | 11 |
| Out | 4 | 9 | 3 | 4 | 4 | 0 | 6 | 2 | 0 | 8 | 0 | 1 |
| Not sent / not measured | 0 | 0 | 0 | 1 | 4 | 0 | 4 | 0 | 0 | 0 | 0 | 0 |

- Many characters that could not be in time now reach within the window. The outs are early (Dark Ran -4 to -1) or late
  (Arthur +25 to +53, Ria +22 to +56). Ria's 4 cases could not be measured because of how the test is made (the arrival
  was recorded before the formation started).

### MAME (match)

(1P 1.3.0 Memory Queen, 2P Yan. The match results will be written when it ends)
