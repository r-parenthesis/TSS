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
coin** (the later of 40 and the frame the plan has the coin released). For Yan, Griffon and de Kesbey, the time the
attack comes down to the height (Y) of the star coin at that frame is aimed.

Whether it reached is judged by the extra attack **after its hit detection appears** (right after it appears, it has
no hit detection while it makes its entry move; see "Hit detection of extra attacks" below).

In this document, "up" is the direction the player moves on an up input (the larger Y, the higher).

There is no simulator look-ahead (one takes several to over ten ms, too long together with the other processing).
Everything is decided by reading a little RAM every frame.

`tss_p2_agent.py` uses it by default (`--rom` is not needed).

| Option | Meaning |
|---|---|
| `--no-charge-ex` | do not use it |
| `--no-orb-over-charge` | keep charging even when an orb comes on our own field (by default the orb comes first; see "Our own orb comes first" below) |
| `--no-charge-room` | also while charging, prefer widening the gap to objects over staying away from the edges (see "Staying away from the edges while charging" below) |
| `--no-charge-quit` | keep charging even when every move is predicted to lose life (see "Stop charging and shoot when nothing else avoids damage" below) |
| `--charge-config FILE` | another settings file (default `perfect/charge_ex.json`) |

## How charging works (game)

- Gauge `$10D088`, its max `$10D08A` (`$1000` per level; the max is at most `$3000`).
- Pressing A fires a shot and resets the gauge to 0. While A is held, the gauge rises at a per-character rate
  (table at P ROM `$00E536`) up to level 1, and by `$40` per frame beyond it.
- Releasing at level 2 fires the level-1 charged shot plus extra attacks (the max drops by `$1000`).
- With the max at `$3000`, holding on reaches level 3 64 frames after level 2 (level 3 is a boss attack or more extra
  attacks). With the max below `$3000`, level 2 can be held.

## Hit detection of extra attacks

An extra attack object (`+$7B` = 12) first makes an "entry move" without hit detection for a while, and then its hit
detection appears. In the simulator, the object's `+$40` (stage of the motion), `+$34` and `+$96` were watched every
frame (L = 12).

- Arthur, Yan, Griffon, Ria, Nanjamonja, de Kesbey, Sprites and Memory Queen move for about 30 frames after appearing
  (Yan, Griffon, Ria, Nanjamonja and de Kesbey rise from the lower part of the opponent's field to the top edge, Y
  `$A800`), stop for about 20 frames (`+$96` = 0), and then their hit detection appears. Yan, Griffon and de Kesbey then
  come down.
- For Mackey & Pentel, Tinker & Rinker, Dark Ran and Mevius, the length of the entry move varies (54-177 frames).
- `+$34` is 0 during the entry move and becomes 1 when it ends. `+$96` can be 1 during the entry move too, so it alone
  does not mean the hit detection is on. So an extra attack with **both `+$96` and `+$34` nonzero** is taken as one with
  hit detection (`EX_HIT` in `tss_charge.py`).

Frames from release until the hit detection appears (all characters, 73 positions, L = 8, 14, 20, 12 times each):

| Character | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Until the hit detection appears (median) | 104 | 60 | 60 | 60 | 60 | 80 | 60 | 64 | 60 | 99 | 104 | 60 |
| Range | 67-177 | 60 | 60 | 60 | 60 | 54-176 | 60 | 64 | 60 | 92-155 | 73-160 | 60 |

The previous version took the time the attack passed the aimed position during its entry move (without hit detection)
as "reached", so the frames to reach (`land`) were shorter than they really are, and the attacks reached late. For
example, in the bubble formations of the 2026-12-14 record (2P Yan), the hit detection appeared 59-63 frames after the
release, and the attack came down to the star coin's height 100-115 frames after the release, +139 to +155 into the
formation (the aim was +40 to +49; the opponent took the coin at +56 to +69).

### Speed after the hit detection appears (speed correction value `$10D22C`)

The speed (acceleration) of the motion after the hit detection appears depends on own base speed L and own side's
**speed correction value** `$10D22C`. `$10D22C` goes up and down between 0 and 24 with perfects and as time passes
(the opponent's side is `$10C22C`). In the simulator, Yan's acceleration coming down (Y, X) was as follows (roughly set
by L + 0.75 × `$10D22C`).

| `$10D22C` | 0 | 8 | 16 | 24 |
|---|---|---|---|---|
| L = 8 | -3, +4 | -4, +6 | -5, +7 | -7, +10 |
| L = 14 | -4, +6 | -5, +7 | -7, +10 | -9, +13 |
| L = 20 | -5, +7 | -6, +9 | -8, +12 | -12, +18 |

From `$10D22C` 0 to 24, the frames to reach became about 10-25 frames shorter for every character (Dark Ran 99/149 ->
75). The time until the hit detection appears (the entry move) does not change. With the previous measurement
(`$10D22C` kept at 0), Yan reached 11-16 frames early in a MAME match. So `land` is measured at `$10D22C` = 0 and 24
(`land_P`), and interpolated linearly with the value at the time of the decision (at the positions measured at 0, 12
and 24, it was nearly linear). When the opponent's formation starts, it is redone with the value at that time.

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
appears = 0, the coin goes as follows (when the zako carrying it is not shot; measured in the simulator; the same for
every speed 8-20, script 32-35 and direction 0/1).

| Frame | 0 | 40 | 49 | 80 | 120 |
|---|---|---|---|---|---|
| Coin | appears carried (points face) | turns to the star face | released (can be taken) | points face | star face |

While carried, it cannot be taken even with the opponent's player over it. The plans shoot the carrying zako, so the
coin is released at 21-48 (measured by running the plans in the simulator). So:

- **Aimed frame**: the later of 40 (the star face) and the frame the plan has the coin released (the 4th item of
  `where`; 40-48)
- **Position to reach**: the position at the aimed frame on the plan's player path (per speed, direction and opponent's
  character; for 36-39, the plans of 32-35 when the script has none of its own)
- **Yan, Griffon and de Kesbey**: after the hit detection appears, the time the attack comes within `$400` of the star
  coin's Y at the aimed frame (the 5th item of `where`; `$8270`-`$9788`) is aimed (all three come down from the top
  edge)
- **If that is not possible**: reaching it by 79 (the star face ends) is enough

The bubble formations come after a warning. At the **warning start** (the frame `$10C50A` becomes 3), `$10C509`
(script), `$10C50B` (speed) and `$10C50C` (direction) already hold the next formation (matching the formation that
really started in all 29 cases in the records). So the decision is made at the warning start (`"cue": "warning"`).

- From the warning start until the formation starts (`$10C50A` leaves 2): 121, 121, 121, 122, 123, 135, 138, 140, 154
  frames in the records. In the simulator with the opponent idle it was 121-122, **unchanged with own extra attack on the
  opponent's field**. The start is expected at the warning start + 121 (`predict` of `warning_to_start`).
- Release time = expected start + aimed frame - frames to reach + `adjust`. For every character, the frames to reach
  are longer than the aimed frame (the hit detection takes long to appear), so the release comes before the formation
  starts.
- If the release time is after the expected start, the agent waits to see the real start and redoes the release time
  (so a later start can still be matched).
- If level 2 + frames to reach is too long, and charging from the warning start cannot reach by 79 - 4, nothing is sent.

### Charging before the warning (`pre_warning`)

Counting until the hit detection appears, the frames to reach are about 100, and no character can be in time when
charging from the warning start. So `charge_ex.json` has `"pre_warning": {"enabled": true}` (the current setting).
With a list of own character numbers in `"chars"`, only those characters use it (`null`: all).

When the warning counter (`$10C250`) was 0, a warning came 20-40 frames after the field was cleared in 30 of 32 cases in
the records. Characters that cannot be in time when charging from the warning start estimate the warning start from the
zako left and begin charging before the warning.

- The estimate uses `warning_after_n` (from when the opponent's formation has finished spawning and n zako are left
  until the warning starts; 10%, 50%, 90% of 43 warnings in 4 records). A warning waits for the field to be cleared, so
  it differs from `start_after_n` of normal formations (the previous version used `start_after_n`, and the estimate was
  off). After 0 are left, that time is subtracted.

  | n zako left | 0 | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
  |---|---|---|---|---|---|---|---|---|---|---|---|---|---|
  | 10% | 20 | 27 | 27 | 29 | 38 | 38 | 47 | 47 | 56 | 47 | 47 | 56 | 86 |
  | 50% | 20 | 29 | 38 | 41 | 47 | 53 | 64 | 65 | 110 | 106 | 56 | 83 | 148 |
  | 90% | 29 | 60 | 73 | 88 | 78 | 94 | 97 | 105 | 225 | 186 | 220 | 204 | 198 |

- The table is used made non-decreasing in n (the maximum from the smaller n), so that the spread of an n with few
  samples does not give an earlier start estimate with more zako left (e.g. the 50% for 10 left is 110, not 56).
- **The estimate is shifted for this match's opponent**. Once the opponent's formation has finished spawning with the
  warning counter at 0, the estimate (50%) is kept every frame, whether charging or not, and when the formation after
  the warning starts, the median difference from the real start is recorded. The median of the recent 8 is added to the
  estimate (`WARN_BIAS_N`). `[agent] charge attacks: ...` at the end of a match lists those differences
  (`the opponent's warnings vs the estimate`).
  - The opponent in the MAME matches (1.3.0 Memory Queen) clears the field slower than the opponents in the records,
    and the start after a warning was 40-90 frames later than the estimate in the median (3 matches, 144 warnings).
    From the warning to the start also varied, 121-233 frames (median +13) (learning this within a match did not make
    it more accurate, so it stays 121).
  - Applied to the warnings in the records (42) and in the MAME matches (144), the share in the window (the time from
    the charge start to the start is within what can be released on time, or late but still reaching within the window;
    all characters, opponent 3 and 12, speeds 14 and 18, directions 0 and 1) was:

    | Estimate | Records (level 2 held up to 60 / 120 frames) | MAME matches (60 / 120) |
    |---|---|---|
    | The table as is (the previous version) | 73% / 77% | 35% / 55% |
    | The non-decreasing table | 74% / 80% | 44% / 57% |
    | The non-decreasing table + this match's offset (current) | 73% / 81% | 63% / 73% |

- Charging starts when the 50% value of the estimate (+ 121 from the warning to the start) is at most the middle of the
  range in which the shot can be released on time (from reaching level 2 exactly at the release time to the end of what
  level 2 can be held) (item 3 of "How the timing is decided" below).
- The script is not known yet, so the median frames to reach over the bubble formations 32-35 is used; when the warning
  starts, the release time is redone for its script.
- Only about 1/3 of the warnings bring a bubble formation, and it could not be told from the RAM before the warning. If it
  is not a bubble formation, the shot is released as soon as level 2 is reached (an aimless charged shot; while charging,
  normal shots and perfect plans are not used).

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

   Charging starts when the 50% value of the time until the start, for n zako left, is at most the middle of
   "frames to level 2 + frames to reach - aimed frame" and "that + frames level 2 can be held"
   (so that an earlier or later start than expected throws it off less). The previous version used the 90% value, and
   the attack was late when the start was early (this became noticeable as the frames to reach got longer).
4. **When the opponent's formation starts** (the frame the direction `$10C50C` has changed and `$10C50A` is neither 2
   nor 3; with a warning, the direction changes at the warning start), the release time is redone.
   - Release time = start + aimed frame - frames to reach + `adjust`
   - If that has passed, release as soon as level 2 is reached.
   - If not charging, start charging now if the attack can still reach by the last frame of the window.
   - If the formation that started is not the aimed one, release at level 1 and stop before level 2 (no extra attack).
     At level 2, release right away (if a warning starts while charging for formation 12 and a bubble formation comes,
     release for the bubble formation). The same when a warning does not bring a bubble formation.
5. **When too early, release at level 1 and charge again** (2026-12-14): 4 frames before level 2 (gauge `$1F00` or more),
   the agent checks whether reaching level 2 now would mean releasing before the release time (level 3 comes with the max
   full; otherwise it cannot wait that long). Without a release time yet, the middle (50%) of the start estimate is used.
   - Releasing at level 1 (gauge below `$2000`) fires no extra attack and does not lower the gauge max (checked in the
     simulator). So if it would be more than 3 frames (`AIM_TOL`) early, the shot is released at level 1 and charged again.
   - Charging again delays level 2. It is done only when the attack still reaches by the last frame of the window, or the
     delay is less than 4 times the earliness (an early attack tends to arrive before the opponent's formation starts, so
     earliness weighs more than delay).
   - The previous version released before level 3 when the warning came later than estimated (too early) and then charged
     and released again after the warning (3 times in the three 2026-12-14 records). It also released at level 2 about 7
     times when the warning did not bring a bubble formation.

While charging, perfect plans are not used (a running plan is stopped, and no plan starts for own formations that start
meanwhile; no new plan starts when charging is likely to start within 120 frames).
Movement comes from the normal movement (dodging danger); only A is kept pressed. If the charge is lost (e.g. stun), it
stops.

### Our own orb comes first (`ORB_FIRST`, 2026-12-24)

While charging, no plan can start and no shot can be fired. In the play test on 12/24 (`20261224_011843`, frame 9531, formation 25), the agent was
charging in case the opponent got a bubble formation, so it did not start the plan of the orb formation and the orb escaped. Now, from when we know
that our own formation brings an orb (start of the warning) until the orb is destroyed or escapes, the agent does not charge.

- A planned charge is dropped.
- If it is already charging and not at level 2 yet, it releases and stops (no extra attack, and the gauge maximum does not drop).
- If it is already at level 2, it waits for the aimed time until our formation starts, and releases then.
- During a fever it charges as before.

### Staying away from the edges while charging (`CHARGE_SAFE`, `--no-charge-room`, 2026-12-26)

No shot can be fired while charging, so approaching zako cannot be shot away, and in a corner the exits are easily closed.
In round 10 of the test play of 2026-12-26 23:07 (`20261226_232922`, frame 79575), the agent went into the bottom-left corner while charging for
formation 12, was surrounded by the 4 zako of its own formation 12, and used a bomb.

- **Cause**: among moves that are not hit within 24 frames, the normal movement compares the gap to objects (up to 6 dots) before the room to the
  edges (up to 16 dots). In frame 79535 it chose down (gap 12 dots, 0 dots to the bottom edge) over right (gap 4 dots, 25 dots from the edges after
  24 frames). The corner gets closed later than 24 frames ahead, so the lookahead could not see it. When it could, there was no exit left.
- **What changed**: only while charging (holding A), the gap that is compared first is capped at 3 dots. Moves without contact in the lookahead (the
  gap always stays above 3 dots) count as equal, and the one that stays away from the edges is chosen. The number of lookaheads is the same, so it
  takes no extra time.
- Nothing changes while not charging. With `--no-charge-room`, the previous ranking is also used while charging.

**Tests** (simulator; not yet checked in real play in MAME; previous / new version)

| Test | Hits | Bombs | Other |
|---|---|---|---|
| This scene (3 runs each from 8 frames, 79440 to 79540; 24 runs) | 0 / 0 | 24 / 1 | with both, the charged shot for formation 12 was at level 2 and on time in all 24 runs |
| 22 scenes of earlier test plays with a bomb or a hit x 4 runs | 0 / 1 | 17 / 15 | |
| 72 scenes in the middle of a round x 3 runs | 0 / 0 | 1 / 1 | perfects 257 / 250, attacks sent 4478 / 4693, 1P K.O.s 149 / 151 |
| 71 formations with an orb for 2P x 3 runs | 0 / 0 | 3 / 3 | orbs destroyed 186 / 186, escaped 13 / 18, 1P K.O.s 118 / 125 |
| 24 matches each at the real pace (3,000 frames) | 0 / 0 | 1 / 1 | perfects 87 / 87, attacks sent 1671 / 1660, boss attacks 34 / 34, mean reply time 0.34 / 0.33 ms |

- The one bomb of the new version in this scene is from a run that starts after the exit to the right had closed (frame 79540).
- The one hit in the earlier scenes happened while not charging and has nothing to do with this change: a plan started while an attack falling from
  right above was being shot down, the firing paused for 2 frames, and the attack was not destroyed in time. With the previous version it also
  happens, once in 24 runs of that scene (fixed on 2026-12-26: "Preventing hits at the start of a plan" in
  `perfect/README_dodge.md`).
- Replays of records (`20261226_230728` and `20261226_232922`, 40,476 frames): with `--no-charge-room`, all replies are the same as those of the
  previous version. By default, 229 replies differ, and all 21 places where they start to differ are while charging.

### Stop charging and shoot when nothing else avoids damage (`CHARGE_QUIT`, `--no-charge-quit`, 2026-12-28)

- **Why**: in round 15 of the test play on 2026-12-28 (frame 46935 of `20261228_195838`), the agent went into the bottom-right corner while
  charging for an orb, was surrounded by zako and used a bomb. As long as it kept charging, there was no way out from about 30 frames before.
  Releasing A and shooting would have avoided it even right before the bomb. Until then, "stop charging and shoot" was never compared while charging.
- **How**: in normal play, while charging, only when every move, including the ones that turn once, is predicted to lose life within 24 frames
  (`QUIT_LOOK`), the look-ahead also tries "release A for 2 frames, then move while shooting".
  - If a move then loses no life, charging stops and that move is taken. No charge is started for the next 24 frames (`QUIT_FRAMES`).
  - If there is none, it keeps charging as before (the condition for using a bomb is also the same).
- It works for every kind of charge (formation 12, our boss's attack, orbs, reverse attacks). At level 2, the release sends the extra attacks.
- It is shown as `[charge-quit] f...: every move loses life within 24 frames while charging ...`. `charge quits` in the final summary is the count.
- **Trade-off**: one charge shot is lost. In an orb formation, the orb may escape.

**Tests** (simulator; not yet confirmed in real play on MAME; previous / new version)

| Test | Hits | Bombs | Other |
|---|---|---|---|
| The scene above (5 starts from 25 to 200 frames before the bomb x 8 variations, 40 runs) | 0 / 0 | 25 / 0 | attacks sent 261 / 317, orbs destroyed 28 / 12, escaped 1 / 17 |
| The bomb of 12/27 (frame 116313 of `20261227_220526`; also 40 runs) | 0 / 0 | 4 / 0 | attacks sent 130 / 121 |
| Other scenes (1,405 runs) | 4 / 4 | 176 / 176 | charging stopped 21 times; orbs destroyed and escaped are the same, perfects 856 / 857, attacks sent 22139 / 22157, K.O.s of 1P 708 / 705 |
| Matches at real speed (3,000 frames), 24 each | 0 / 0 | 0 / 0 | charging was never stopped (the differences are variation between matches); perfects 88 / 85, attacks sent 1664 / 1621, mean reply time 0.39 / 0.39 ms |

- Of the 28 orbs the previous version destroyed in the first scene, 25 broke within 60 frames after the bomb it used to escape.
- Checking only from 16 or 12 frames before the damage (to keep charging longer) left 6 to 7 bombs in the first scene; charging again after
  12 frames left 5.
- Replays of records (18 records, 496,079 frames): with `--no-charge-quit`, all replies were the same as the previous version's, and the
  Japanese and English versions gave the same replies. Charging stopped in 4 places, 2 of which are the two bomb scenes above.
- It does not help when surrounded while not charging (round 13 of the same day, frame 23414).

## Charging for our own boss's attack (`tss_boss_charge.py`, 2026-12-25)

This is separate from the charge above. It makes level-2 charged extra attacks reach the opponent's player **while the boss we sent is attacking**
on the opponent's field. In the test play of 12/25 (3 records), 1P was hit 2.1 times per minute while 2P's boss was out, and 0.7 times per minute
while it was not.

**How the timing is decided**

- When a boss appears, the game picks one action list from the ROM and then follows it exactly (`docs/boss_attacks.md`, chapter 6). The list is
  known 56 frames after sending the boss, and the actions start at frame 97. The bosses in the records moved exactly like this.
- The release is timed so that the extra attacks arrive when the bullets etc. of the attack become dangerous. The travel time comes from the table
  above (`land`).
- With free hands, it starts charging before the list is known. If the attack turns out to be out of reach, it stops before level 2.
  If level 3 comes near before the list is known, it releases at level 2. In that case, the code that watches the shot afterwards used to fail:
  the log showed `ERROR` and the result was not recorded (the shot itself was fired). Fixed on 2026-12-26.
- If the opponent staggers the boss, the attack comes earlier. The timing is checked again every frame, and a level-2 charge is released at once.
- If our boss is returned, it stops before level 2 (the gauge maximum does not drop).

**The flames of Realy Till (timed exactly)**

- In the flames attack of Realy Till's boss (stage 12), the boss reaches the position where it starts the flames (the edge of the field) in frame 32
  and makes flames from frame 36. The release is timed so that **the first extra attack falls to the height of the opponent's player in frame 32**.
- The fall time comes from a formula, not from the `land` table (63 frames + a time proportional to the square root of the distance; within 2 frames
  of the simulator). The opponent keeps moving after the release, so its height is taken as halfway between the current height and `$6400`.
- If waiting for a shot of the plan would make us more than 4 frames late, the plan is stopped.
- The timing can be missed when the opponent staggers the boss (the attack starts at once), when the opponent moves far up or down after the release,
  when an orb or a fever keeps us busy, or when formation 12 comes first.
- The height at which an extra attack stops is random, so sometimes all 3 stop above the opponent and never come down to it.

**Priority of level-2 charges**

1. The charge for the opponent's formation 12
2. The charge for our own boss's attack (this section)
3. Others (the charge for bubble formations)

- If it is time to start charging for formation 12 while we charge for the boss, that charge gets our gauge as it is. If formation 12 comes next and a
  shot would leave less gauge maximum than formation 12 needs (`$2000`), we do not charge for the boss.
- If we learn of the boss's attack while charging for a bubble formation, that gauge is taken over. If it is too early, it is released and charged again.
- An orb on our own field still comes before every charge.

**When it is not used**

- When the attacks cannot arrive before the end of the boss's attack. One third of Realy Till's bosses ram right after appearing, which is out of
  reach (level 2 takes 143 frames with Realy Till and 167 with Memory).
- When an orb comes on our own field, during a fever, while shooting the opponent's boss, or while the charge for formation 12 is acting.

**Conflicts with a plan**

- If there is time to wait for the last shot of the plan, it waits. If not, it stops the plan and charges (it gives up one perfect).
- `--boss-charge-plan-first` never stops a plan. It then fires much less often.

| Option | Meaning |
|---|---|
| `--no-boss-charge` | do not use it (the behavior before this feature) |
| `--boss-charge-plan-first` | on a conflict with a plan, keep the plan and give up the charge |
| `--no-boss-charge-early` | do not start before the action list is known |
| `--no-boss-charge-exact` | time the flames of Realy Till like the other attacks |
| `--boss-charge-fever` | also use it during our own fever (more shots are timed, but the total number of attacks drops) |

The log lines start with `[boss-charge]`. At the end of a match, `[agent] boss charge: {...}` gives the counts (`fired`: shots, `in_attack`: shots
that arrived during the attack, `reach`: frames from the start of the attack until they arrived, `exact`: how far the flames of Realy Till were from the time we aimed at, `taken`: charges
for bubble formations taken over or restarted, `given`: charges handed to formation 12).

**Tests (simulator; Realy Till, Memory and Yan; not checked in MAME)**

Agent against agent (1P is the version before this feature; 32 runs of 2.5 minutes, 80 minutes per row):

| 2P side | shots / boss attacks | arrived during the attack | extra attacks from charges per min | all attacks per min | perfects | hits | bombs | orbs destroyed / escaped |
|---|---|---|---|---|---|---|---|---|
| before | - | - | 4.1 | 109.5 | 515 | 0 | 7 | 87 / 11 |
| charge first (default) | 52 / 143 | 37 | 5.8 | 108.8 | 507 | 0 | 7 | 82 / 12 |
| plan first (`--boss-charge-plan-first`) | 26 / 153 | 20 | 4.8 | 105.4 | 510 | 0 | 7 | 84 / 12 |

- The total number of attacks did not increase (-0.7 ± 3.1 per minute). What increased is the extra attacks that overlap with the boss's attack.
- The most common reasons for no shot: a fever, shooting the opponent's boss or another charge kept us busy (40 times), and Realy Till's ram was
  out of reach (22 times).
- All 11 shots that arrived after the attack were cases where the opponent staggered the boss and the attack came earlier.
- The 1P agent was not hit in these matches either, so it is not known whether the opponent gets hit more often.

**Tests: the flames of Realy Till and the priority (simulator; not checked in MAME)**

69 scenes in which Realy Till (2P) sent a boss were cut from the records of 12/25. The boss was made to always use the flames, and the recorded human
input played the opponent. "Error" is the time at which the extra attacks fall to the opponent's height minus the frame aimed at (32), as if they did
not stop on the way. "Shots" include those timed to the opponent's formations.

| The opponent cannot stagger the boss | flames | shots | error within 4 | error within 10 | median size of the error |
|---|---|---|---|---|---|
| previous version | 42 | 24 | 2 | 7 | 17.5 |
| this version | 41 | 24 | 7 | 13 | 8.5 |

- Most of the 17 flames without a shot were during a fever or an orb.
- With staggers (the normal rules), the opponent staggered the boss in 18 of 42 flames. The attack then starts too soon to be matched.
- In 69 scenes where every formation of the opponent was made formation 12, 56 shots were timed to it without the boss charge, and 57 with it.
- With `--boss-charge-fever`, 18 shots were within 10 frames, but the total number of attacks dropped by about 9%.
- In 20 normal matches (50 minutes; Realy Till, Memory and Yan), compared with the previous version: all attacks 108.7 -> 109.3 per minute (within the
  noise), hits 0 -> 0, bombs 4 -> 6.

## Tinker & Linker: destroy reverse attacks below the bottom edge with the charge shot (`tss_reverse_shot.py`, rewritten 2026-12-26)

This works only when our character is Tinker & Linker (character 6). An extra attack that appears beyond the top or bottom edge of our field is
the straight type, which needs **half the travel frames (double speed)** (`docs/06_tinker_linker.md`, chapter 5). So we hit a reverse attack with
a level-1 charge shot (which goes in one of 8 directions) after it passes the bottom edge of our field (Y = `$5000`) and before it disappears
(Y = `$3800`), and send a fast extra attack. Level 1 does not lower the gauge maximum.

**No look-ahead is used.** All movements of reverse attacks (parabola, diagonal, vertical drop) are formulas, so we compute when a reverse attack
crosses the bottom edge and the X there, and only check when and where the box of the charge shot meets it.

- **Not aimed at**: reverse attacks that disappear beyond the side of the screen (X ≥ `$E800`) before the bottom edge, that disappear before the
  charge shot hits, or that are on the opponent's side and cannot be destroyed. We do not charge for them either.
- **When it charges**: only if the charge (57 frames) can be ready in time for a reverse attack and our hands are free: no shots of the plan are
  left, the next shot is at least 64 frames away, there are no zako, we wait for the chain to take the zako that are left, or the perfect of the
  formation is already lost. If nothing is left to aim at meanwhile, it goes back to normal shooting at once.
- **When it moves**: outside a plan, it goes to the bottom row. From there, sideways and downward diagonal shots also reach below the edge.
- **When it releases**: if a release now first hits below the bottom edge in some direction, it releases there. It does not release in a direction
  that hits above the edge first.
- **When it discards**: just before level 2, before the next shot of the plan, or when nothing is left to aim at. During a plan, it releases in a
  direction without zako.
- **Check to keep the perfect**: assuming the zako move on at their current speed, it estimates whether the charge shot, or the normal shot
  fired when A is pressed, would hit them (a rough estimate).

**Priority**: our own orb, the charges for formation 12 and others, the charge for our boss's attack, and the moves for a boss attack come first.
When one of them releases a charge shot, a direction that hits a reverse attack below the edge, or else one without zako, is chosen as well.

`--no-reverse-shot` turns it off. The log lines start with `[reverse-shot]`. At the end of a match, `[agent] reverse shot: {...}` gives the counts
(`reverses`: reverse attacks that came, `below`: those that crossed the bottom edge, `aimed`: aimed shots, `fast` / `slow`: extra attacks sent by
destroying reverse attacks beyond the top or bottom edge / inside our field, normal shots included, `dumped`: discarded charges, `ms_sum`: total
time used).

**Tests** (simulator. 2P is Tinker & Linker, 1P is Realy Till. The same 24 cases (12 starts x 2 random seeds), 6000 frames each)

| Per minute | off | on | difference (± standard error) |
|---|---|---|---|
| fast extra attacks | 0.4 | 1.2 | +0.8 ± 0.2 |
| all extra attacks sent by destroying reverse attacks | 9.7 | 10.2 | +0.5 ± 1.1 |
| all attacks sent | 98.4 | 96.6 | −1.7 ± 4.0 |

- The difference in perfects was −0.2 ± 0.3 per minute. 2P was never hit in either case, and used 8 bombs (off) and 5 bombs (on).
- Of 365 reverse attacks that crossed the bottom edge, 30 aimed shots could be fired. Most of the others came when the charge could not be ready in
  time, between the shots of a plan, during another charge, or while shooting the opponent's boss.
- This part uses 0.02 ms per frame on average (0.15 ms in the previous version with look-aheads) and 10 ms at most (41 ms before).
- A version that charged whenever our hands were free spent much time charging and fired fewer normal shots, so it is not used.
- Not tested in MAME.

## Settings (perfect/charge_ex.json)

```json
"targets": {
  "12": {
    "aim": {"8": 321, "9": 284, ..., "20": 131},
    "where": {"8/0": {"1": ["7b50,81f0", 465], ...}, ...}
  },
  "32": {
    "cue": "warning",
    "where": {"8/0": {"1": ["5c30,7700", 79, "6000,7800", 43, "94e8"], ...}, ...}
  },
  "36": {"same_as": 32},
  "38": {"same_as": 34, "where": {"12/0": {...}, "12/1": {...}}},
  ...
},
"warning_to_start": {"predict": 121},
"start_after_n": {"0": [21, 23, 43], "1": [27, 34, 60], ...},
"warning_after_n": {"0": [20, 20, 29], "1": [27, 29, 60], ...},
"pre_warning": {"enabled": true, "chars": null},
"land_L": [8, 14, 20],
"land_P": [0, 24],
"chars": {
  "3": {"name": "ヤン / Yan", "rate": 104, "reach": "y", "adjust": 0,
        "land": {"5000,6800": [[148, 138, 131], [...]], "5000,6800|8800": [[130, 121, 115], [...]], ...}},
  ...
}
```

| Item | Meaning |
|---|---|
| `targets.<formation>.aim` | aimed frame per speed (the frame the zako appear = 0) |
| `targets.<formation>.where` | "speed/direction" -> opponent's character -> [position to reach `"X,Y"` (hex), last frame to reach it (formation 12: the frame the 4th zako disappears; bubble formations: 79), (bubble formations only) the position `land` was measured at (rounded to `$800`), the aimed frame, the star coin's Y at that frame (hex)] |
| `targets.<formation>.cue` | `"warning"`: decided at the warning start (bubble formations). Without it, decided from the zako left on the opponent's field |
| `targets.<formation>.same_as` | the same as that formation (a `where` here replaces only those entries; 36-39 -> 32-35) |
| `pre_warning.enabled` | `true` to start charging before the warning (the current setting is `true`) |
| `pre_warning.chars` | list of own character numbers that start charging before the warning (`null`: all) |
| `warning_after_n` | with the warning counter at 0, frames from n zako left until the warning starts (10%, 50%, 90%) |
| `warning_to_start.predict` | expected frames from the warning start until the bubble formation starts (121) |
| `start_after_n` | frames from n zako left until the next formation starts (10%, 50%, 90%) |
| `chars.<number>.rate` | gauge gain per frame up to level 1 (the P ROM table value) |
| `land_L` / `land_P` | the base speeds L (8, 14, 20) and own side's speed correction values `$10D22C` (0, 24) `land` was measured at |
| `chars.<number>.land` | position `"X,Y"` -> frames from release until the extra attack, with its hit detection on, reaches it (per `$10D22C` = 0, 24, the values for base speed L = 8, 14, 20; linear in between). For the bubble formations of `"reach": "y"` characters, `"X,Y|coin Y"` (rounded to `$400`) -> until it comes to that height |
| `chars.<number>.reach` | `"y"`: judge whether the attack reached the aimed position by Y (the height in the field) only (Yan, Griffon, de Kesbey) |
| `chars.<number>.adjust` | **per-character adjustment** (frames). Positive releases later (reaches later), negative earlier |
| `level` | charge level (2) |

Character numbers are 0-12 (0 Load Ran, 1 Mackey & Pentel, 2 Arthur, 3 Yan, 4 Griffon, 5 Ria, 6 Tinker & Rinker,
7 Nanjamonja, 8 de Kesbey, 9 Sprites, 10 Dark Ran, 11 Mevius, 12 Memory Queen).
Load Ran has the same extra attack as Dark Ran, so its values are used (`same_as`).

### How land was measured

In the simulator, with the opponent's player put at the position, the frames from release until the extra attack
**with its hit detection on** (both `+$96` and `+$34` nonzero) came within `$1000` of the opponent's player both
vertically and horizontally were measured 12 times, with different random states and own player positions (the 40
positions of formation 12 and the 33 of the bubble formations; L = 8, 14, 20, `$10D22C` = 0, 24. Measured again on
2026-12-14 watching the hit detection).

For some characters, the extra attack's motion uses random numbers, and the frames to reach change a lot even at the
same position. So `land` holds the value that, when the release is timed for it, gets the most samples between the
aimed frame and the last frame of the window (the shortest window that uses the position; the smaller value on ties).
With that value, the share reaching within the window (of 12 samples; averaged over positions and L) is:

| Character | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Formation 12 (`$10D22C` = 0) | 96% | 94% | 100% | 100% | 97% | 100% | 94% | 100% | 100% | 100% | 98% | 100% |
| Formation 12 (`$10D22C` = 24) | 99% | 94% | 100% | 100% | 97% | 100% | 98% | 100% | 100% | 100% | 99% | 100% |
| Bubble formations (window from the aimed frame to 75; `$10D22C` = 0) | 70% | 95% | 100% | 100% | 71% | 97% | 92% | 98% | 94% | 90% | 86% | 85% |
| Bubble formations (`$10D22C` = 24) | 76% | 95% | 100% | 100% | 74% | 100% | 93% | 98% | 100% | 91% | 85% | 97% |

For **Yan, Griffon and de Kesbey** (`"reach": "y"`), the extra attack moves far sideways by random numbers, so whether
it reached the aimed position is judged by Y (the height in the field) only (within `$1000` of the opponent's player's
Y). For the bubble formations, the time until it comes within `$400` of the star coin's Y (rounded to `$400`) was
measured (the `land` key is `"X,Y|coin Y"`). For all three, the frames to reach were the same regardless of the random
state and own player position. The log after a release (`reached the plan position ... (Y only)`,
`reached the star coin height`) is judged the same way.

To add another formation to `targets`, measure its aimed frame, position and the frame matching the 4th zako's
disappearance, and measure `land` at those positions.

## Log

Formation 12 (from a MAME match; character 3):

```
[charge] f3375: the opponent's next formation is 12/1 (speed 18): aim to reach (67b0,8820) at +144 into it (by +207 at the latest; land 112, adjust +0, charge 105); start charging about 134 (11..193) frames before it starts
[charge] f3467: start charging (character 3, gauge max 0x2bc0): 8 zako left on the opponent's field, its next formation 12 likely starts in 64..271 frames (median 132; ok 11..193, aim 134)
[charge] f3572: the opponent's formation 12/1 (speed 15) started 101 frames after charging began: release at +70
[charge] f3643: release at level 2 (gauge 0x2bc0), on time; +70 into the opponent's formation 12
[charge] f3783: the extra attack reached the plan position (6920,8e60) (Y only) 90 frames after the release, +160 into the opponent's formation 12 (aim +171, -11; out of the window up to +253); came near the opponent's player: 132 frames after the release, +202 (X 0x7b10, Y 0x6700)
```

Bubble formation (from the simulator; character 3; charging before the warning):

```
[charge] f1: the opponent's warning counter is 0: if a warning brings a bubble formation (direction 0, speed 14), aim to reach about (star coin height Y 8c18) at +40 into it (land 116, charge 105); start charging about 212 (147..241) frames before it starts (it starts about 121 frames after the warning)
[charge] f88: start charging (character 3, gauge max 0x3000) before the opponent's warning: 4 zako left on the opponent's field; if a bubble formation comes, it likely starts in 159..199 frames (median 168; ok 147..241, aim 212; +0 from this match's warnings)
[charge] f180: the opponent's warning started: its next formation is 34/0 (speed 14), likely starting at +121: release the charge at +45 (aim +40, (star coin height Y 8c18), land 116)
[charge] f225: release at level 2 (gauge 0x2840), on time; the opponent's formation 34 likely starts at +76
[charge] f356: the extra attack reached the star coin height (Y 8c18) 116 frames after the release, +40 into the opponent's formation 34 (aim +40, +0; in the window up to +79); came near the opponent's player: 131 frames after the release, +55 (X 0x7c60, Y 0x72f0)
```

- `reached the plan position ... (aim +40, +0; in the window up to +79)`, `reached the star coin height ...`: the
  difference between when the extra attack with its hit detection on reached the plan position (the star coin's
  height) and the aimed frame (positive = late), and whether it reached by the last frame of the window (from 3 frames
  before the aim counts as in the window, `AIM_TOL`, since the coin height is judged within `$400` and is entered a little
  early). A guide for
  setting `adjust`.
- `came near the opponent's player`: when it came near the opponent's player (for reference).
- Extra attacks that were already on the opponent's field before the release (sent earlier, or sent back) are not watched (the previous version sometimes watched them and logged "reached 1 frame after the release").
- When it cannot be in time, `too late to charge (...): skip` is logged and nothing is sent.
- `release at level 1 (...) without an extra attack and charge again: level 2 now would be too early (...)`: too early, so the shot was released at level 1 and charged again. `release at level 1 (...) without an extra attack: the opponent's formation N is not a target`: not a target formation, so the shot was released at level 1 and charging stopped (`recharge` and `cancelled` in the tally at the end of a match).
- At the end of a match, `[agent] charge attacks: {...}, reaching the plan position vs aim (frames): ..., in the window
  N/M` shows the counts and the list of differences.

## Tests

Results after `land` was measured again on 2026-12-14 watching the hit detection (speed correction value `$10D22C` =
0, 24), and the way charging starts (the 50% value) and `warning_after_n` were added. In the simulator, after its
formation has finished spawning, the opponent moves right under the lowest zako and shoots (clearing at about the speed
in the records; against an opponent that clears slowly, the start comes later than expected, and the shot is released
too early more often). `$10D22C` was set to 0 or 24 at the beginning of each test.

### Simulator (formation 12)

The opponent got a previous formation (5, 18), and RAM was rewritten so that the next normal formation is 12 and the
game starts formation 12 by itself (when formation 12 starts, the opponent's player is put at the plan position). All
characters, L = 8, 14, 20, speeds 12, 16, 20, gauge max `$3000`.

| How charging starts | `$10D22C` | Within the window | Out |
|---|---|---|---|
| 50% value (current) | 0 | 206/216 (95%) | early 7 (-2 to -13), late 3 (Mackey & Pentel at speed 20 after previous formation 18, +114 to +129) |
| 50% value (current) | 24 | 213/216 (99%) | early 2 (-3, -1), not reached 1 |
| 90% value (the previous way) | 0 | 192/216 (89%) | late 24 (+63 to +156; mostly speed 20) |

### Simulator (bubble formations)

The opponent got formation 5 with the warning counter set to 0, so a warning came when it was cleared. At the warning
start, the script (32-35) and the speed were rewritten (not the direction). All characters, L = 14, speeds 8, 14, 20,
gauge max `$3000`, using `pre_warning` (in the test, the warning always brings a bubble formation). From the end of
spawning to the warning, 88-92 frames; from the warning to the start, always 121 frames. Counts are of 12. "At most 3
frames early" is 1-3 frames before the aim (for Yan, Griffon and de Kesbey, it is the time the attack came within
`$400` of the coin's height, so it is nearly on the aim).

| Character | 1 | 2 | 3 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Within the window (`$10D22C` = 0) | 12 | 12 | 8 | 7 | 10 | 11 | 11 | 8 | 10 | 10 | 2 | 10 |
| At most 3 frames early (0) | 0 | 0 | 4 | 5 | 0 | 1 | 0 | 4 | 0 | 0 | 0 | 0 |
| Other outs (0) | 0 | 0 | 0 | 0 | 2 not reached | 0 | 1 late | 0 | 2 early | 2 early | 4 early, 6 before the start | 1 early, 1 late |
| Within the window (`$10D22C` = 24) | 12 | 7 | 5 | 8 | 8 | 8 | 9 | 8 | 9 | 12 | 4 | 12 |
| At most 3 frames early (24) | 0 | 5 | 5 | 4 | 1 | 3 | 2 | 4 | 1 | 0 | 0 | 0 |
| Other outs (24) | 0 | 0 | 2 early | 0 | 2 late, 1 not reached | 1 early | 1 late | 0 | 2 early | 0 | 1 early, 7 before the start | 0 |

In total, the attack reached between 3 frames before the aim and the end of the window in 125/144 at `$10D22C` = 0 and
127/144 at 24.

- Difference from the aim: Yan, Griffon and de Kesbey -5 to +3 frames (mostly within ±2). Mackey & Pentel +3 to +21
  (the random spread of the frames to reach is large, and `land` is the value that lands in the window most often, so
  it tends to be late).
- For Mevius, at many positions the frames to reach split in two (about 85 and about 135) depending on whether the
  extra attack passes near the opponent's player, and many early ones (including ones reaching before the formation
  starts) remain.
- The previous version (not watching the hit detection, charging from the warning start) was mostly late, or not sent
  because it could not be in time.

### Simulator (charging again when too early)

Compared with the previous version (070345d), with an opponent that clears slowly (it moves left and right while
shooting; the start tends to be later than estimated) and one that clears fast (the same as the tests above).
`$10D22C` = 0. Counts are arrivals between 3 frames before the aim and the end of the window.

| Test | Previous version | Current version |
|---|---|---|
| Formation 12, slow clearing (216) | 144 (released before level 3: 73) | 196 (charged again 72, released before level 3: 9) |
| Formation 12, fast clearing (216) | 206 | 210 (charged again 5) |
| Bubble formations, slow clearing (144) | 35 (early 30, late 2, not sent / not reached 77) | 99 (early 19, late 15, not sent / not reached 11, charged again 98) |
| Bubble formations, fast clearing (144) | 125 | 125 (charged again 0) |

### MAME (match)

1P 1.3.0 Memory Queen, 2P Yan (2026-12-14).

- In the match before the speed correction value was added (`land` measured only at `$10D22C` = 0), Yan reached 11-16
  frames early (`$10D22C` moved between 0 and 24). So `land_P` was added.
- Round 1 of the match after adding the speed correction value (1P won, DEATH K.O., in-game 1010 s; the version before
  learning this match's offset):
  - Formation 12 (8 times): -3, -2, -2, -2, 0, +4, +11, +26 from the aim. All reached between 3 frames before the aim and
    the end of the window.
  - Bubble formations (11 times): 7 were -5 to -1 (the time it came within `$400` of the coin height, so nearly on the
    aim). In 4, the warning came later than estimated and the shot was released before level 3, reaching 31-72 frames
    early.
  - 19 charges started before a warning did not get a bubble formation (released as soon as level 2 was reached).
    Plans for own formations starting while charging were not used 22 times, but the number of perfects per second was
    the same as in the earlier match without `pre_warning` (0.037 / 0.031).
- After that, the estimate is shifted for this match's opponent ("Charging before the warning" above).
