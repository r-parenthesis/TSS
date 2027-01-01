# Using formation perfect plans in the agent, and watching them on the practice ROM

## Files (all in the same folder; perfect/ is inside that folder)

| File | Role |
|---|---|
| `tss_p2_agent.lua` | MAME side (controls 2P with the AI; `CONFIG.perfect_demo` added) |
| `tss_p2_agent.py` | Python side (the agent itself; `--perfect`, `--perfect-demo`, etc. added) |
| `tss_perfect_play.py` | New. Runs plans in the actual game |
| `tss_perfect.py` | Plan search and controllers (used by `tss_perfect_play.py`) |
| `tss_sim.py` / `tss_record.py` | Same as before (lookahead, recording) |
| `perfect/tss_perfect_lib.json` | Plan library (formation x direction -> plans) |

`tss_perfect.py` needs unicorn (`pip install unicorn`) (same as the `--rom` lookahead).

## 1. Watching on the practice ROM (demo)

Python spawns "formations that have plans" on the 2P side in order (by rewriting RAM), and moves and fires as planned.

1. In the CONFIG of `tss_p2_agent.lua`, set `perfect_demo = true` (and `autostart = true` to watch unattended).
2. Start Python:

```bash
python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --perfect-demo
```

   To watch only specific formations: `--perfect-keys 0/0,3/0,25/0,27/0` ("formation number/direction"; direction 0 = facing left, 1 = facing right)

3. Start MAME: `mame twinspri -autoboot_script tss_p2_agent.lua` (works with both the practice ROM and the normal ROM)

The Python window shows the result for each formation:

```
[perfect] formation 25/0: start plan (act, 誘導 [(0, '0x9c00', '0x5000')]、4 発)
[perfect] formation 25/0: PERFECT (formation over at t=157: 11 of 12 by explosion)  [1/1]
```

(The text in parentheses after "start plan" is the plan's note from the library, which is in Japanese; here it means "lure [(0, '0x9c00', '0x5000')], 4 shots".)

"PERFECT" means the game's perfect condition (destroyed by explosions + 1 = appeared; P ROM `$02AF0E`) was met.

Writes the demo makes (only in the demo; not in normal matches):
- Spawning a formation: empty 2P's field and set the script values (`$10D500`-`$10D50C`) and player position the same as when the plan was made.
  The formation speed is 9. It overwrites while a game formation is in progress (`$10D509` ≠ `$FF`) (spawning between formations delays the start).
- Remove reapers and sent attacks from 2P's field (the same "formation only" situation as when the plan was made).
- Clear the player's "slowed" state and the charge gauge.
- For plans of formations 32-35, treat the star coin as "collected on frame 1" (`$10D510 = 1`).

## 2. Using it in normal matches

If `perfect/tss_perfect_lib.json` exists, it is loaded automatically (`--perfect none` to not use it).

- When a formation starts on the 2P side (the script position `$10D504` returns to the start of the script), if there is a plan for that formation and direction
  and the formation speed is 9 (the same as when the plan was made), the player moves and fires as planned. Not used at other speeds
  (`--perfect-any-speed` uses them even at other speeds).
- When a reaper, sent attack or boss comes within 40 dots, the plan is abandoned and normal evasion resumes. Same when hit.
- Plans that need the star coin (formations 32-35) and plans that get hit before the perfect (some of formations 4, 12, 29/1, 30/0) are not used.

## Plan types

| type | Contents |
|---|---|
| `shoot` | aim at one zako and fire (old search) |
| `seq` | sequence of shot steps (preparation, bubble popping, star coin) |
| `act` | fire from fixed positions at fixed frames (plans where each shot's hit was checked in the simulator). Includes movement for luring |
| `timed` | plans written as "which zako each shot hits, at which frame". The firing frame is decided on the spot, from the player's height and the zako's position and movement, as the moment "firing now hits on that frame" (based on the time the detonating zako is destroyed). The standing position is also written as a horizontal offset from the zako's position at that frame |

When a formation has several plans, they are used in library order (the next one if the previous failed). `--perfect-style early` uses advanced plans (`style: "early"`) first,
`--perfect-style standard` uses them last. In the current library, formation 4 lists the standard one (let it pass) first.

An `act` plan with `approach: N` stays at the waiting position (`hold`) instead of heading to the firing position while the next shot is more than N frames away.
A plan with `avoid: true` avoids formation zako when moving (looks at 9 directions 8 frames ahead and, among directions that do not come within 6 dots of zako centers, chooses the one that gets closest to the goal).
Shots are chosen by checking in the simulator candidates fired from 4-24 dots below the targeted zako, directly below or offset 6.5 dots sideways
(closer hits sooner and makes rapid fire easier under the 2-shots-at-once limit. Firing from the side, the shot hitbox ±4 dots is wider than the player's ±2 dots,
so it can hit without touching a column coming down vertically, e.g. the yellow bubble zako of formation 4).

Each plan's `robust` is the number of 6 starts, with the player's start position shifted by 4 dots, that gave a perfect in the simulator;
`mame` is perfects / attempts in the practice ROM (MAME) demo. Plans that succeeded in MAME are listed first.
Left- and right-facing formations are nearly mirror-symmetric about the field center X = $B400, so mirrored versions of plans for one side (`mirrored`) are also used.

Each plan's `note` describes it, `perfect_at` is the frame of the perfect in the simulator, and `hurt_at`, if present, is a frame where it gets hit before that.

## Results (practice ROM)

See `perfect/mame_demo_results.md`. All 72 pairs of formations 0-35 x direction have plans, and every one got at least one perfect.
This includes formations searched later: 4 (15/15, 14/14), 13 (29/29, 29/29), 21 (15/16, 14/15), 31 (9/10, 5/6).

- Formation 13: the detonating zako waits at the top overlapping the zako behind it, so shooting it early also hits the overlapping zako and breaks the chain.
  Shots into the detonating zako are limited to the 40 frames before destroying it (`tss_perfect.PRE_WINDOW`).
- Formation 21: the 8 zako rising from below circle and then head toward the player. If the player waits at the top of the edge ($CC00, $9800), the 8 pass in a horizontal row
  near the column of 4 that came from above. Shooting the leader from directly below chains all 12. The 2 bubbles (3rd of the rising zako, 3rd of the column) are popped first.
  The player stays at the waiting position until 40 frames before firing instead of heading to the firing position (the plan's `approach`).
- Formation 4: the first 4 yellow zako (the 2nd has a bubble) come down the screen edge in a vertical column, so wait in the center ($B400, $6400) and let them pass
  (while in a column, the 1st zako is directly below the bubble, and shots from below or from the side hit the 1st). The 4 cross the bottom of the screen and
  rise in 4 columns at X = 180, 188, 196, 204. The columns are 8 dots apart, so the bubble (X = 188 column) can be popped from directly below (frame 374,
  from $BE00, $6800). Then destroying the 1st (X = 180 column) with 2 shots from directly below (frames 400, 412) chains all 8.
  Every shot still works when shifted ±4 frames. The player stays within the center to slightly right of center (X 180-202, Y 92-122).
  An advanced plan (`style: "early"`; detonates earlier; the formation ends around frame 370 instead of about 440) was also added:
  wait beside the column coming down the left edge (X=$A300), align Y with the bubble and fire from directly beside it (frame 180). The shot hits the bubble right away,
  so the 1st zako under the bubble does not get in the way. Then move to the middle right ($C400, $7400) and destroy the 3rd zako (HP 3) coming down the X=192 column
  with 3 shots from directly beside it at the same height (6.5-7 dots to the right) (frames 292, 300, 310) (because there is another zako under this 3rd one too).
  Every shot still works when shifted ±4 frames, and the player never goes below Y 92.
- Formation 31: start slightly below center, pop the yellow bubble (2nd of the group from the right) that moves sideways and comes down diagonally, and wait inside the 8 circling yellow zako
  ($B400, $6000). The green ones from above turn down at the player's X, so destroying their leader with 3 shots from directly below (frames 246, 254, 268)
  chains all 12. The player stays away from the bottom left and bottom right of the screen (firing positions in the search are limited to X $A400-$C400:
  `tss_perfect.SHOT_XRANGE`, `SHOT_YMIN`). The bubble of the group from the left joins the chain even without being popped.
- Formation 21 (pre-shooting the 2nd zako): put 2 shots from directly beside it, from ①, into the 2nd zako (HP 3) of the column rising on the left edge, leaving it at HP 1
  (frames 74 and 80 at speed 9). Without pre-shooting, the 2nd zako is destroyed only when the leader's blast (1) and the blasts of 2 zako in the upper column (1 + 1) overlap,
  so if the detonation timing drifts, the chain stops. With pre-shooting it is destroyed by the leader's blast alone, followed by its HP-3 blast.
  In the simulator, successes among 63 variations (detonation ±16 frames, X ±6 dots) went from 24 to 50, and among 25 variations of ② (waiting position)
  from 11 to 23. On the MAME practice ROM: 21/0 21/22, 21/1 22/22 (15/16, 14/15 without pre-shooting).
  At speed 12 too, pre-shooting (robustness to detonation offset, mean 16.9/45) is stronger than none (12.0/45).
  At speed 15, raising ① ($A800, $8000) so that ② is reached earlier found plans (25/45 with pre-shooting, 5/45 without).
  In MAME, 21@12: 14/15, 14/14; 21@15: 12/14, 11/14. At speed 20 none was found with or without pre-shooting
  (luring the rising column to the right and detonating cannot be done in time while the upper column of 4 is at its lowest).

## Blast inertia, and detonation timing matched to formation speed

- The blast of a destroyed zako inherits half (arithmetic right shift) of its velocity at destruction (object +$0C is Y, +$0E is X)
  and keeps moving at that speed until it disappears (e.g. X velocity 143 -> 71, 0.56 -> 0.28 dots per frame). The faster the formation, the more the blast drifts
  from where the zako was destroyed.
- This inertia was added to the chain estimate used to pick luring candidates (`tss_perfect.chain_estimate`) (`BLAST_INERTIA = True`).
  Share of cases where the set of destroyed zako exactly matches the simulator (the game's own program) (300 cases per speed):
  speed 9: 66 -> 72%, 12: 49 -> 69%, 15: 51 -> 70%, 20: 43 -> 60%.
- The interval of tried detonation timings (`find_windows`) was made finer according to the formation speed ($10D50B) (`tss_perfect.speed_step`:
  6 frames at speed 9, 4 at 12 and 15, 3 at 20). Aligned by the frames zako take to travel the same distance, so short detonation windows of fast formations are not missed.
- Whether detonation itself succeeds is still checked in the simulator (which is correct, inertia included).

## Fast-finishing methods (formations 3 and 7)

- Formation 3 (the first plan of 3/0 and 3/1): head toward the top of the screen ($B400, $9000) and fire 5 shots every 4 frames. 4 shots detonate the leading blue (HP 4), and
  the 5th hits the purple right behind it (HP 5) before the blue's blast reaches it (within 8 frames of destruction) -> the purple goes to HP 4 and is destroyed by the blue's blast (4).
  The purple's blast drifts to the top right (blast inertia) and lasts until the first of the 3 zako appearing later at the top right comes out (frames 80-84), so
  the 3 chain in turn. Destroying the blue before frame 46 makes the purple's blast disappear before the 3 appear, and it fails.
  It ends at frame 130 (the previous plan took about 230). Heading there from lower ($5800) still succeeds if firing starts at frames 68-92,
  and waiting at the top succeeds with firing starting anywhere from frame 32 to 80. In MAME: 3/0 18/19, 3/1 17/18.
- Formation 7 (`style: "early"`; advanced): wait for the spawn at the highest position the player can reach ($BC00, $9600), and fire 5 shots every 4 frames from the moment it appears.
  Destroying any of the 4 zako that come out together (HP 4, 3, 3, 4) by frame 14 for the middle two or frame 20 for the outer two chains those 4 and
  the 4 that come out from above at frame 36, ending around frame 40 (the previous plan took 117). The player must be at the top before the formation appears;
  from below $9300 it is often too late. In MAME: 7/0 25/26, 7/1 25/25.
- In the MAME demo, only the first formation spawned after startup sometimes fails (happens with any plan; not from the second on).

## Formation 21: detonating with the 2nd zako

- Keeping the player still and counting the frames where destroying the leader or the 2nd zako (pre-shot to HP 1) gives a perfect,
  detonating with the 2nd is wider at every speed (e.g. speed 9 with ②=$CC00,$9800: leader 18 F, 2nd 34 F; speed 12: 10 F, 28 F;
  speed 15: 8 F, 15 F; speed 20 with ①Y=$7800, ②=$C000,$9800: 4 F, 8 F). At speeds 15 and 20, the 2nd's window splits into two, before and after the leader's window
  (speed 15: leader 169-176; 2nd 162-169 and 178-184).
- With actual shots, however, at speed 15 leader detonation succeeded in 21 of 300 cases and 2nd detonation in 0. When the player moves down to fire at the 2nd from directly below,
  the rising column bends toward the player and comes lower, and the chain does not reach the upper column of 4 (especially the one at the right end, X=204).
  At speed 20, neither leader nor 2nd detonation was found with actual shots.

## Formation 13: pre-shooting the 2nd-4th zako, and luring the 4 that come later (investigated by injecting damage directly in the simulator)

- Putting 1 damage each into the 2nd and 3rd of the 8 zako coming down diagonally (HP 1, 2, 3, 4, 5, 4 bubble, 3 bubble, 2) and destroying the leading red gives a perfect window at every speed.
  At the start of the window the red is at (172-180, 125-135), about 25-35 past the left turning point ((155, 159), where the diagonal descent starts).
- Also putting 1 into the 4th shifts the window later and widens it (speed 9, without luring the later 4: 2nd and 3rd only 162-171; with the 4th too 168-183).
- Not putting damage into the 3rd (2nd only, or 2nd and 4th) does not succeed at speeds 9, 12, 15. At speed 20 it succeeds if the later 4 are lured downward.
- The 4 that come later from the right move left along Y 160 and turn down at the player's X. The farther right the player, the earlier they turn down and the wider the window
  (e.g. speed 15, 2nd and 3rd: 90-100 at X 152 (no luring), 90-138 at X 180, 90-158 at X 196).
- Turned into actual shot plans and checked in MAME (plans marked `pre13`; 13/x@12, @15, @20 had no plans before).
  Popping the bubbles (6th and 7th) first would leave the red below the player by the time they are popped, so it could not be shot; the bubbles are not popped
  (even unpopped, they chain, though the window narrows). The later 4 are bent down at the player's X ($BC00-$CC00).

  | Speed | Waiting position | Pre-shooting | Detonation | Simulator (6 starts) | MAME (directions 0 and 1) |
  |---|---|---|---|---|---|
  | 9 | $C400,$5800 | 2nd, 3rd, 4th | around 184 F | 6/6 | 6/7, 8/9 |
  | 9 | $CC00,$5000 | 2nd, 3rd, 4th | around 182 F | 6/6 | 5/6, 3/4 |
  | 12 | $BC00,$5800 | 2nd, 3rd, 4th | around 120 F | 3/6 | 13/13, 13/13 |
  | 15 | $BC00,$5800 | 2nd, 3rd | around 88 F | 3/6 | 13/13, 13/13 |
  | 20 | $BC00,$5800 | 2nd only | around 58 F | 4/6 | 11/12, 8/12 |

  At speed 9, the original plan (29/29) is used first and this plan was put after it.
- Plans detonating with the 2nd zako (marked `trig2`) were checked in MAME (speeds 9 and 12; at 15 and 20 no actual shot plans were found).
  Robustness to detonation offset (45 variations: time ±12 frames, X ±4 dots), in the simulator:
  speed 9: 2nd detonation mean 32.3/45 (best 45/45), leader detonation mean 34.5/45 (best 42/45).
  speed 12: 2nd detonation 28/45, leader detonation mean 12.3/45 (best 15/45).
  MAME: speed 9 2nd detonation 21/0 22/23 and 17/17, 21/1 22/23 and 17/17 (failures were hits by opponent attacks).
  speed 12 2nd detonation 21/0 11/17, 21/1 16/17 (leader detonation plans 14/15, 14/14).
  In the library, both were put after the leader detonation plans.

## Using records of human play as hints (tss_human_ref.py)

Plans can be made from records of play where a human perfected a formation, and added to the library.

1. Make records (either)
   - Record a normal match (human as 1P, agent as 2P):
     `python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --record rec`
   - Practice (practice ROM): spawn specified formations on the 1P side in order. The agent controls 2P as usual; attacks and reapers sent to 1P are removed.
     `python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --record rec --practice-1p --perfect-keys 21/0@15,13/0@20`
     (Lua CONFIG.perfect_demo = true, send_ram = "always". Results are shown as `[practice] 21/0@15: PERFECT ...`)
2. List the formations in the records (which formations and speeds, how they were played, whether perfect):
   `python3 tss_human_ref.py scan rec/*.tssrec`
3. Turn them into plans, check them and add them to the library:
   `python3 tss_human_ref.py replay rec/*.tssrec --rom twinspri.zip --bios neogeo.zip --mirror -o perfect/human_plans.json --add-lib`
   - First, a plan that traces the human's movement as is (positions passed and frames fired) is checked by spawning the same formation and speed in the 2P-side simulator.
   - If tracing does not succeed, the zako and frames the human's shots hit (pre-shooting, popping bubbles, detonation) become targets, and while waiting where the human passed,
     a plan is searched in which our player hits them (different characters have different shot and player speeds, so align on hit frames, not firing frames).
   - It is checked from 6 slightly shifted starts, and the number of successes goes into robust. --mirror also checks the mirrored version (the other direction).
   - Plans get source ("human" = traced, "human+plan" = searched with hints) and human (record file and frame).
     --add-lib appends to the end of each key (--first puts them at the front).

Findings:
- 1P coordinates become 2P coordinates by adding $4800 to X (Y is the same). 1P's formation state is at $10C500-, objects at $100000-.
- During matches, with many objects the game slows down, and game logic runs about once every 2 frames (in recorded frames, zako appear to move at half speed).
  Frames are counted in game logic runs ($10BB0A, +1 each time logic advances). With this, the record and the simulator match exactly.

## Spawning formations from the practice MOD menu (C+D) and demonstrating (--perfect-menu)

ZAKO item of the practice MOD menu (C+D):
- ZAKO (ZAKO TEST MODE): only spawns groups of zako along the chosen formation's paths (uniform HP and bubbles; only part of the formation). The game's formation processing stops.
- BLOK: lets you spawn a chosen formation (the real script) while the game's formation processing keeps running. Hold D and use up/down to choose the item, left/right for the value, and C to spawn.
  The items are script number ($10BA16, 0-46), speed ($10BA17, 1-29), direction ($10BA18), orb ($10BA19, 0 = none).
  Pressing C puts that formation into the waiting side ($10C50A / $10D50A = 4) (P ROM $02B7BC-).
- Modified trainer ROM (2026-12-04, only `224-p1.p1` changed): a 5th item **HP-SAME** (`$10BA1D`, below `$10BA16`–`$10BA19`) was
  added to the BLOK screen. Choose it with D + up/down; right sets 1, left sets 0 (0 at start). When C puts the formation in, the original
  ROM set `$x512` to 0; it now sets the HP-SAME value (1: a same-HP formation, with no bubbles and the same HP for all zako of a group).
  Changed places: the C handling (P ROM `$02B92E`, `$02B966`), cursor range 0–3 → 0–4 (`$02B81E`, `$02B82C`), left/right handling (from
  `$02B87C` and `$02B8D8` to code placed in the unused display code at `$02BA78`–`$02BB13`), initialization (`$014E6E`, `$015C80`).
  In MAME, 21/0 put out with HP-SAME set to 1 through the menu input had HP 1 for all zako; with 0, HP 1, 3 and 4.
- Further modified trainer ROM (2026-12-05, only `224-p1.p1` changed): a 6th item **NOFEVER** (`$10BA1E`) was added to the BLOK screen,
  below HP-SAME, chosen the same way (D + up/down; right sets 1, left sets 0; 0 at start). With 1, destroying an orb sets the fever timer
  (`$x252`) to 1 (originally 479–1739 F by Hit count; P ROM `$029B1E`). The fever start (the screen-stop effect, after which the orb's remains
  turn into a blast) still runs as in the original, and the fever ends when the effect ends. The formation speed +3 and bubble zako becoming
  normal zako (both decided when a formation is put out) no longer carry over to the next formation, so orb formations with bubble zako can be
  tried one after another. Apart from the attacks sent during fever (to the other side), the 2P formation behaves the same.
  Changed places: cursor range 0–4 → 0–5 (`$02B81E`, `$02B82C`), left/right and display handling (from `$02B87C`, `$02B8D8`, `$02BAA0` to code
  placed at `$02BB14`–`$02BB9B`; this uses up that free space), the orb timer (`$029B1E`), initialization (`$014E6E`, `$015C80`).
  MAME (2P character 3, 16/0@8 HOSHI 4): with NOFEVER 1 the timer peaked at 1 and the fever flag was set only for the 49 frames of the effect;
  with NOFEVER 0, 1439 and 1738 F as before. All tries perfect (4/4).

With --perfect-menu, when C is pressed on the screen with ZAKO set to BLOK, the agent reads the number, speed and direction, and using the library plan
"number/direction@speed", respawns that formation on the 2P side (with the same start as when the plan was made, such as player position) and demonstrates it.
If there is no plan, "no plan"; formations with an orb have no plans and are skipped. The same formation also appears on the 1P side (the game puts it there), so a human can practice at the same time.
- With HP-SAME = 1 (modified trainer ROM), the formation is also put out again on 2P as a same-HP formation (`_inject(..., even=True)`), and
  the plan is chosen only from plans checked as a same-HP formation (`chars_even`). If none is usable, "no usable plan ... as a same-HP
  formation". The log shows `HP-SAME 1`. On the original ROM `$10BA1D` never becomes 1, so the behavior is as before.
  MAME (modified ROM, 2P character 3): 21/0 2/2, 12/0@10 1/1, 12/1@8 1/1 (a plan added from the human record), 5/0 1/1 perfect.

- Start: `python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --perfect-menu` (Lua CONFIG.perfect_demo = true, send_ram = "always")
- Checked on the practice ROM (Lua wrote number, speed and direction and pressed 1P's C instead of a human):
  4/0 5/5, 21/0@12 4/4, 13/0@15 5/5, 21/1@15 2/3, 9/1@20 2/2, 13/0@20 2/4, 3/1 3/4, 31/0 0/3 (including hits by the other side's attacks and interruptions).
- On this screen, a perfect of the 1P-side formation also changes 2P-side values (attack acceleration), so success is decided only by the counts when the formation ends (destroyed by explosions + 1 = appeared).
- From the human play records so far (4 files, 238 formations on the 1P side, 147 perfects): 75 by tracing and 11 by search with hints
  succeeded in the simulator, and 74 mirrored versions succeeded too (156 plans / 132 keys). On the MAME practice ROM 163 successes and 33 failures;
  109 of the 132 keys got a perfect. The 109 successful plans were added to the library (source = "human" / "human+plan";
  89 new keys, including speeds that had no plans before, such as 8, 10, 11, 13, 14, 16, 17, 18, 19).
- Formation 21 at speed 15 (human play, record 20261125_222329 F2033): 2 shots into the 2nd zako of the column rising on the left edge (frames 109, 113), pop the bubble of the 3rd (116)
  and of the upper column (139, from X≈189), wait at the top right (≈196, 137-143), and detonate by firing at the leader from directly below (≈188, 132) (fired at 171, destroyed at 173).
  Traced in the 2P-side simulator: shifted starts 6/6 (mirrored 6/6 too). Robustness to detonation offset (45 variations: ±12 frames, X ±4 dots)
  34/45 (the previous plan 25/45). In MAME 21/0@15 22/22, 21/1@15 21/21. Made the first plan of 21/x@15.
- Safety when the detonation is missed: `python3 tss_human_ref.py safety --rom ... --bios ... --base record.tssrec --keys 4/0,4/1 [--write]` checks,
  when each plan's last shot (detonation) is not fired and the plan's movement continues, whether the player gets hit and the closest distance to a zako (dots).
  replay also checks each human plan and writes miss_safe / miss_min_dist. Example: the human plan for 21/0@15 is 10 dots, the previous plan 6 dots.
- Formation 4 (human play, record 20261125_224830; 4/0 spawned with BLOK in the practice menu, 15 times at speed 9 and 13 at 12, 22 perfects):
  checking the safety of the detonation position (if the detonation is not fired and the player stays there, does a zako hit it), both previous speed 9 plans
  get hit (a turning yellow zako comes within 3-4 dots). 9 of 11 human plans do not get hit (closest 5-11 dots).
  In MAME 4/0 8/9, 6/7; 4/1 16/16. At speed 9, the safe human plans (11, 9, 8 dots) were put first. At speed 12 only one does not get hit
  (8 dots), but it was 8/11, 7/13 in MAME, so it was put after the previous plan.
- The safety check was changed to "stay at the detonation position" (`tss_human_ref.py safety` and replay; tracing the human's movement as is
  would not reflect the human's evasive movement after a miss).
- Formations spawned with BLOK in the practice menu (starting from waiting = state 4) can now also be found by scan.

### Why replays failed, and the fixes (2026-12-06)

Of the human records of 2026-12-05 to 06, 30 perfects failed to replay. Comparing the record and the simulator per game update (player,
shot and zako positions) found three causes. Feeding the human's pad input (`$10FD96`) to 2P as is makes 24 succeed, with the zako
moving exactly as in the record, so the other 6 come from differences in the simulator's start state.

1. **Vertical dead zone**: the plan controller (`PlanController`) does not move up or down while the player's Y is within 2 dots of the
   goal (`y_bits`, `$200`; horizontally 0.5 dot). Tracing the human, the player ended up 1-2 dots lower, shots arrived a frame later, and
   the detonating shot could hit another zako (29/1@16: the human hits the 6th to detonate, the replay hits the 1st and the chain misses).
   -> `PlanController` takes a vertical dead zone `ytol` (default `$200` as before), passed from the plan's `"ytol"` by `make_controller`.
   `tss_human_ref.entry_from_ref` now puts a waiting position every frame (was every 4) and `"ytol": 0x80` (0.5 dot).
2. **Missed re-fires**: scan counted a shot when a shot slot went from empty to in use. Firing again in the same slot on the frame
   after the previous shot hit and vanished leaves the slot never empty, so the shot was missed (common with rapid fire; in some records
   more than half the shots). In 29/1@16 two pre-hits on the 9th and 4th zako were missing. -> A shot is also counted when the shot in
   the same slot moves back down.
3. **Attacks sent from the start state**: in the start states (`char_bases`) of characters 6, 11 and 12, 1P's script or state sends
   attacks (kind 10-12) to 2P (character 11 at frame 69, 12 at 175, 6 at 193), which absorbed shots meant for the formation. No attack
   came in the real records (5 of the 6 failures are character 11's records). -> `tss_perfect.QUIET_P1` (default True): `Env.start_script`
   empties 1P's field, and every `Env.step` removes attacks sent to 2P (an attack waits for 27 updates after it appears, so it never
   touches the plan; FastSim ignores writes from inside the input function, so they are removed after the step). Putting 1P's script in
   the waiting state (`$10C50A` = 4) also stopped 2P's formation for character 6, so it is not used. Real matches (`tss_p2_agent.py`) do
   not use `start_script` and are unchanged. The last one is 18/0@15 in the record where the character was switched in the trainer ROM
   menu: at the start the script position was off and a zako had 1 less health (not fixed).

Replaying the 30 again: current method 0, dead zone and every-frame waiting positions 17, plus re-fires 22 (24 by some method).
After the fixes, of 34 perfects in (key, K) cases without plans in the 45 records of 2026-12-05 to 06 (excluding incomplete formations and
star coins), 33 replay successfully (1 fails).

## When 2P control is OFF

So that recording continues when 2P is set to OFF with CTRL in the practice menu, Lua sends the state even when the AI is not controlling 2P (CONFIG.send_always).
In that case Lua does not wait for a reply (prefixing an "X" line), and Python only records without lookahead (spawning on the 1P side with --practice-1p still works).
This way the game does not slow down when formations or coins appear while 2P is OFF.
- Formation 4 at speed 12 (human play, record 20261125_230753; all 14 perfects): at speed 12, staying at the detonation position eventually
  gets hit by a zako, so the frames until the hit (room to evade) were compared. The previous plan detonates at the top right (198, 135) and is hit 71 frames later;
  the human plans detonate toward the bottom left (166-175, 110-118) and are hit 99-109 frames later. The human plans (109, 108, 107 frames until hit) were put
  first in 4/x@12. In MAME 4/0@12 27/27, 4/1@12 27/27.
- Formation 13 at speeds 20 and 15 (human play, record 20261125_232656; 13/0@20 100 times, 13/0@15 2 times):
  at speed 20, with pre-shooting only into the 2nd zako (yellow), 12 of 61 were perfects (success only when the detonation frame was 57;
  55, 56, 58 and later all failed); with the 2nd and 3rd, 10 of 17 (10 of 11 at 60-63). Shifting the human plans' detonation in the simulator
  frame by frame, the width of successful offsets is 1-2 frames with the 2nd only and 9-11 frames with the 2nd and 3rd (the previous plan 7).
  The human plans with 2nd and 3rd (widths 11, 10, 9) were put first in 13/x@20 and 13/x@15. In MAME 13/0@20 16/16, 13/1@20 15/15 (another one 0/1),
  13/0@15 16/16, 13/1@15 16/16.
- Formations 0 and 1 at speed 12 (human play, record 20261126_025825; 0/0@12 14 times, 1/1@12 22 times, 33 perfects):
  tracing succeeded on the 2P side (shifted starts 6/6). Mirroring succeeded too. Robustness to detonation offset is 16-17 frames for formation 0 and 6-16 for formation 1.
  In MAME 0/0@12 20/20, 0/1@12 20/20, 1/1@12 20/20, 1/0@12 19/19 (previous plans 1/3, 0/3, 2/3). The human plans were put first.
  In formation 1, staying after a missed detonation does not get hit (closest 11-24 dots). Formation 0 does get hit, but only after 51-68 frames.
- Formations 5, 7, 10, 11 (human play, records 20261126_030319, 031355, 033329): traced human plans (and mirrored ones) were checked in MAME, 3 each, in order of
  safety when the detonation is missed, and put first. MAME (first plan): 5/1@12 6/6, 5/0@12 4/4, 7/0@12 22/22, 7/1@12 22/22 (no plans before),
  10/0@15 7/7, 10/1@15 5/6, 10/0@20 8/8, 10/1@20 8/8, 11/0 8/8, 11/1 7/7, 11/0@12 8/8, 11/1@12 7/7, 11/0@15 8/8, 11/1@15 5/6,
  11/0@20 5/5 (no plans before), 11/1@20 7/7.
- Formations 12 and 14 (human play, records 20261126_031807, 033856): for 12/x@15, @20 and 14/x@12, @15, @20, human plans (in order of safety when the detonation is missed)
  were put first. MAME: 12/0@15 13/13, 12/1@15 13/13, 12/0@20 13/13, 12/1@20 12/12, 14/0@12 11/11, 14/1@12 11/11, 14/0@15 11/11,
  14/1@15 10/10, 14/0@20 11/11, 14/1@20 10/10.
- Formation 17 (human play, record 20261126_035924): two ways of detonating: "the lowest blue (the 1st of the 4 blue coming down, X≈156, Y≈120-136) from directly below" and
  "the 4th blue (after it turns diagonally, (164-180, 138-151))". For human play the former, with lower risk of contact with formation zako, is recommended
  (from the user), so for 17/x@12, @15, @20 the human plans of the former were put first. MAME: 17/0@12 21/21, 17/1@12 21/21, 17/0@15 7/7,
  17/1@15 7/7, 17/0@20 7/7, 17/1@20 7/7. The speed 9 human plan (only one attempt) was 0/8, 2/7 in MAME, so it was not added (the previous plan stays).
- In formation 17, what matters is where the topmost blue zako (the 4th of the 4 blue coming down) is destroyed (from the user). Shifting the detonation timing in the simulator,
  a perfect happens when the topmost blue explodes at X≈162-181; later than that, the topmost blue survives and leaves the screen.
  The previous speed 9 plan makes the topmost blue explode near the center line (X≈179), and succeeds even with the detonation shifted ±24 frames. In MAME 17/0 21/21,
  17/1 20/20. The speed 9 human plan (one attempt) explodes it at X≈167 and was 0/8, 2/7 in MAME. The first plans at speeds 12, 15, 20 are
  X≈172, 166, 176, and 21/21, 7/7, 7/7 in MAME.
- Formation 12 at speed 9: keeping the human plan's part that pops the 4 bubbles, the later waiting position was changed to find a plan robust to waiting position offsets (25 variations of ±8 dots).
  Wait at $C000,$8000 (A) at 150 F, lure the 4 turned-back bubble zako to the right, and detonate the right end of the horizontal row (8th) with 4 shots from directly below at X=$CE00 (286-305 F).
  Robustness to offsets 14/25 (the previous and human plans 4-11/25). In MAME 12/0 22/22, 12/1 21/21. Made first in 12/x. Figure: img/f12_waiting_positions.png
- Formation 17: a plan that shoots the topmost blue and destroys it near the center line. The player's shots reach only about 50 (fired from Y 80 they vanish at Y 130), so to shoot
  the topmost blue at Y≈135-141 near the center line, wait high (Y $7000-$8000). Speed 9: wait at $B400,$8000 and fire 5 shots every 2 frames from 142 F
  (succeeds with firing starting anywhere in 132-150); destroyed at (179,137). In MAME 17/0 9/9, 17/1 8/8 (made the 2nd plan). At speeds 12, 15, 20
  the window is narrow (4-8 firing starts), and MAME gave 3/7, 8/8; 7/8, 4/6; 3/8, 0/8, so they were put after the lowest-blue plans.
- Formation 18 (human play, record 20261126_042035): yellow (1st-5th, HP 2), green (6th-8th, HP 3), blue (9th-12th, HP 4).
  The standard way of detonating from green, and detonating from yellow when reactions cannot keep up (from the user), were put first and second respectively.
  MAME: green 18/0@12 10/10, 18/1@12 10/10, 18/0@15 9/9, 18/1@15 9/9; yellow 11/11, 10/10, 10/10, 10/10. At speed 20, human plans from yellow gave
  18/0@20 8/9, 18/1@20 9/9 (human play detonating from blue did not succeed when traced).
- Formation 18 at speed 20 (from the user: detonate from the yellow on the side opposite the slow speed, and put extra shots into the blue): the human play (18/0@20) destroys the right-side yellow (4th, 5th)
  at 64-72 F to detonate, and right after puts shots into the blue coming down the right edge (9th) (hits at 83-89 F; HP 4 -> 3 -> 2).
  Removing the shots after detonation in the simulator makes 7 of the 9 human plans fail (0 of 7 detonation offsets). Even one shot mostly succeeds, but
  two are stronger. MAME: 2 shots into blue 18/0@20 19/21, 18/1@20 21/21; 1 shot 17/23, 23/23. The 2-shot plans were put first in 18/x@20.
  (With the player at the bottom center, detonating from the right-end yellow does not succeed. Putting the player to the right changes the green's path and connects the chain)
- Formation 19 (from the user: detonate where the spread-out yellow zako return to the center. If that is hard, detonate the lowest green that follows):
  the 4 yellow (HP 2) arc in from the top left and gather in the center (104 F), spread to the right, and return to the center (176,135) around 224 F. Destroying a yellow in the simulator
  gives a perfect anywhere in 214-254 F at speed 9 (42 frames), 166-224 at 12, 92-186 at 15, 62-134 at 20. The yellow are at Y≈135, so
  wait high (Y $6800-$7000) for the shots to reach. MAME: 19/x@12 8/8, 8/8; @15 8/8, 8/8; @20 8/8, 6/7 (made first). Speed 9 was 5/8, 5/8
  (failures: missed the yellow and the chain did not start). Detonating with the lowest green that follows (12th, HP 3), the perfect window at speed 9 is 202-258 F.
  Wait at $9800,$7000 and fire 3 shots every 4 frames from 232 F: MAME 19/0 17/18, 19/1 16/17. At speed 9, green is first and yellow second.

## Formation 10 at speed 12 (human model, 2026-11-29)

The model record `20261129_094600.tssrec` contained many plays of formation 10 at speed 12 on the 1P side.
- 49 of them were traced in the simulator, and all succeeded (shifted starts 6/6). The mirrored plans were checked too.
- 6 were chosen by the criteria of not getting hit when the detonation is missed and an early perfect, and checked in MAME (practice ROM demo).
- The top 4 were put first in 10/0@12 and 10/1@12.

| Rank | Method | Perfect bonus | MAME (direction 0 / direction 1) | Distance to zako when detonation is missed |
|---|---|---|---|---|
| 1 | 1 pre-shot into the 5th, pop the 4 bubbles (2nd, 4th, 8th, 6th), detonate by destroying the 7th at 127 F (6 shots) | 177 F | 11/11 / 11/11 | 19 dots |
| 2 | no pre-shot, pop the 4 bubbles, detonate by destroying the 7th at 127 F (6 shots) | 177 F | 11/11 / 11/11 | 17 dots |
| 3 | same, destroy the 7th at 130 F (7 shots) | 177 F | 9/9 / 10/10 | 13 dots |
| 4 | same, destroy the 7th at 137 F (6 shots) | 177 F | 9/9 / 9/9 | 13 dots |

- The previous first plan (pop the bubbles at waiting position $A400,$5000, 5 shots) had its perfect at 258 F and was 6/8 in MAME.
- The new plans get the perfect about 80 frames earlier.
- The "dodge and return" table (tss_dodge_profiles.json) was also rebuilt for the new plans.

## Formation 15 (human model, 2026-11-29)

The model record `20261129_095436.tssrec` contained 121 plays in direction 1 on the 1P side at speeds 9, 12, 15, 20. 91 of them were perfects.
- Tracing the perfects in the simulator, almost all succeeded (shifted starts 6/6). Mirroring them gave plans for direction 0 too.
- The key of the model is pre-shooting the greens (2nd and 4th) among the 4 coming down diagonally (red, green, red, green).
  - When slow (9, 12), both greens are pre-shot.
  - When fast (20), the last green (4th) is pre-shot.
- For each speed, the best plan per pre-shooting combination was chosen, checked in MAME (practice ROM demo), and put at the front of the library.

| Speed | First plan (pre-shooting) | MAME (direction 0 / direction 1) | Previous first plan |
|---|---|---|---|
| 9 | 1 shot each into the 2nd and 4th (both greens) | 11/11 / 12/12 | 9/9 / **3/9 (7 hits)** |
| 12 | 1 shot each into the 1st, 2nd, 4th (next: 2 into the 2nd and 1 into the 4th; 2 into the 4th) | 12/12 / 12/12 | 12/12 / 12/12 |
| 15 | 2 into the 2nd and 1 into the 4th | 13/13 / 14/14 | 9/10 / 11/11 |
| 20 | 1 into the 4th (last green) (next: no pre-shot 28/28) | 13/13 / 14/14 | 13/13 / 14/14 |

**Giving up early on zako contact (`--zako-guard`; formation 15 by default)**

The detonation position is close to zako, so in most plans missing the detonation (staying at that position) gets hit. At speeds 9 and 12, all did.

So when a formation zako comes within 32 dots midway through a plan, the simulator looks ahead 24 frames of continuing the plan as is, including, following the game's routines, the time until a bubble pops and the zako comes out.
- If it does not get hit, continue as is.
- If it does, dodge if the "dodge and return" table allows. Otherwise give up the perfect on the spot and return to normal evasion.
- Needs `--rom`. The simple estimate without `--rom` gave up too often (71 of 101 times), so it is not used.

Checked in the MAME demo (with this mechanism enabled in the demo too):

| Plan | Perfects | Hits | Gave up |
|---|---|---|---|
| new plans (8 keys) | 43/43 | 0 | 0 (lookahead judged "safe to continue" 44 times) |
| previous speed 9 plan, direction 0 | 24/27 | 0 | 0 |
| previous speed 9 plan, direction 1 (the one with many hits) | 9/26 | 0 (without the mechanism, 7 hits in 9) | 16 |

The lookahead uses only the plan's input. Adding the usual firing changed the chain with extra shots and gave up too often (before that fix, it gave up 21 of 41 times in direction 0).

## Formation 16 (human model, 2026-11-29)

**Position of the yellow zako and the player position (the behaviour you pointed out, confirmed in the simulator)**

The positions of the yellow zako of formation 16 (the 4 of the 1st group) depend on the player's X when the formation appears. But if the player is, relative to 2P's center line (X = $B400), on the side opposite the formation direction, the yellow zako positions are the same regardless of the player.

| Direction | Yellow zako position independent of the player | Follows the player |
|---|---|---|
| 0 | X ≥ $B400 (right half) | X < $B400 |
| 1 | X ≤ $B400 (left half) | X > $B400 |

Checked in the simulator with the yellow zako positions 50 frames after appearing (player placed at $9800-$D000).

**Plans**

The model record `20261129_100854.tssrec` (1P, direction 1, speed 12) had 46 perfects.
- Most are a fast 2-shot method that detonates by destroying the 3rd at frames 50-65.
- At the model's start, the player was always in the left half (X ≤ $B400).
- Mirroring gave plans for direction 0 too.
- 7 were compared in MAME (practice ROM demo) and the top 3 put first in 16/0@12 and 16/1@12.

| Rank | Method | MAME (direction 0 / direction 1) | When the detonation is missed |
|---|---|---|---|
| 1 | no pre-shot, detonate by destroying the 3rd at 52 F (3 shots) | 11/11 / 12/12 | no hit (31 dots) |
| 2 | 1 pre-shot into the 2nd, detonate by destroying the 1st at 110 F (4 shots) | 9/9 / 10/10 | no hit (21 dots) |
| 3 | detonate by destroying the 3rd at 61 F (2 shots) | 13/13 / 13/13 | hit |
| previous first | speed 9 plan scaled down | 10/12 / 8/12 (7 hits) | |

**Rule in actual matches (`--side-rule`; formation 16 by default)**
- When the next formation is predicted to be 16 (tss_formation_seq, probability 50% or more), the player moves to the half opposite the formation direction (at least 6 dots inside the center line).
  - This works even without `--prep`.
  - With `--prep`, the waiting position is restricted to that side.
- If the player is on the same side as the formation direction when the formation appears, the perfect is given up and no plan is used (the yellow zako follow the player and their positions change).

## Formation 18 (human model, 2026-11-29)

The model record `20261129_133410.tssrec` (1P, direction 0) had 132 attempts at speeds 9, 12, 15, 20. 74 of them were perfects.
- In formation 18, the 1st-5th zako are yellow (the 3rd has a bubble), the 6th-8th green (the 8th has a bubble), and the 9th-12th blue.
- The perfects were traced in the simulator (101 plans including mirrored), and good ones for each kind of detonating zako were compared in MAME (practice ROM demo).

| Speed | Detonate from green | Detonate from yellow | Detonate from the yellow near the blue (5th) | Previous first plan |
|---|---|---|---|---|
| 9 | 18/18, 17/17 | 19/19 | — | 12/17 (3 hits) |
| 12 | 23/23 | 19/19 (1st) | — | 22/22 (green) |
| 15 | 21/21 | 21/21 (1st) | — | 20/20 (green) |
| 20 | — | 13/24, 15/32 (many hits) | **26/26** (the other 3 were 0/14-12/24) | 17/18 (yellow + 2 shots into blue) |

(Counts are the totals of directions 0 and 1)

**Methods chosen (front of the library)**

| Speed | Method | Distance to zako when detonation is missed |
|---|---|---|
| 9 | 1 pre-shot into the 3rd (yellow bubble), pop the bubbles (3rd, 8th), detonate by destroying the 8th (green) at 172 F. Then the other green plan, then a yellow plan | 24 dots |
| 12 | pop the bubbles, detonate by destroying the 8th (green) at 130 F. Then a plan detonating from yellow (1st) | 14 dots |
| 15 | pop the bubbles, detonate by destroying the 8th (green) at 109 F. Then a plan detonating from yellow (1st) | 14 dots |
| 20 | pop the bubbles early, detonate by destroying the yellow near the blue (5th) at 68 F (5 shots). Then the previous plan (yellow + 2 shots into blue) | 6 dots |

- At speeds 12 and 15, MAME success was the same for green and yellow. Green, which stays away from zako when the detonation is missed (14 dots; yellow 5-9 dots), was put first.
  - That yellow is more stable for human play seems due to reaction time. The agent can fire on the planned frame, so no difference appeared.
- At speed 20, as you pointed out, the opposite side with earlier bubble popping and detonation (the yellow near the blue) was the most stable.
- The "dodge and return" table was also rebuilt for the new plans.

## Formation 20 (human model, 2026-11-29)

**Excluding "invalid perfects" caused by the previous formation's blast**
- In tss_human_ref.py scan, attempts where a zako was destroyed by a blast before the detonation shot are marked "set off by the previous formation's blast" and not used as models.
- In record `20261129_134910.tssrec`, 3 of the apparent perfects (one each at speeds 12, 15, 20) were such cases. There were also 5 among non-perfect attempts.
**Plans**

The perfects were traced in the simulator (86 plans, including mirrored) and compared in MAME (practice ROM demo). Counts are the totals of directions 0 and 1.

| Speed | Chosen plan (front of the library) | MAME | Previous first plan |
|---|---|---|---|
| 9 | previous plan kept (then a human plan: pop the 4th's bubble and detonate the 1st, 24/24) | 21/21 | 21/21 |
| 12 | pop the 4th's bubble, detonate by destroying the 1st at 55 F (2 shots). Then detonate from the 4th (24/25), from the 7th (22/27) | 25/26 | 4/15 |
| 15 | pop the 4th's bubble, detonate by destroying the 1st at 38 F. Then two of the same type (25/25, 25/25) | 27/27 | 6/15 |
| 20 | pop the 4th's bubble, detonate by destroying the 7th at 38 F (then the same type 23/23) | 23/23 | no plan |

- At speeds 12 and 15, even models of the same type included ones that were 0/10, 0/14 in MAME (hit every time). The choice was made after comparing in MAME.
- The speed 15 plan gets hit if the detonation is missed and the player stays there (the first speed 20 plan does not, 10 dots). If needed, `--zako-guard 15,20` adds formation 20 to those given up early on zako contact.

## Formation 21 at speed 20 (human model, 2026-11-29)

The model record `20261129_140752.tssrec` (1P, direction 0, speed 20) had 15 perfects in 28 attempts. 21/x@20 had no plans before.
- Almost all used the same method: 1-2 pre-shots into the 2nd, pop the bubbles (3rd, 11th), detonate by destroying the 1st at 125-127 F.
- In the simulator, plans from 7 of the 15 succeeded. 6 were compared in MAME.

| Plan | Direction 0 | Direction 1 |
|---|---|---|
| 2 shots into the 2nd, detonate the 1st at 126 F (first) | 12/12 | 11/12 |
| the other 5 | 0/10-11/12 | 0/12-9/11 |

- After the first plan, the 11/12 plan was put for direction 0 and the 9/11 plan for direction 1.
- Formation 21 at speed 20 has strict timing, and even models differ greatly in MAME.

## Formations 22, 23, 24, 25, 27, 28 (human model, 2026-11-29)

All were made with the same flow.
1. Trace the perfects in the model records (1P, direction 0 or 1, speeds 9, 12, 15, 20) in the simulator, and make mirrored versions too.
2. Choose good ones per type of detonating zako and compare with the previous first plan in MAME (practice ROM demo).
3. Put the good ones at the front of the library.

MAME counts are the totals of directions 0 and 1. Left of "->" is the previous first plan, right is the new first plan.

| Formation | Speed 9 | Speed 12 | Speed 15 | Speed 20 |
|---|---|---|---|---|
| 22 | 17/17 -> 18/18 | 18/19 -> 21/21 | 22/22 (previous plan kept; then a human plan 22/22) | 25/26 -> 23/23 (detonates 6 F earlier) |
| 23 | 23/23 -> 24/24 (detonates 45 F earlier) | 23/23 -> 25/25 | **15/23 -> 26/26** | 25/25 (previous plan kept; then a human plan 23/23) |
| 24 | 21/21 -> 20/20 (detonates 48 F earlier) | **0/15 -> 23/23** | 21/21 -> 25/25 | **0/24 -> 28/28** |
| 25 | 9/12 -> 19/19 | 23/24 -> 25/25 | **11/20 -> 27/27** | **6/20 (4 hits) -> 25/27** |
| 27 | 19/19 -> 27/27 (detonates 60 F earlier) | 21/21 -> 21/21 | 17/20 -> 24/24 | **14/19 -> 28/28** |
| 28 | 21/21 (previous plan kept; then a human plan 19/19) | **0/16 (17 hits) -> 23/23** | 19/25 -> 23/23 | 12/25 -> 26/26 |

**Formation 25**
- In the model record, there were 13 perfects at speed 20 in 96 attempts. Only 3 of them could be traced in the simulator.
- In MAME, one of them was 25/27 (the others 8/20-11/26, with many hits).
- The risk of contact with formation zako is high, so formation 25 was added to the default targets of "give up early on zako contact" (the default of `--zako-guard` is 15,25).
- Test with this mechanism enabled in the demo too (`--rom`):

| Plan (speed 20) | Perfects | Hits | Gave up |
|---|---|---|---|
| new first plan | 96/96 | 0 | 0 |
| previous first plan | 11/47 | 0 (4 in 20 without the mechanism) | 5 |

## Formation 29 (human model, 2026-11-29)

A method that puts the player inside the circling zako.
- After detonating by destroying the 1st (red), extra shots go into the greens right after the red (3rd, 9th).
- In record `20261129_150609.tssrec`, almost all perfects at speed 20 put 2 shots each into the 3rd and 9th.
- Plans tracing the model include the shots after detonation as is.

| Speed | New first plan (MAME, directions 0 and 1 combined) | Previous first plan |
|---|---|---|
| 9 | 14/14 | 2/10 |
| 12 | 18/18 (also 16/16, 17/17) | no plan |
| 15 | 20/20 (other models 0-25%) | no plan |
| 20 | 23/25 (then 19/20) | 0/2 |

None of the plans gets hit when the detonation is missed (distance to zako 9-21 dots).

## Formations 30 and 31 (human model, 2026-11-29)

**Formation 30** (record `20261129_151554.tssrec`)
- Speed 20: a plan detonating from the 5th gives 24/24 (previously 15/33).
- Speed 15: 14/25 (previously 1/23). Still on the low side.
- Speed 9: previous plan kept (19/22).
- At speed 12, none of the 4 model attempts could be traced in the simulator, and the search with the model as a hint found nothing either (still no plan).

**Formation 31** (record `20261129_151841.tssrec`)
- Almost all detonate from the 9th.
- The first plans: speed 9 16/16, speed 12 17/17, speed 15 20/20, speed 20 22/22 (previously 15/17, 10/14, 16/22, 21/23).

## Special bubble formations 32-39 and the star coin (2026-11-29)

**Star coin rules**
- Formations 32-39 spawn a star coin together with the formation. But it does not appear when the conditions for another coin overlap or a coin is already out (information you provided).
- The star coin alternates between the points face and the star face. Collecting it on the star face pops all bubbles of the formation.

**No plan that perfects without collecting the star coin has been found**
- The 11 plans marked "does not use the star coin" in the library (32/1, 34/0, 34/0@8, 12, 34/1@8, 35/0, 35/1, 35/1@15, 38/x@12) were checked.
- All of them collected the star coin in the simulator midway through the plan's movement (frames 53-139).
- With the star coin removed, all were 0/6.

**This model (record `20261129_152252.tssrec`, formations 32 and 33)**
- Plans tracing the model include the movement to collect the star coin.
- First plans compared in the MAME demo (counts are directions 0 and 1 combined):

| Formation | Speed 9 | Speed 12 | Speed 15 | Speed 20 |
|---|---|---|---|---|
| 32 | 17/17 | 11/16 (with hits; others 11/20) | 22/22 | 21/21 (previously 10/26) |
| 33 | 22/22 | 24/26 | 24/24 | 18/18 (previously 11/23) |

- In these plans the agent actually goes to get the star coin, so they can be used in actual matches.
  - The earlier "assumes star coin" plans wrote to RAM as if it had been collected, so they could only be used in the demo. These model plans actually collect the coin by moving the player.
- In actual matches, if no star coin has appeared (and none was collected) 12 frames after the formation appears, the perfect is given up.
  - In match records, the star coin appeared together with the formation in all 20 special bubble formations.
- Formations 34 and 35 (and 36-39) have no human model yet.

## Checking the simulator's reproduction (2026-11-29, formation 30 at speed 12)

The model of formation 30 at speed 12 (record `20261129_165757.tssrec`, 15 perfects) could not be traced even once in the simulator. So the record and the simulator were compared frame by frame.

**Zako movement matches between the record and the simulator**
- Appearance, position, HP and bubble state matched frame by frame.

**The difference was the player's character**
- Movement per frame depends on the character, from $D0 to $190.
- 2P in the simulator's starting state (perfect/base_state.tssrec) is character 3. Its speed is $D0, the slowest character.
- 1P in the model is character 0 ($100).
- So tracing the human's movement made the player lag, and the chain broke midway.

| Character ($x007) | 0 | 1 | 2 | 3 | 4 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Movement per frame | $100 | $E0 | $190 | **$D0** | $120 | $100 | $100 | $160 | $100 | $100 | $160 | $170 |

(Character 5 barely moved in the records and could not be measured)

**Trying with a character of the same speed made it succeed**
- A state where 2P is character 10 ($100) was made the starting state, with 2P switched from CPU to human control ($10597A = 1).
- Tracing from this state, 9 of 15 succeeded (shifted starts 6/6).

**Reflected in the library**
- These plans (3 each for 30/0@12 and 30/1@12) were given `char_speed: 0x100`.
- In actual matches they are used only when the speed of 2P's character ($10D007) is at least this.
  - They are not used with slow characters such as character 3. Formation 30 at speed 12 still has no plan for slow characters.
- All previous plans were checked in the character 3 state (no `char_speed` = $D0).
  - With a faster character, the player reaches the waiting position earlier, so they are probably mostly usable. But no per-character check has been done.
  - Other differences, such as shot speed, have not been checked either.
- 2P in the MAME demo is also character 3. So the `char_speed: 0x100` plans have not been checked in MAME yet.

## Formation 30 at speed 12 (Yan & Yanyan model, 2026-11-29)

Record `20261129_171456.tssrec` is a model with Yan & Yanyan (character 3, $D0), the slowest of all characters. It is the same character as the simulator's 2P.
- 18 of the 23 perfects at speed 12 could be traced in the simulator. With the earlier character 0 model it was 0 of 15.
- Results compared in the MAME demo (directions 0 and 1 combined): 19/19, 19/20, 20/22. These were put first in 30/x@12.
  - Now formation 30 at speed 12 has plans even for slow characters.
  - After them come the plans for characters with speed $100 or more (the previous ones).
- The speed 9 model was lower in MAME than the previous plan (19/22), so the previous plan was kept.

## Formations 34 and 35 (human model, 2026-11-29)

Made from record `20261129_170131.tssrec` (1P, direction 0, collecting the star coin).

| Formation | Speed 9 | Speed 12 | Speed 15 | Speed 20 |
|---|---|---|---|---|
| 34 | 18/18 | 22/22 | 24/24 (no plan before) | 24/24 (previously 16/20) |
| 35 | 23/23 | 22/22 (no plan before) | 22/23 | direction 0: 10/11 (previously 2/11), direction 1: previous plan kept 12/12 |

- Counts are from the MAME demo (directions 0 and 1 combined).
- 35 at speed 20 succeeds in only 4 of 6 shifted starts even in the simulator; a hard formation. There were hits in MAME too (4 of 23).

## Formation 6 (human model, 2026-11-29)

Made from record `20261129_172616.tssrec` (1P, Yan & Yanyan, direction 0, speeds 8, 9, 12, 15).
- A fast method that detonates where the red zako first come close to each other (destroy the 1st or 5th at 85-91 F at speed 9, 46-50 F at 15).
- Speed 8 is for formations right after the round starts.

| Speed | New first plan (MAME, directions 0 and 1 combined) | Perfect | Previous first plan |
|---|---|---|---|
| 8 | 21/21 | 150 F | 18/18 (264 F) |
| 9 | 26/26 | 141 F | 21/22 (249 F) |
| 12 | 31/31 | 117 F | 21/22 (210 F) |
| 15 | 27/27 | 93 F | no plan |

The perfect came 90-110 frames earlier.

## Formation 30 at speed 15 and formation 32 at speed 12 (Yan & Yanyan model, 2026-11-29)

Made from record `20261129_174509.tssrec` (1P, Yan & Yanyan, direction 0).

| Key | New first plan (MAME, directions 0 and 1 combined) | Previous first plan |
|---|---|---|
| 32/x@12 | 20/20 (also 19/19, 19/19, 18/18; collecting the star coin) | 11/16 (with hits) |
| 30/x@15 | 22/22 (then the 18/24 plan) | 14/25 |

- For formation 30 at speed 15, every model succeeded in the simulator (shifted starts 6/6). But in MAME, 7 of 8 were 15-75%, with many hits. Results vary widely for this formation.
- Formation 30 was added to the default targets of "give up early on zako contact" (the default of `--zako-guard` is 15,25,30).
  - With the 2nd plan (18/24, 7 hits), this mechanism was tested in the demo too: 43 of 58 were perfects with 0 hits (gave up 15 times).

## All plans for speeds 8-20 (2026-11-29)

**Making plans from plans at nearby speeds (tss_near_speed.py)**
- Across formations 0-35, both directions and speeds 8-20, 594 keys had no plan usable in actual matches.
- For each, plans at nearby speeds (up to 4, smallest difference first) were tried in the simulator in 2 ways:
  - used as is.
  - with frames scaled by "original speed / target speed" (the formation moves faster in proportion to speed).
- Those succeeding in at least 5 of 6 shifted starts were kept, up to 3 in order of quality (source: "near-speed").
- Plans were found for 580 keys.
- In MAME (practice ROM demo), the first plan of all 580 keys was tried (887 attempts in total, 783 perfects).
  - For the 43 keys below 80%, the 2nd and 3rd plans were tried too and the best put first.
  - Some remain low: 13/0@10 (2/4), 21/0@18 (2/4), 21/1@18 (2/3), 29/0@19 (1/3), 7/1@16 (3/4).
  - The counts are small (1-5 per key), so these are rough.

```bash
python3 tss_near_speed.py run --rom twinspri.zip --bios neogeo.zip -o near.json --jobs 4
python3 tss_near_speed.py merge near.json
```

**The 14 keys that could not be made from nearby speeds were made from human models**
- Made from record `20261129_182323.tssrec` (Yan & Yanyan).
- MAME results (directions 0 and 1 combined):

| Key | MAME |
|---|---|
| 3/x@14 | 30/30 |
| 3/x@15 | 35/35 |
| 3/x@17 | 29/30 |
| 3/x@18 | 38/38 |
| 3/x@19 | 33/33 |
| 3/x@20 | 35/35 |
| 6/x@15 | 24/24 (added as the 2nd) |
| 6/x@20 | 27/27 |
| 13/x@11 | 18/18 |
| 21/x@16 | 20/20 |
| 25/x@19 | 22/22 |

**With this, every key of formations 0-35, both directions and speeds 8-20 has a plan usable in actual matches.**

The "dodge and return" table was also rebuilt for the keys whose plans changed (595).

**Retrying the 19 keys with low success rates (MAME, 5-14 attempts per key, 2026-11-29)**
- 16 keys were nearly 100% with more attempts (the earlier low values were due to few attempts).
- For 26/1@15 the 2nd plan was better, so it was put first (14/14; the previous first was 11/12 with 2 hits).
- The 3 keys that stayed low were remade from a human model (record `20261129_191330.tssrec`, Yan & Yanyan).

| Key | New first plan (MAME, direction 0 / direction 1) | Previous first plan |
|---|---|---|
| 21/x@18 | 10/10 / 11/11 | 6/8 / 4/9 |
| 29/x@19 | 9/9 / 10/10 | 2/9 / — |

## Judging missed zako, and movement after giving up the perfect (2026-11-29)

**No firing without a target (Agent.has_target in tss_p2_agent.py)**
- When not running a plan, the agent fires only when there is a shootable object directly above the player (up to the shot's reach), including objects that enter within 12 frames.
- Shootable objects are zako, bubbles, orbs, reapers, sent attacks and bosses.
- This prevents shots fired between formations from hitting the next formation.

**Judging missed zako (_perfect_lost in tss_perfect_play.py)**

The perfect condition is "destroyed by explosions + 1 = appeared". While running a plan, it is judged impossible when either of these happens:
1. 2 or more zako disappeared other than by the chain (destroyed by shots, left the screen).
2. After detonation, no zako is destroyed by the chain for 45 frames, yet zako remain (or are still coming).

Once judged, the plan is abandoned and normal movement resumes ("perfect impossible ... back to normal play" is shown).
- Normal movement gives top priority to avoiding dangerous things (including remaining formation zako).
- If safe, it moves under remaining zako and fires (fires only when there is a target).

**Checks**
- Simulator: among 200 successful plans, 0 were wrongly given up. All 42 deliberately failed runs were detected (median 47 frames before the formation ended).
- Actual matches in MAME (700 seconds): the judgement triggered in 17 of 99 plans and normal movement resumed. 0 errors.

## Detonation deadline (2026-12-19)

**Problem**
- In the 2026-12-19 test play, a dodge sometimes kept the plan from firing its detonating shot, and the agent went on waiting for the
  broken plan without firing.
- It waited 120-300 frames past the planned detonation, and meanwhile the zako went below the player and escaped (formations 3/1@11, 5/0, 3/1@12).

**Detonation times (the library's `det_at`, `det_at_even`, `det_at_orb` and `det_at_fever`)**
- Each plan is run in the simulator from each character's start state, and the plan frame at which the first zako disappeared is stored
  per character, only for the characters that got the perfect.
  - `det_at`: normal formations.
  - `det_at_even`: run as a same-HP formation.
  - `det_at_orb`: orb plans (`orb_plans`) run as orb formations.
  - `det_at_fever`: plans of formations with bubble zako, run as Fever formations (the bubble zako come as normal zako) (2026-12-28).
- As at run time, shots are held back by the target's life (`_filter_fire`).
- The "detonate by killing ... at N F" in a plan's note is not used: plans made from human records sometimes count it from a different start.
- To build (after adding plans, measure only those keys again):

```
python3 tss_shot_targets.py det --rom twinspri.zip --bios neogeo.zip --jobs 3 [--keys 3/1,5/0] [--names det_at_fever]
```

**At run time (`_det_late` in tss_perfect_play.py; turned off by `--no-det-deadline`)**
- If there is still no detonation after "detonation time + 30 frames (`DET_GRACE`)", the plan is stopped and the agent moves on to
  clearing ("detonation check ... no detonation by t=..." is shown).
  - A detonation means $10D50F (destroyed by explosions) is above 0, or $10D50E (zako that appeared) is above the zako now present
    (a zako has disappeared).
- When a rescue delays shots, the deadline is delayed by the same amount.
- Same-HP formations use `det_at_even`.
- Orb formations use only `det_at_orb`. A normal plan used in an orb formation has no deadline (the orb changes the detonation time).
- Fever formations use `det_at_fever` (`DET_FEVER` below; before 2026-12-28 there was no deadline in a Fever).

**Checks (replays of 3 records from 12/18 and 12/19, going back to the recorded state every frame)**
- The deadline stopped a plan 16 times.
- In 11 of them, the actual match did not get the perfect either.
  - 3/1@11 stopped at t=103 (the actual agent gave up at t=202), 5/0 at t=226 (t=319), 3/1@12 at t=90 (t=361).
- The other 5 were perfects in the actual match. But in all of them the actual agent also gave up the plan (zako contact predicted,
  t=90-318), and the perfect came during clearing. The deadline never stopped a plan that went on to a perfect on its own.
- The first version wrongly stopped 2 plans where a normal plan ran in an orb formation. Orb formations now use only `det_at_orb`.

**The deadline in a Fever (`DET_FEVER`, turned off by `--no-det-fever`, 2026-12-28)**
- **Why**: in the test play of 2026-12-27 22:22 (from frame 15519, formation 11/1, in a Fever), a returned reverse attack blocked the first detonating shot.
  The agent then waited about 270 frames at the plan's last position without firing, because Fever formations had no deadline.
- **Detonation time**: `det_at_fever` is used in a Fever. With the normal formation's `det_at`, 91 plans that succeed would have been stopped by mistake (of 19,313 plan-character pairs).
- **With shots left**: the plan is not stopped at once when the planned time + 30 frames has passed, since the same plan can detonate with a later shot depending on the zako's HP.
  The rest of the plan is looked ahead up to its last shot + 30 frames (every 8 frames, `DET_FEVER_EVERY`), and it is stopped when it would not detonate.
- **During a one-shot move or a chain bridge**: no deadline, since they do not follow the plan's times.
- The check after a dodge (`COLLAPSE_CHECK` below) now works in a Fever too.
- `--no-det-fever` restores the previous behavior.

**Test** (with the clock stopped, to compare under the same conditions; previous / new version)

| | Hits on 2P | Bombs of 2P | Attacks sent | Per 1,000 frames | K.O.s of 1P |
|---|---|---|---|---|---|
| The 4 places where the deadline came into play and the formation 11 scene (200 runs) | 0 / 0 | 0 / 0 | 3079 / 3807 | 36.9 / 55.3 | 112 / 161 |
| 39 scenes that aimed at a zako that takes the orb x 8 kinds of start (312 runs) | 0 / 0 | 7 / 7 | 5672 / 5712 | - | 192 / 200 |
| 71 formations in which an orb came to 2P x 3 (213 runs) | 0 / 0 | 3 / 3 | 4572 / 4581 | - | 127 / 129 |
| 72 scenes in the middle of a round x 3 (216 runs) | 0 / 0 | 0 / 0 | 4362 / 4305 | - | 147 / 147 |
| Other scenes (bombs, hits, plan starts, corners and so on, 664 runs) | 4 / 4 | 166 / 166 | 7519 / 7541 | - | 232 / 232 |
- In the 5 scenes, none of the formations whose plan was stopped became a perfect when the previous version went on with the plan.
- **Replays of records** (15 records, 399,413 frames): the deadline newly came into play in 4 places. With `--no-det-fever` all replies are the same as those of the previous version, and the Japanese and English versions also reply the same.
- **Matches at the real pace** (24 each, 3,000 frames per match, `--workers 3`): no hits on 2P, no bombs by 2P and no errors with either version. 90 / 87 perfects, 1,682 / 1,694 attacks sent, 0.35 / 0.34 ms per reply on average. The deadline in a Fever never came into play in these matches (the difference in perfects comes from how the timing of the replies changes the play).

## Checking after a dodge that the plan still detonates (`COLLAPSE_CHECK`, `--no-collapse-check`, 2026-12-24)

In the play test on 12/24 (`20261224_021736`, from frame 20828, formation 15), the agent got back to the plan late after dodging attacks, and the shots it
fired on the way missed. It still followed the plan into the bottom left corner and waited there, got cornered by the zako coming down, and used a bomb.

- When going back to the plan after a dodge, and nothing has been detonated yet, the rest of the plan is looked ahead up to the detonation deadline (`det_at` above + 30 frames).
- If nothing detonates even after all remaining shots, and the deadline passes or the player is hit, the plan has collapsed.
  - If delaying the remaining shots by 6, 12, 18 or 24 frames gives a perfect, delay them and go on.
  - Otherwise give up the plan once the hit or the deadline is less than 60 frames away (`COLLAPSE_LEAD`), and clear the zako in normal play.
    If it is further away, check again every 8 frames (the next dodge may put it right).
- Not used for plans without a known deadline (fever formations, orb formations played with a normal plan, and so on).
- 1P does not dodge in the look-ahead, so it is run with full 1P life; otherwise 1P could be K.O.ed and every zako would vanish.

**Checked (simulator, against a 1P that does not dodge)**
- The formation 15 scene above (8 ways of starting): before the change, a bomb was used in 6 of them. After it, no bomb in any of them, and no hit.
- 97 scenes cut every 1500 frames from 5 records: the plan was given up 6 times. In 5 of them the version before the change did not get a perfect in that
  formation either (in the other one that version did not meet the same formation, so it cannot be compared). No hits, before or after.

## Stopping the plan earlier when there is no safe dodge (`RESCUE_CARRY_MIN`, `--rescue-carry`, 2026-12-26)

In the play test on 12/26 (`20261226_004029`, from frame 79141, formation 13), 2P used a bomb. After it was predicted that the plan would be hit in
22 frames, the plan went on while a move that keeps the perfect was searched for. When it was stopped 6 frames before the hit, there was no way out
(the simulator shows that there was one until 4 frames before the plan was stopped).

- **When to stop**: while the search is not finished, the plan now goes on only until **16 frames before the hit** (it was 6).
- **Resuming the search**: after running out of time, the search should go on from the next candidate in the next frame, but it started over almost
  every frame. Only one place to resume was kept, and it was lost when both kinds of rescue were checked in turn or when a frame checked twice.
  The place is now kept for each kind.
- `--rescue-carry 6` restores only the old time to stop.

**Checked (simulator)**
- The scene above (8 ways of starting, with the recorded inputs of 1P): before the change, a bomb was used in 7 of them. After it, none, and no hit.
  With only the search fixed, it was still 7.
- Matches between agents (12 starts x 2P as characters 5 and 6, 6000 frames each, 24 matches):

| 2P | before | 16 (used) | 12 |
|---|---|---|---|
| bombs used | 8 | 3 | 4 |
| hits taken | 0 | 0 | 0 |
| perfects per minute | 7.0 | 6.9 (−0.1 ± 0.4) | 7.4 (+0.4 ± 0.5) |
| attacks sent per minute | 99.5 | 99.9 (+0.4 ± 3.7) | 98.2 (−1.3 ± 3.1) |

- The differences in perfects and attacks are within the error. In the scene above, 12 stops just before the way out closes, so 16 was chosen to
  allow for late replies. Not tested in MAME.

## Checking whether the star coin was collected, and going to get it (formations 32-39, 2026-11-29)

**Checking collection**
- For each plan, the frame the star coin is collected in the simulator was found and put into the library as `star_by` (263 plans).
  - It is the latest frame among the 6 shifted starts. The spread was a median of 3 frames.
- In actual matches, from frame 12 after the formation appears, while the star coin has not been collected ($10D510 = 0), the perfect is given up and normal movement resumes when:
  - there is no star coin (did not appear, collected on the points face, left the screen).
  - it has not been collected 10 frames past `star_by`, and "going to get it" below cannot reach it either.
- Checked in the MAME demo:
  - Normal plans: 40/40 perfects, 0 give-ups.
  - Plans deliberately shifted so the star coin cannot be collected: gave up at once.

**Star coin movement (confirmed in the simulator)**
- For about 50 frames after the formation appears, it is being carried (state 2).
- After that it moves diagonally at 1 dot/frame ($80 in each direction) and bounces off walls. After more than 5 bounces it leaves and disappears.
- The face (points / star) switches every 40 frames (about frames 41-80 star, 81-120 points, 121-160 star, ...).

**Going to get it**
- It works when:
  - it has not been collected 10 frames past `star_by`.
  - the player dodged midway through the plan (left the plan's path).
- The coin's position, movement and bounces, and when the face switches (every 40 frames from a seen switch), are looked ahead 220 frames.
- The player heads to the earliest reachable position while on the star face (avoiding just after and just before a switch).
- It does not come closer than 12 dots to a coin on the points face (choosing a direction by looking 6 frames ahead), because collecting it on the points face does not pop the bubbles.
- Once collected, it returns to the rest of the plan.
- When something dangerous is near, the dodge/abandon judgement takes priority.
- Tried in the MAME demo with deliberately shifted plans: the star coin was collected in 33 of 44 attempts.
  - Before the measure of not approaching the points face, it was 21 of 84.

## Checking the HP of shot targets (2026-11-29)

A mechanism for formation zako that come out with reduced HP, e.g. early in stage 1.

**Finding shot targets (tss_shot_targets.py)**
- Plans were run frame by frame in the simulator, and for each shot the following was recorded:
  - the frame it was fired
  - the zako hit (number in order of appearance)
  - the HP before the hit
  - whether it is a bubble-popping shot
- These were put into all library plans (2,753) as `shot_targets`.
- Shots fired at close range that hit within the frame they appear are counted too.

```bash
python3 tss_shot_targets.py build --rom twinspri.zip --bios neogeo.zip --jobs 4
```

After adding plans to the library, run it again (only plans without `shot_targets` are processed).

**Per-character shot targets (2026-12-10)**
- The index of zako that appear at about the same time can change with the character.
  With the shot targets found with character 3, the agent could compare against the wrong zako's HP and hold back a shot it needed
  (with character 0, the current plan lost the perfect in 18 formations).
- Shot targets were found from each character's start state, and only for plans where they differ from the same check with character 3,
  they were added as `shot_targets_by_char` (`{"<character>": [...]}`). At run time, the agent's own character's list is used if there is one.
  In formations with even health and during fever, however, character 3's targets (`shot_targets`) are used (2026-12-11;
  `shot_targets_by_char` were found from the start of normal formations and do not fit these formations, whose zako appear in a
  different order, so many plans failed from the unshifted start; `tss_perfect_play.shot_char`). The same goes for orb formations
  (2026-12-11; shots do not affect the zako that became the orb, so the targets shift and 318 cases failed in the simulator.
  The 20 cases left after the fix were added to `orb_fail`).
- For the plans the agent picks first (938 keys), the successes from the unshifted start, summed over all characters but 3, went from 10,876 to 11,161
  (the 3 places that got worse — 22/1@13 for character 8, 5/0@14 and 21/1@17 for character 11 — keep character 3's shot targets).

```bash
python3 tss_shot_targets.py chars --rom twinspri.zip --bios neogeo.zip --jobs 4
```

**Check at run time**

When the plan is about to fire a shot, the zako targeted by that shot is examined, and the shot is not fired when:
- the zako is already gone.
- it is a bubble-popping shot but the bubble is already gone.
- the zako's HP is already at or below "the HP before the plan's hit − 1" (the target HP after the shot).

When a shot is skipped, "skip the shot at zako #..." is shown.

**Check (simulator, 120 plans)**

| Condition | Without check | With check |
|---|---|---|
| normal HP | 120/120 | 120/120 |
| HP of appearing zako reduced by 1 | 75/120 | **103/120** |

(How much HP is actually reduced early in stage 1 has not been checked yet. In the simulator, all zako were reduced by 1)

## Per-character checks (2026-11-29)

**Simulator starting states per character (perfect/char_bases/base_c<number>.tssrec)**
- States where 2P is that character were chosen from records, meeting these conditions:
  - at a frame boundary (program counter $492A)
  - 2P's player in the normal state ($105940 = 1)
  - a formation has already started ($10D509 ≠ $FF)
- 2P is switched to human control ($10597A = 1).
- Available now: characters 1, 2, 3, 4, 6, 7, 8, 10, 11, 12. For 0, 5, 9 there are no records of 2P in such a state yet.
- At first, states in the middle of a frame or at the start of a round (no formation chosen yet) were chosen, so inputs had no effect or no formation appeared. They were rechosen with the conditions above.

**How it is checked (tss_char_check.py run)**
- For each key, usable plans are tried in order (up to 4).
- If one succeeds from the unshifted start, it is also tried from starts shifted ±4 dots sideways, and the number of successes (0-3) goes into the plan's `chars`.
- Once a 3/3 plan is found, the rest of that key is not tried.

**Filling missing keys (tss_char_check.py fill)**
- For keys with no plan usable by that character, these were tried:
  - plans not yet tried
  - plans at nearby speeds that succeeded with that character (as is / time stretched)
- Those succeeding 2/3 or more were added as dedicated to that character (`for_chars`) (394 plans).
- For these, shot targets found with character 3 do not match, so the shot target check is not done (`shot_targets` is empty).

**Selection in actual matches (PerfectPlayer.char_ok)**
- 2P's character ($10D007) is checked.
- For checked characters (1, 2, 4, 6, 7, 8, 10, 11, 12), only plans that succeeded 2/3 or more with that character are used. For keys without such a plan, the perfect is given up.
- Character 3 and characters not yet checked (0, 5, 9) are as before.
- Example: for 12/0@12, characters 2, 8, 11 have no usable plan, so the perfect is given up (a scene where the player was hit in test play).

**Keys with no usable plan per character (out of all 938 keys)**

| Character | 3 | 1 | 2 | 4 | 6 | 7 | 8 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|
| No plan | 0 | 1 | 4 | 9 | 5 | 3 | 3 | 9 | 35 | 13 |

(Checked in the simulator only. 2P in the MAME demo is character 3, so other characters have not been checked in MAME yet)

```bash
python3 tss_char_check.py run --rom twinspri.zip --bios neogeo.zip --jobs 4
python3 tss_char_check.py fill --rom twinspri.zip --bios neogeo.zip --jobs 4
```

After adding plans to the library, run `run` again.

## Chasing and shooting remaining formation zako (Agent.chase_goal in tss_p2_agent.py, 2026-11-29)

When not running a plan (no plan, after giving up a perfect, etc.), the player moves to positions from which remaining formation zako can be shot.
- Target order: (1) zako that come within 24 dots of the player in the next 40 frames, (2) low zako (close to the player), (3) zako with little HP.
- Firing position: 0x1C00 (28 dots) below the zako. Horizontally, aligned with where the zako will be after the frames the shot takes to reach it.
- Zako below the lowest point the player can reach cannot be shot and are not targeted (just avoided).
- Safety comes first, as before. The player heads to the firing position only when there is enough gap to objects (the same mechanism as the next formation's waiting position).
- When there is a waiting position for the next formation (`--prep`), it takes priority.
- `--no-chase` disables it (back to the previous version's "just move below zako above").
- At the end, the statistics while not running a plan are shown as `[agent] normal play: {...}`.

**Tests in MAME (AI vs CPU, two 600-second matches each)**

| | Chase | `--no-chase` |
|---|---|---|
| share of time with zako remaining while not running a plan | **28-29%** | 41% |
| of which, share of time standing still | **40-43%** | 64-69% |
| hits while not running a plan | 2 | 0 |
| hits during plans | 8 | 7 |
| perfects | 86/137 (63%) | 89/147 (61%) |

- Remaining zako are cleared faster: the time zako remain fell to about two thirds, and the time spent standing still and firing fell sharply.
- There were 2 hits while not running a plan with chasing (in 1 of the 2 matches). With few matches the difference is unclear, but it may be getting too close.

### Causes of hits and what was fixed (2026-11-29)

The 30 frames before a hit are now shown (`[hurt] ...`), and this was investigated in MAME.
1. **Right after returning from a plan, the player stood still with an old move (main cause)**
   - While running a plan, normal movement (decide) is not called.
   - On the first 1-2 frames after returning, the remainder of the move chosen before the plan was used as is, without lookahead.
   - In the case found, right after giving up a perfect the player stayed still and was hit by a zako coming down toward it.
   - Now, if decide has not been called for more than 3 frames, the move is chosen again on the first frame (`RESUME_GAP`).
2. **Chasing zako coming down toward the player**
   - The target was where the descending zako would be, which put the target on that zako's path.
   - Now zako that come down fast toward the player are not chased and are left to avoidance (`CHASE_DIVE`).
3. **Moves toward the target lost on "room to the edge"**
   - Move candidates are compared at "where holding for 24 frames ends up", so directions toward a target near the edge were treated as going all the way to the wall and not chosen.
   - Now directions toward the target are compared by "the room at the target position", since the player stops at the target.
   - With this, the time standing still near remaining zako fell from about 40% to about 20% of the time zako remain.

In 20 MAME matches after the fixes (600 seconds each), there was 1 hit while not running a plan.
- It was a scene right after returning from a plan, surrounded by a fast attack (about 7 dots per frame) and zako. The lookahead had judged it would not hit.

## Shooting down the remaining zako to bring the next formation sooner (tss_zako_paths.py / Agent.clear_goal, 2026-12-16)

A formation is made of a few small groups of zako. For example formation 5 (direction 0) is a group of 4 red zako that move in a reversed N and a group of 4 green zako that come in from the right edge and fly straight at the player. The group movements (paths) are reused across formations (there are 32 path programs in the ROM; their address is stored at +$44 of the zako object).
These movements are tabulated in advance, and after missing a perfect, when a formation is broken, etc., the player moves to where the remaining zako can be shot and shoots them, so that the next formation comes sooner (the next formation starts about 20 frames after the zako of the current one are gone).

**The path table (perfect/tss_zako_paths.json.gz)**
- In the simulator, for scripts 0-35 x direction x speeds 8-20, the formation was spawned with the player held still at 8 places, and the position of each zako was recorded every frame.
- The paths relative to the spawn position are grouped by (speed, path, group direction, member) (4244 candidates, 616 KB).
- For paths whose movement depends on the player's position (16 of the 32), only the part up to where the records with different player positions split is used. Beyond it, the last movement is extended in a straight line.
- To rebuild: `python3 tss_zako_paths.py build --rom twinspri.zip --bios neogeo.zip --jobs 4` (`info` lists the contents).
- During a match, each zako's path since it appeared is checked against the candidates of the table, and the matching candidates give its future positions (ZakoPaths). In simulator tests with a moving player, over 99.9% of the positions looked up 10, 30 and 60 frames ahead matched exactly (90%, 88% and 85% of them could be looked up).

**When clearing happens**
- Only while no perfect plan is running (a formation without a plan, after giving up a plan, a formation whose plan was skipped for a charged shot, ...).
- While 1 zako is gone outside the chain (after the trigger) and the chain goes on, no shots are fired. However, if zako are expected to remain after the chain that continues from the blasts on the field now (the size, timing and power of the blasts applied to the zako's future positions from the table), the perfect can no longer be made, so the player shoots.
- It comes before the next formation's waiting position (`--prep`). Bosses, charged shots and shooting sent attacks still come first.
- Disable it with `--no-zako-clear` (the previous behavior: head for the next formation's waiting position, or chase and shoot the remaining zako if there is none).

**How the target and position are chosen (ZakoClear)**
- For each target, the first time it can be hit (the player reaches the zako's X at that time and the shot gets there). The shooting height is the current height, or $1800 or $2800 below the zako (up to $7800).
- It also checks that no other zako comes down onto the shooting position from a little before firing to a little after the hit.
- Zako destroyed by the blasts of destroyed zako (the chain) are followed too, and the target with the earliest expected end of the formation is chosen. A chain that also destroys the orb is favored a little.
- The position to head for is $1C00 below the target. The movement is chosen by the lookahead like the other goals (not getting hit comes first).
- A shot is fired only when the table shows that a shot fired now hits the target (press and release).

**Simulator tests (character 3; the whole agent running; mean frames until the formation ends)**

| Situation | Clearing | Chasing (no waiting position) | Waiting position (previous) |
|---|---|---|---|
| Broken formation (1 zako destroyed midway; 40 cases) | **192.3** | 210.5 | 240.8 |
| Formation without a plan (30 cases) | **156.9** | 177.5 | 281.9 |
| Check: broken formation (another 30 cases) | **192.6** | 202.8 | 229.4 |
| Check: formation without a plan (another 30 cases) | **169.1** | 188.9 | 269.0 |

- Hits were the same for all methods.
- The thinking time grew by about 0.5 ms per frame on average.

**Keeping the target (2026-12-17)**
- In match records, the goal X while clearing sometimes went back and forth every frame (e.g. $CC00 → $AF8A → $CC00). In the simulator too, in about 18600 frames of clearing, the goal X jumped by 16 dots or more about 380 times (total of 4 tests; about 100 of them because the target was destroyed), and went back within 3 frames 56 times.
- The cause was choosing the target anew every frame.
  - A target reachable with 0 frames to spare was chosen, so a small deviation of the player made it unreachable; the agent moved to another target and came back the next frame.
  - The expected end of the formation is set by the remaining zako that leaves last, so many targets have the same expected end and swap on a 1-frame difference in when they fall.
  - The hit time was also chosen anew every frame, so it changed with the player's movement and the chain's expected end moved by 20 frames or more.
- Now:
  - A new target must leave 2 frames to spare (`KEEP_SLACK`; if no time leaves that much, a time with less is still chosen).
  - The current target counts as reachable even 2 frames late (`KEEP_LATE`), and is kept while its expected end is within 8 frames of the best target's (`KEEP_MARGIN`; also when heading for an unreachable target).
  - The current target is scored with the better of the hit time chosen before and a newly chosen one.
- Simulator tests (the same 4 tests as above; 40 cases each):

| | Times the goal X jumped (excluding those because the target was destroyed) | Back and forth within 3 frames | Mean until the formation ends (mean of the 4) | Hits |
|---|---|---|---|---|
| Before | 282 | 56 | 176.3 | 48 |
| Keeping the target | 153 | 7 | 176.8 | 48 |
| + switch confirmation, shot slots | **52** | **3** | 178.1 | 48 |

**Switch confirmation and shot slots (2026-12-17)**
- Even with the target kept, the goal still went back within 3 frames at times. The current target crossed the reachable / unreachable border back and forth, or the chain's expected end jumped with changes in the prediction.
- Now:
  - The agent switches when another target has been the best for 2 frames in a row, or when the current target cannot be hit for 2 frames in a row (`SWITCH_CONFIRM`). Until then the previous goal is kept. When the current target is gone (destroyed or off the screen), the agent switches at once. Whether to fire is decided every frame, so no chance to fire is lost.
  - For the same target, the agent keeps heading for the position of the hit time chosen before if its expectation is within 8 frames of a newly chosen time. When heading for an unreachable target, the position swapped between two hit times every frame (all the remaining back-and-forth was this).
  - When both shot objects are in use, other targets do not use firing times before a shot vanishes at the top of the screen (Y $B000) (`SHOT_WAIT`). This is not used for the current target: the shots on the screen were fired at it and become free when they hit. Using it for the current target made the estimate jump each time a shot hit and freed its object, and the back-and-forth grew from 3 to 21.
- With 2 more tests (random seed 3), 6 tests in all, the results are below. The mean until the formation ends was 1.4 frames later over the 4 tests and the same over the 6 tests; we regard this as within the noise.

| 6 tests | Times the goal X jumped (excluding those because the target was destroyed) | Back and forth within 3 frames | Mean until the formation ends | Hits |
|---|---|---|---|---|
| Keeping the target | 230 | 13 | 176.6 | 76 |
| + switch confirmation (no shot slots) | 85 | 2 | 176.3 | 76 |
| + switch confirmation, shot slots | **79** | **3** | 176.6 | 76 |

## Luring parabolic attacks to the screen edge (Agent.observe / lure_goal, 2026-11-30)

**How sent attacks aim, as confirmed in the simulator**
- 60 states where an attack is stopped and waiting were taken from match records. Only the player's X was changed (left edge, center, right edge) and the game was advanced 160 frames.
- **All attacks of kinds 10 and 11 aim at the player's X.** Moving the player from the left edge to the right edge moves the attack's path by about 100 dots too, and it crosses the player's height at nearly the player's X (the random offset per attack is mostly ±12 dots).
- For kind 12, only 7 of 17 changed movement with the player's X.
- **The aim is decided at the frame the attack launches.**
  - An attack waits 27 runs (game logic runs; 297 of 366 in MAME) after appearing, then launches in a parabola.
  - If the player moves before launch, the landing position moves accordingly. Moving after launch does not change the landing position.
- Attacks the previous version treated as "flying straight" were actually parabolic too (constant horizontal speed, vertical speed decreasing by the same amount every frame).
- **So being at the edge only at the moment of launch diverts the landing position to the edge.** After that the player is free to move.

**Behaviour** (`--no-lure` disables it)
1. `observe` (every frame, also while running plans): records the frame each attack appeared and launched, and the player's X at launch (= the landing column).
2. When not running a plan, once the time until the next launch is at most "time to reach the nearer edge + 6", head to 10 dots inside the edge. Until then, do other things such as chasing remaining zako.
3. For 140 runs after launch, move to the position farthest from the landing column (no movement if already 28 dots or more away).
4. Safety comes first, as always. The priority is "next formation's waiting position (`--prep`) -> luring / moving away -> chasing remaining zako".

**Tests in MAME (AI vs CPU, four 600-second matches each)**

| | Lure | `--no-lure` |
|---|---|---|
| at launch, aimed X within 16 dots of the edge | **25-37%** | 6-15% |
| when attacks cross the player's height, within 16 dots of the player | **12%** (2 matches) | 20% (2 matches) |
| frames with an attack within 16 dots of the player (while not running a plan) | **96** | 194 |
| perfects | **187/266 (70%)** | 179/278 (64%) |
| plans abandoned for attacks | **24** | 34 |
| hits during plans | 13 | 10 |
| hits while not running a plan | 0 | 0 |

- Landing positions moved to the edges, and the time attacks spent nearby roughly halved. Plans abandoned for attacks decreased, and the perfect rate rose by about 6 points.
- Hits during plans are slightly more, but within the variation between matches (1-6 per match).
- Attacks that launch while a plan is running aim at the plan position (the player cannot move midway through a plan). The gap between formations is only 21-23 frames, shorter than the 27 runs until launch, so attacks that appear near the end of one formation launch during the next plan.
- Luring of reapers has not been made yet.

**Debug display**: with the environment variable `TSS_ATT_LOG=1`, the positions of sent attacks (`[att]`) and how moves are chosen while luring (`[lure]`) are shown. The `[agent] normal play: {...}` at the end of a match includes the number of launches (launch), of which aimed at an edge (launch_edge), the number crossing the player's height (cross / cross_near16 / cross_near32), and the distribution of runs from appearance to launch (wait).

## Diverting the aim of attacks launching midway through a plan (PerfectPlayer._aim_check / _aim_plan, 2026-11-30)

The gap between formations (21-23 frames) is shorter than the time from an attack's appearance to its launch (27 runs), so many attacks launch midway through a plan and aim at the plan position.
In 8 MAME matches, 53 of the 58 plans abandoned for attacks were due to these parabolic attacks (kinds 10-12).

**How the launch speed is decided, as confirmed in the simulator** (in recorded states, only the player position was changed, 5x2 ways)
- Horizontal speed = (aimed X − current X) / T. T is fixed per attack, about 50-80 frames.
- Vertical speed does not depend on the player position. Gravity is set so that it reaches the player's height after T frames.
- So if the player X at launch is off by d, the attack X τ frames after launch is off by d × τ / T (d at τ = T).

**Behaviour** (while running a plan; `--no-aim-dodge` disables it)
1. When an attack appears (including those that appear before the plan starts and launch midway), look ahead once with the game's routines, continuing the plan as is, until 110 frames after launch. This gives the player's path and the attack's path.
2. If the attack comes within 20 dots of the player, check the sideways shifts (left, right, up-left, up-right) allowed by the dodge table (`tss_dodge.py`) of 10 or 20 frames that finish at the moment of launch. Recompute the attack's path with the formula above and choose the one that gets farthest away.
   - Only shifts that end up 20 dots or more away and at least 6 dots farther than without shifting are used.
3. Press that direction from k frames before launch (no shots), then return to the plan. The display is `attack (slot N) launching at t=... would come ... dots near the plan (after shifting: ... dots): shift L for 20 frames`.
- Attacks with fewer than 11 runs left before launch (no time to shift) are left alone and handled by the existing "dodge and return to the plan".

**Tests in MAME (AI vs CPU, 600-second matches)**

Closest actual distance of attacks predicted to come near the plan position (2 matches each):

| | Shifted (55) | Prediction only, no shift (53) |
|---|---|---|
| median closest distance | **28 dots** | 19 dots |
| came within 12 dots | **3** | 6 |
| came within 20 dots | **18** | 28 |

Overall (4 matches each):

| | Shift | No shift |
|---|---|---|
| perfects | 192/297 (65%) | 200/319 (63%) |
| plans abandoned for attacks | **27** | 32 |
| hits during plans | **14** | 23 |

- Hits during plans fell by about 40%. The difference in perfect rate is within the variation.
- The prediction said that after shifting the attack would be 28-60 dots away. In reality it sometimes is not that far. This seems to be because the movement returning to the plan after shifting is estimated simply as "return to the original path in the same time".
- The lookahead is once per attack (130 frames). There were 0 errors during matches. Frames where thinking was not in time rose slightly, from 3-4% without shifting to 4-5%.

## Predicting reaper arrival (tss_p2_agent.death_arrival, 2026-11-30)

For each reaper, this computes **whether it reaches the player if the player stays at the current position, and if so after how many frames**.
`Agent.observe` computes it every frame (also while running plans) and puts it in `agent.death_info`. `--death-log` shows it.

**Usage** (when calling from other code)

```python
info = death_arrival(state)                  # staying at the current position
info = death_arrival(state, me=(x, y))       # staying at (x, y)
for d, r in zip(state.deaths, info):
    r["hit_t"]    # first frame of arrival (1 = next frame). None if it does not reach
    r["min_gap"]  # box gap at closest approach (internal units; 0 or less is overlap), r["min_t"] is that frame
    r["exit_t"]   # frame it leaves the field and disappears (None if not within 600 frames)
```

**How it is computed**
- Reaper movement is reproduced by `predict_deaths` (made by reading the game's routines).
  - Every frame, it turns by the turn speed toward the player (heading rounded to 32 directions) and advances by the movement speed.
  - Turn and movement speeds increase every 120 frames and each time a reaper disappears, and are shared among reapers.
  - Leaving the field makes it disappear.
- Reaching is decided by whether the hitboxes of the reaper and the player (computed from the sprite list table P ROM $040000) overlap.
- The time unit is game logic runs. Without slowdown, it is the same as screen frames.
- **While the whole game is stopped ($10BB40 = 1), reapers do not move either.**
  - This lasts 35 game logic runs (46-47 screen frames). It was the same in all 14 cases in MAME records.
  - The runs since the stop began are counted, and the reaper is kept still for the remainder in the prediction.
  - When $10BB40 = 3 (end of round), it is treated as not reaching.
- Checking 600 frames ahead takes 1-3 ms for 1-3 reapers.

**Comparison with the game's routines**
- States with reapers were taken from records of 2 MAME matches.
- The game was advanced 400 frames in the simulator (player pressing nothing) and compared with the prediction.
- States where the player was deflected by other objects and states where the round ended were excluded (173 states).

| | States |
|---|---|
| predicted to reach, and reached in the game | **163 (all arrival frames matched)** |
| predicted to reach, but the reaper disappeared first | 24 |
| reached in the game but predicted not to | **0** |
| neither | 5 |

The reasons for the 24 "the reaper disappeared first" are as follows; they cannot be known by prediction.
- The whole game stopped afterwards. This starts with the opponent's action and cannot be known in advance. Once, when the stop ended, the reaper turned into another object and disappeared (seen only once; the reason is not yet known).
- A shot the player had already fired destroyed a reaper with 1 HP left.

## Not starting a plan if a reaper would reach the player midway (PerfectPlayer._death_check, 2026-11-30)

When a formation starts and there is a reaper on your field, the following is checked before starting the plan (`--no-death-check` disables it).

1. **The plan's path**: `tss_plan_paths.py` runs every library plan in the simulator and writes the player position every 2 frames to `perfect/tss_plan_paths.json` (938 keys, 4 MB).
   - At plan start the player may be away from the waiting position. So the player is assumed to approach the path from the current position at the player's speed (per character).
   - Plans without a path are assumed to stay at the plan's start position.
2. **Reaper movement**: this path is passed to `death_arrival` as `me_path`. The reaper turns toward the moving player as it advances. Periods when the whole game is stopped ($10BB40) are accounted for.
3. If the box gap between the reaper and the player falls to 4 dots or less before the formation ends (+20 frames), **the plan is not started**.
   - The display is `a reaper (slot 1) would reach the player at t=51 along the plan's path ... — do not start the plan, stay safe instead`.
   - After that, normal movement takes over (avoid reapers, lure sent attacks to the edge, chase and shoot remaining formation zako).
- Reapers that newly appear midway through a plan are handled as before with "dodge and return to the plan" and "abandon if dangerous".

**Check in the simulator** (in states from MAME records with reapers, a formation was started and the plan run to the end, then compared with the prediction)

| | States |
|---|---|
| predicted to reach, and actually reached | **70** (predictions 2-10 frames early, due to the 4-dot margin) |
| predicted to reach, but did not | 13 |
| predicted not to reach, but reached | **1** |
| neither | 20 |

(16 states where the player hit something other than a reaper were excluded)

**Check against records**: in match records with reapers (without this check), formations started 5 times while a reaper was present.
- With this check, 4 of them would have been judged not to start.
- The 1 plan actually started (25/1@15) was abandoned at frame 12 when the reaper came within 14 dots. This check predicts "reaches at frame 3" and would not start it.

**MAME matches**: no reaper appeared in 4 matches of 900 seconds (reapers are rare in AI vs CPU). So there is no example yet of this check working in an actual match. 0 errors.

When you add or change library plans, rebuild the paths (keys whose plan contents changed do not use the path and are judged at the start position):

```bash
python3 tss_plan_paths.py build --rom twinspri.zip --bios neogeo.zip --jobs 4 --redo
```

## Plans added from human records of characters 1 and 2 (2026-11-30)

From records `20261130_223454.tssrec` (1P: character 1) and `20261130_223657.tssrec` (1P: character 2), plans were made for keys that had no usable plan.
- They were checked by tracing the human's movement from that character's simulator starting state (perfect/char_bases/base_c1, base_c2) (tried with 6 shifted starts).
- Mirroring was tried too.

| Key | Record | Traced successfully (perfects) | Plans added to the library |
|---|---|---|---|
| 22/1@8 (character 1) | mirror of 22/0@8 | 4/4 (6/6, 4/6, 5/6, 6/6) | 3 |
| 22/0@8 | same | 4/4 (all 6/6) | 3 |
| 13/0@8, 13/1@8 (character 2) | both directions (including mirrored) | 3/4 | 3 each |
| 21/0@19, 21/1@19 (character 2) | both directions (including mirrored) | 8/10 | 3 each |

The 18 added plans were also checked from other characters' starting states, and the success counts were put in `chars`.
- They are not used for characters not yet checked (0, 5, 9) that are slower than the character the plan was made with (`char_speed`).
- No shot target check (`shot_targets`), since these plans were not made with character 3.
- The paths used for the reaper check were rebuilt from the starting state of the character the plan was made with.

**Number of keys with no usable plan** (perfect/no_plan_by_char.md)

| Character | 3 | 1 | 2 | 4 | 6 | 7 | 8 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|
| before | 0 | 1 | 4 | 9 | 5 | 3 | 3 | 9 | 35 | 13 |
| now | 0 | **0** | **0** | 6 | 4 | 2 | **0** | 6 | 33 | 12 |

## Player speed and shot speed (P ROM tables, tss_speeds.py, 2026-11-30)

The P ROM has two tables side by side, per character ($10C007 / $10D007, 0-12). Both are 4 bytes per character: words for (normal, after touching a formation).

| Table | Address | Read at |
|---|---|---|
| player speed | $0E4CE | $01CC8C, $021542 (added to the internal coordinates every frame; diagonals add to both X and Y) |
| shot speed | $0E502 | $025330 (upward speed when a shot is fired, shot object +$0C) |

- After touching a formation (player object +$78 = 1; $105978 for 2P), the second value is used.
- The values (internal units/frame, $80 = 1 dot) are in tss_speeds.py.
  - The normal player speeds all matched the values measured from MAME records so far.
  - Character 5 is $140 / $90 (previously unknown).

**Reflected in the agent**
- `Agent` (tss_p2_agent.py): with RAM available, the player speed and shot speed are decided from the tables every frame (by character and whether after touching a formation).
  - Used for positions to chase remaining zako (frames for the shot to reach) and for the timing of luring to the edge.
  - Previously, a value learned from movement and character 3's shot speed ($2C0) were used.
- `PerfectPlayer` (tss_perfect_play.py): the current player speed (the slower one after touching a formation) is used in:
  - the calculation for getting the star coin, the speed of approaching the path in the reaper check, and the size of the shift for diverting aim.
  - dodging without --rom (previously fixed at $D0).
- The speed comparison when selecting plans (char_ok) still uses the normal values. Character 5 uses plans if it is not slower than the character the plan was made with (previously its speed was unknown and all plans were used).
- With --rom, the ROM tables are compared with the values in tss_speeds.py at startup. If they differ, the ROM values are used and a warning is shown.

## Plans added from human records of characters 4 and 6 (2026-11-30)

Plans were made from records `20261130_224124.tssrec` (1P: character 4) and `20261130_225029.tssrec` (1P: character 6) and added.
- 50 plans for 18 keys were added (the 3 with the most successes per key, including mirrored).
- They were checked with other characters too, and the success counts were put in `chars`.
- The paths used for the reaper check were made from the starting state of the character the plan was made with.

| Character | 3 | 1 | 2 | 4 | 6 | 7 | 8 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|
| keys with no plan (11-29) | 0 | 1 | 4 | 9 | 5 | 3 | 3 | 9 | 35 | 13 |
| now | 0 | 0 | 0 | **2** | **0** | **0** | 0 | **3** | 30 | 11 |

The remaining 2 keys of character 4 (19/0, 29/0) are speed 9 formations. The records had 19/0@19 and 29/0@14, so they were not filled.

## Characters 0 and 10 (2026-11-30)

- The speed tables are the same (player $100 / $80, shot $300 / $200).
- The program has 4 branches specific to character 10 ($2496C, $24A30, $27CEC, $2614A). The first 3 seem to be appearance, such as the color of created objects (+$20 = $E1). $2614A sets $x048 to 0 (7 otherwise). What that value is is not yet known.
- In the simulator, the 40 keys usable by character 10 were run from character 10's starting state, and compared every frame with the same run with only the character number set to 0 (player position, life, bombs, charge gauge, field objects, shots, 2P-side values $10D000-$10D0FF).
  - **All 40 keys were completely identical to the end.**
- So character 0 should be able to use the plans checked with character 10 (the "10" in chars) as is.
- However, this check only changed the character number midway through a round. Whether values decided by the character at the start of a round differ has not been checked (there is no starting state for character 0).

## Plans added from human records and records of slower characters (characters 0, 4, 7, 11, 12, 2026-11-30)

- Character 0 (record 20261130_231744): 6 keys such as 29/1@8, 31/0@10, 31/0@11. There is no starting state for character 0, so they were traced from the starting state of character 10, which has the same performance.
- Character 4 (record 20261130_230847): 19/0, 29/0 (and mirrored).
- Character 7 (record 20261130_225941): 15/0@8, 15/1@8.
- Character 11 (record 20261130_232315): 17 keys of formations 4, 10, 12.
- **Plans for characters 11 and 12 made from records of characters slower in both movement and shots**
  - Slower than character 11 are 0, 1, 3, 4, 5, 6, 7, 8, 9, 10; the same for character 12. Compared with the ROM speed tables.
  - Perfects of keys without plans and their mirrors were searched in all records so far (51, including 44 deleted records recovered from the git history).
  - The human's movement was traced from the starting states of characters 11 and 12 (`human`). When tracing failed, plans were searched using the human's method as a hint, aligning hit frames (`human+plan`).
  - Character 11: 102 plans for 22 keys; character 12: 20 plans for 7 keys. The 3 with the most successes per key were added.
- All added plans were checked with other characters too and put in `chars`. The paths used for the reaper check were made from the starting state of the character the plan was made with.
- Character 0 uses plans checked with character 10 (`PerfectPlayer.CHAR_ALIAS = {0: 10}`).

**Keys with no usable plan** (perfect/no_plan_by_char.md)

| Character | 3 | 0 | 1 | 2 | 4 | 6 | 7 | 8 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 11-29 | 0 | - | 1 | 4 | 9 | 5 | 3 | 3 | 9 | 35 | 13 |
| now | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | **11** | **8** |

## Formation 12: splitting by missed bubbles (tss_bubble12.py, 2026-11-30)

In formation 12, the first 4 zako come with bubbles: red (durability 1, sprite color value +$83 = $22), yellow (2, $32), green (3, $42), blue (4, $52).
- A zako's color is set by its durability: 1 red, 2 yellow, 3 green, 4 blue, 5 purple.
- Every plan pops the 4 bubbles in about the first 100 frames, and about 200 frames later **detonates by destroying the red (1st)**.

**What was investigated in the simulator** (for the 16 keys of 12/x plans in the library, bubble-popping shots were removed one at a time)
- **If the red bubble remains, detonation is impossible and there is no perfect.** The plan does not re-fire at the red, and continues without the formation ending.
- **If a non-red bubble remains, most still give a perfect.** The chain explosion from the detonation (10-30 frames after it) pops the bubble, and that zako joins the chain.
- Moving to pop non-red bubbles was also tried. Continuing the plan as is gave more perfects.

| Removed bubble | Without check: perfect / failed (hits) | With check: perfect / gave up / failed |
|---|---|---|
| 1st (red) | 5 / 11 (1) | 5 / 10 / 1 |
| 2nd (yellow) | 8 / 6 (1) | 8 / 2 / 4 |
| 3rd (green) | 13 / 3 | 13 / 0 / 3 |
| 4th (blue) | 7 / 8 | 7 / 0 / 8 |

("Failed" with the check: in actual matches, the missed-zako judgement `_perfect_lost` gives up afterwards. There were 0 hits)

**Behaviour** (`--no-bubble12` disables it)
- `tss_bubble12.py build` wrote the frames bubbles pop (`bubble_pops`) and the detonation frame (`trigger_at`) into the 12/x plans (110 plans).
- While running a plan, if the red bubble remains 30 frames past the frame the plan should have popped it, the perfect is given up and normal movement (evasion, clearing remaining zako) resumes.
  - The display is `bubble check at t=...: the red bubble (zako #1) was not popped ...`.
- When a non-red bubble remains, the plan continues as is.
- With `Bubble12.RECOVER = True`, the player goes to pop non-red bubbles (choosing directions at least 14 dots from zako). But in the test above it gave fewer perfects than continuing the plan, so it is not used by default.

## Plans added from human records of characters 11 and 12 (2026-12-01)

- Character 11 (record 20261201_034918): added 13/0, 13/0@10, 14/1@8, 21/1@15, 22/1, 28/1@8, 30/1@8, 35/0@8, etc. (44 plans, 20 keys).
  - 13/0@8, 13/0 and 31/0@8, which could not be traced, were searched using the human's method as a hint (6 plans, 4 keys). 31/0@8 became usable. 13/1 (the mirror of 13/0) failed the character 11 check. 13/0@8 was not found.
- Character 12 (record 20261201_040056): added 5/1@8, 12/0@8, 12/1, 21/0@10, 21/1@10, 29/0@10, 29/1@11, etc. (selected from 55 plans, 16 keys).
  - 31/1 is a speed 9 formation, and the record had 31/1@11, so it was not filled.

**Keys with no usable plan** (perfect/no_plan_by_char.md)

| Character | 3 | 0 | 1 | 2 | 4 | 6 | 7 | 8 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 11-29 | 0 | - | 1 | 4 | 9 | 5 | 3 | 3 | 9 | 35 | 13 |
| now | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | **2** (13/1, 13/0@8) | **1** (31/1) |

## Formation 12: plans that do not move to the screen edge after popping all bubbles (investigation stage, 2026-12-01)

- Most plans at speeds 8-13 come within 3 dots of the screen edge after popping the bubbles (they detonate from directly below the right-end column, X = $CE00). Plans at speed 14 and above stay 15-30 dots from the edge.
- At speed 9, keeping the human plan's bubble popping (up to 150 F), the 2 later waiting positions and the detonation X were searched within a range away from the edge (720 combinations, f12edge.py in the scratchpad).
  - 72 succeeded, and 46 of them stayed 32 dots or more from the edge in the later part.
  - But robustness to start position offsets (25 variations of ±8 dots) was 4/25, weaker than the current plan (14/25).
  - So they have not been put into the library yet.

## Formation 12: a method that stays away from the edge, and switching on remaining bubbles (2026-12-01)

**The human's method** (records 20261201_040056, 042530, 043258; characters 11, 12)
- After popping the 4 bubbles, **detonate by destroying a later zako without a bubble (6th-8th in order of appearance)**.
- After popping the bubbles, the player stays 14-31 dots from the screen edge. Previous plans (speeds 8-13) came within 3 dots.
- Plans at the recorded speeds 8, 9, 12, 15, 20 were traced from character 3's starting state. For speeds without records (10, 11, 13, 14, 16-19), plans at nearby speeds were time-stretched (all 6/6).
- These were marked `edge_safe` and put first in 12/x (78 plans).
- For most characters, these plans are chosen for 12/x. The distance to the edge is 14-28 dots.

**Splitting by missed bubbles** (tss_bubble12.Bubble12)
- This method tends to fail if even one bubble remains.
- So if a non-red bubble remains 20 frames past the frame the bubbles should all have been popped, the plan switches midway to the earlier plan (same key, usable by this character). The earlier plans join the chain more easily with a bubble remaining.
- If the red bubble remains, the perfect is given up (with either plan, the red does not join the chain and it fails).

Test in the simulator (16 keys of edge-avoiding plans, bubble-popping shots removed one at a time):

| Removed bubble | No switching: perfect / hit | With switching: perfect / gave up / hit |
|---|---|---|
| 1st (red) | 0 / 6 | 3 / 13 / 0 |
| 2nd (yellow) | 3 / 5 | 8 / 1 / 0 |
| 3rd (green) | 8 / 0 | 12 / 0 / 0 |
| 4th (blue) | 1 / 0 | 8 / 0 / 0 |

- Earlier it was written that "the red is the zako used for detonation"; that was wrong. In every plan, detonation uses a later zako without a bubble. A remaining red bubble causes failure because the red does not join the chain.
- In actual matches, formation 12 has not appeared yet, so the switching has not been tried.

## Formation 13: a method for slow formations (detonating with the 4th, 2026-12-01)

- In record 20261201_043258 (character 11), 13/0@8 and 13/1@8 detonate by destroying the 4th around frame 220. The previous method detonates by destroying the 1st around frame 190.
- Time-stretching the speed 8 plan, it succeeds up to speed 11 and fails at speed 12 (the 1st-detonation plan works up to speed 9).
- Usable with characters 1, 2, 4, 6, 7, 8, 11, 12. Not usable with characters 5, 9, 10. When the detonation is missed, zako come within 4-15 dots, not much different from the previous method (7-11 dots).
- Both methods were kept, and the choice is made by the per-character check results. Character 11 can now use 13/0@8 and 13/1 because of this method.

## Characters 5 and 9 (2026-12-01)

- There are no records of 2P playing characters 5 or 9 (no one controlled 2P), so their starting states were made from character 10's starting state with only the character number rewritten (perfect/char_bases/base_c5, base_c9).
  - It was confirmed that the player speed (5: $140, 9: $100) and shot speed (5: $300, 9: $380) follow the ROM tables.
- Plans were checked (tss_char_check.py run / fill), and missing keys were made using human methods in the records (57 files) as hints (58 plans).
- 5 and 9 were added to `CHECKED_CHARS`.

**Keys with no usable plan** (perfect/no_plan_by_char.md)

| Character | 3 | 0 | 1 | 2 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 11-29 | 0 | - | 1 | 4 | 9 | - | 5 | 3 | 3 | - | 9 | 35 | 13 |
| now | 0 | 0 | 0 | 0 | 0 | **8** | 0 | 0 | 0 | **15** | 0 | 0 | 0 |

## Measures against real-time delays and hits (2026-12-03)

The causes of the 5 hits 2P took in the 2026-12-03 test play (against Ria Til, 3 rounds) were investigated and fixed as follows.

1. **The rescue lookahead delayed replies** (main cause of hits 1-3). The rescue that looks ahead to the end of the formation before aborting took 184-612 ms
   each time. MAME's Lua waits for a reply only until `py_timeout` (0.05 s), so meanwhile it proceeded with the previous input, and input
   stopped for 6 or more frames.
   -> Added `--frame-budget` (default 0.03 s). The rescue checks up to this time per frame; if not finished, and the hit when following the plan is more than
   6 frames away, it continues the plan for one frame and checks the remaining candidates on the next frame (up to 0.6 s in total).
   `--frame-budget 0` is the same as before (no limit; for tests where the game waits for replies).
2. **Attacks falling fast straight down were noticed late** (hit 2). They were not judged dangerous until 40 dots (about 6 frames before).
   -> `--danger both` (default): in addition to within 40 dots, an attack that comes within 14 dots within 24 frames at its current movement is also dangerous.
   After noticing, lookahead checks whether continuing the plan gets hit, so the plan is not abandoned for attacks that do not hit.
   `--danger dist` is the same as before.
3. **Mashing while stunned was slow** (hits 4 and 5; the next attack came while stunned). A stun (player state 6) is shortened by
   4 frames per newly pressed button, but previously only the shot button was pressed 3 times every 6 frames.
   -> While stunned, "up, left, A" and "down, right" are pressed alternately every frame (bomb is not pressed, since it would fire at the moment of recovery).
   Simulator comparison (a stun with 177 remaining): nothing 55 frames (hit again meanwhile), this pattern 16 frames.
   The usual lookahead is also skipped while stunned. `--no-stun-mash` disables it.
4. **After the sideways move that diverts aim, the return was delayed and the player touched a zako** (hit 3).
   -> The safety check of the sideways shift is also done with the shift extended by 4 frames (in case replies are late).

MAME tests (vs Ria Til CPU, reply wait up to 0.05 s as on real hardware, 3 random seeds; values before the fixes in parentheses):

| | Hits / 10 min | Rounds | Perfects by plans |
|---|---|---|---|
| seed 101 | 0.8 (12.6) | 11 wins 0 losses (8 wins 3 losses) | 93 (94) |
| seed 202 | 2.5 (5.8) | 10 wins 0 losses (7 wins 1 loss) | 98 (89) |
| seed 303 | 4.0 (5.2) | 9 wins 0 losses (10 wins 0 losses) | 97 (93) |
| total | 2.4 (7.9) | 30 wins 0 losses (25 wins 4 losses) | 288 (276) |

Stuns went from 7 (37 frames on average) to 1 (24 frames).

## Reducing the number of lookaheads and the data handoff (tss_p2_agent.py, 2026-12-03)

To reduce reply delays further, the lookahead of normal movement (when not running a plan) was changed as follows.

1. **Stretch the replan interval when safe** (`Agent.REPLAN_SAFE` / `REPLAN_MID`). Previously 9 directions were looked ahead every 3 frames.
   - If the previously chosen move really does not hit for 24 frames and the box gap is 12 dots or more, choose again every 6 frames;
     if 6 dots or more, every 4 frames (otherwise every 3 frames as before; every frame when boxes get close).
   - But when a new dangerous object (non-zako: reaper, sent attack, boss and its bullets, bubble, orb) appears,
     or the goal position (next formation's waiting position, attack luring position, chased zako) moves more than 8 dots, choose again at once.
   - In a test play record (12000 frames), lookaheads in normal movement fell from 1708 to 1145 (-33%), and lookahead candidates including the plan side from 18078 to 13010 (-28%).
   - **2026-12-04: disabled by default** (`REPLAN_SAFE = 0`; every 3 frames as before). In MAME tests
     (3 random seeds), hits per 10 minutes rose from 2.4 to 4.1-4.5, and reply delays did not fall as much as expected.
2. **Pass RAM to worker processes through shared memory** (`--workers 2` or more). Previously the 64KB RAM was copied and sent per candidate
   (about 590KB / frame for 9 candidates). Now it is put in shared memory once per frame.
   One lookahead of 9 directions: 20.8 -> 15.8 ms with 2 worker processes, 17.3 -> 12.7 ms with 3 (about 30 ms without workers).
3. **`--workers 1` is now treated the same as no workers**. One worker process cannot parallelize and is only slower due to the handoff
   (35 ms vs 29.5 ms). With 4 or more CPU cores, about `--workers 3` is recommended.

(2026-12-26: `--workers` now works differently: N processes, the agent itself included, share the evaluation in C. See "Thinking about the
next state in the idle time, and sharing the evaluation among several CPU cores" below.)

## Hits in the 2026-12-04 test play and what was fixed

In a test play (against Ria Til), 2P was hit twice.

### Contact with the boss (record 20261204_001811, frame 20275)

The waiting position of the next formation's plan was in the path of a boss coming straight down. After the plan started, the danger was noticed and "dodge down for 20 frames
and return to the plan" was chosen, but returning to the plan moved toward the top right (toward the boss), and with no escape at the bottom of the screen the player was hit.

- **Verifying dodges** (`PerfectPlayer._verify_dodges`): the 24-frame lookahead for choosing a dodge assumed the player "stops" after dodging
  (only the last 4 frames after returning to the plan were seen). Now, for each dodge candidate, the actual movement of dodging and returning to the plan
  is looked ahead for "dodge length + 16 frames", and only those that do not get hit are chosen. Replaying this record, the
  dodge-down option is discarded, and the plan is abandoned 36 frames before the contact, switching to normal evasion.
- **Checking the boss** (`PerfectPlayer._boss_check`): before starting a plan, when the boss is on your field, the planned movement is
  looked ahead to the formation end + 20 frames (at most 200 frames), and if the boxes of the boss body (kind 20) or damageable parts (21)
  come within 6 dots of the player's box, the plan is not started (treated like the reaper check `_death_check`).
  In this record, of the 4 plans while the boss was present, only the one that got hit is no longer started. `--no-boss-check` disables it.
- When following the plan is predicted to get hit within 6 frames, the time-consuming rescue lookahead is skipped and normal evasion takes over at once.

### Reaper and attack (record 20261204_003011, frame 41710)

While the whole game was stopped for about 40 frames, every direction was predicted to "get hit after movement resumes", and every frame the lookahead went as far as
moves that change direction midway (41 variations), delaying replies. The bomb decided right after movement resumed was input 3 frames late,
on the same frame as the hit.

- **While stopped** (`Agent.FREEZE_KEEP`): while neither the player nor objects move, a move chosen once (a sequence covering the rest of the stop and after movement resumes)
  is used in order without lookahead, and chosen again only when fewer than 8 frames remain. Replaying this record, slow frames while stopped
  (over 50 ms) went from 17 to 1.
- **Advancing the move sequence**: the chosen move sequence is advanced by the number of game logic runs (`$10BB0A`), not the number of times `decide` was called
  (on slowed-down frames and frames skipped due to late replies, the sequence had drifted from the game).
- **Bomb decision** (`Agent.DANGER_BOMB`): bombing when every direction is predicted to get hit within 3 frames was changed to
  within 5 frames (to cover reply delays). `--bomb-frames 3` is the same as before.

MAME tests (2026-12-04; vs Ria Til CPU, reply wait up to 0.05 s, total of random seeds 101, 202, 303;
values for the version before this chapter's fixes in parentheses; hits exclude the change of the life display at game start):

| | Hits | Plans | Perfects by plans (success rate) | Frames with late replies | Bombs |
|---|---|---|---|---|---|
| this version | 9 (6) | 409 (459) | 252, 61.6% (288, 62.7%) | 2315 (4626) | 11 (12) |

The boss check prevented starting a plan 12 times (out of 22 checks). With few hits, this test alone does not show a clear difference.

## Breakdown of lookahead time, and speedups (2026-12-04)

### Measurement

Two test play records (20261204_001811, 20261204_003011; about 48000 frames in total) were replayed with the measuring build
(`FS_PROFILE=1`; see README_fastsim.md).

- About 96% of the time of frames where the agent thought was inside the C lookahead (`Core.run`). Of that, converting each frame's object list to Python
  values was about 2%, calling the input functions 1-2%, and the rest 68000 execution. Outside C (Python evaluation, etc.) was about 4%.
- One lookahead frame is about 20,000 68000 instructions, about 180 microseconds.
- About 58% of the 68000 instructions are display processing (sorting objects into display order `$0021B0` 12%,
  sprite display `$002FF0`-`$003F90` 40%, color processing `$004674`- 7%). Object processing itself (`$002238`) is
  about 3%; there are also hit checks and the movement routines of each object.
- Frames over 50 ms did on average 11-12 lookaheads per frame (about 300 frames' worth).

### Changes

1. **Cut off the lookahead of a candidate when it gets hit** (`STOP_ON_HIT`; `--no-stop-on-hit` disables it). In candidate evaluation
   (`score_candidate`), the lookahead stops at the frame 2P's life drops. Evaluations of candidates that are not hit are exactly the same as before.
   For candidates that are hit, the hit frame is the same, and minimum gap etc. become values up to the hit (only the order among candidates hit on the same frame
   can change).
2. **Stop checking the address after every instruction** (`_tss_fastsim.c`; see README_fastsim.md).
3. **Pass inputs in bulk**: the candidate input sequence and 1P's input are passed as a sequence and an integer, not as Python functions.
4. **Profile-guided build** (PGO): Linux only. It could not be used for the Windows `.pyd`.

### Results

Time of one evaluation of the 9 direction candidates (120 states chosen from these records, fastest of 5 runs):

| | Ordinary states (every 97 frames) | Delay-prone states (frames over 30 ms in replay) |
|---|---|---|
| before | 35.2-35.8 ms | 37.3-38.6 ms |
| 2 (no per-instruction address check) | 33.8-33.9 ms | 36.6-38.3 ms |
| 2 + 4 (PGO) | 31.1-34.0 ms | 34.5-37.6 ms |
| all of 1-4 | 29.0-30.6 ms | 30.2-30.7 ms |

Replaying the 2 records (4 running at once, so slower than reality), frames over 50 ms went from 686 to 246 and from 347 to 118,
and frames over 100 ms from 62 to 32 and from 50 to 33. The number of plans started (99 and 34) was the same.

The Windows `.pyd` includes 1-3 but not 4 (PGO).
Skipping the display processing in the lookahead could make it much faster still (not implemented; it needs confirmation that the results on 2P's field
do not change).

### Skipping display processing (2026-12-04, continuing the measurement above)

The display processing, which made up about 60% of lookahead instructions, is now skipped in the lookahead (see "Skipping display processing" in README_fastsim.md;
`--no-skip-display` disables it). The lookahead results are the same as without skipping.

| | Ordinary states | Delay-prone states |
|---|---|---|
| all of 1-4 (previous version) | 29.2 ms | 30.0 ms |
| + skipping display processing | 15.5 ms | 16.0 ms |

The candidate evaluation results were exactly the same as the previous version for both sets of states. Replaying the 2 records (4 at once), frames over 50 ms
went from 650 and 396 with the version before this chapter's changes to 41 and 38, and frames over 100 ms from 59 and 53 to
11 and 1. The number of plans started (99 and 34) was the same.

## Plan input timing, and states in the middle of the logic (2026-12-04)

### Plan inputs were one frame late (`plan_bits`, `--plan-lead`)

The input the agent returns in a state (after plan frame t) takes effect in the game from the next logic run (frame t + 1).
When plans were made and checked in the simulator, "the controller's frame-u input takes effect on frame u", so until now plans
ran one frame late at run time (two frames after slowdown, etc.). Faster characters miss more.

- In state t, the agent now returns the controller's frame t + 1 input (`PerfectPlayer.PLAN_LEAD = 1`; plan execution and all
  lookaheads: dodges, rescue, boss and aim checks). `--plan-lead 0` restores the previous behaviour.
- The state where the demo writes the formation is plan frame 0. It used to return 0, dropping the frame-1 input; it now returns
  the frame-1 input (the same as the "first group not out yet" state in a normal match).

MAME demo (no interference; 2-6 tries per key):

| | before | this version |
|---|---|---|
| character 5, all 938 keys (`--plan-lead` only) | 5213/5682 (91.7%), 83 keys below 80% | 5574/5812 (95.9%), 42 keys below 80% |
| character 3, 161 keys | 890/977 (91.1%) | 1011/1018 (99.3%) |

Of the 12 character-5 keys that got worse, 6 are because the shot-target records (`shot_targets`) were made with character 3's
start state; character 5's shots have a different speed and hit different zako (not handled yet).

The character-5 start state (`perfect/char_bases/base_c5`, character 10's state with the number rewritten) gave the same simulator
results as a state from a real character-5 record for 248 of 250 plans.

### Do not think on states in the middle of the game's logic (`MID_LOGIC_SKIP`, `--no-mid-logic-skip`)

This caused the hit at frame 37147 of the test play (record 20261204_213313, 2P is character 3). During slowdown, while the logic
ran once every 2 frames, every other state arrived in the middle of the logic (the PC outside the next-frame wait loop
`$00492A`-`$00492F`). Lookahead from the state at frame 37143 (PC `$0037E4`) did not advance (objects stayed still), so the agent
judged that no direction gets hit, left the only escape route (down-left) and hit a bubble zako. The K.O. at frame 37177 came from
the reaper during the following uncontrollable period (bombs do not work then); after the first hit it could not be avoided.

- On states in the middle of the logic, the agent does not think and keeps the previous input. The reply to such a state is
  overwritten by the reply to the state at the end of the same logic run.
- In this record about 30% of the in-game states were in the middle of the logic, and lookahead got stuck on about 6% of them.
- Replaying this record, the agent keeps choosing down-left at frame 37144 as well. Running the agent in the simulator from there
  (1P idle), it was not hit for 100 frames.

## Starting formations the same way as a real match (`tss_perfect.NATURAL_START`, 2026-12-04)

In the 2026-12-04 test play (record 20261204_213313), the agent (character 3) failed formation 5/0 both times
(3 of 8 by explosion). The plan succeeds in the demo. The demo and a real match started formations differently in two ways.

### Difference 1: the groups after the first come out one frame later

- The demo and the simulator put out a formation by writing it into RAM (`Env.start_script`, `PerfectPlayer._inject`).
- In a real match the game sets the script state `$10D50A` to 2 when it picks the next formation, and loads the script on
  the next frame (`$02AF42`). It runs up to the first group within the load frame, so the script counter `$10D500` runs one
  step (the speed value) behind the written start. The first group moves the same, but **the groups after it come out one
  frame later**.
- In 8 match records, 49 2P formations that started with an empty field were run from the state just before and compared
  (states with the same game logic count `$10BB0A`, up to 40 counts later). The script counter matched the record in 47 cases
  with a start loaded by the game itself, and in none with the written start. Of the 2 that did not match, one start had
  9 slowdowns in those 40 counts; the cause of the other (script 13) has not been checked.

### Difference 2: the first 8 formations of a round can be "same-HP formations" (`$10D512`)

- `$10D512` is a flag set only for the first 8 formations when some conditions hold at the start of a round (remaining count
  `$10D511`; P ROM `$02ACC6`, `$02AE9E`). While it is set, no bubble zako come out and all the zako of a group get the same HP
  (`docs/zako_and_blasts.md`).
- It was set in 166 (15%) of 1077 formations in the match records. **The 5/0 that failed in the test play was such a formation
  (the first formation of the round).**
- The library plans are for normal formations (`$10D512` = 0). For the checks and the choice in same-HP formations see "Plans for same-HP formations" below.

### What was changed

- `tss_perfect.script_start`: the written state is made identical to that state of a real match.
  - Scripts whose first wait is 0: the same as the state before loading (script position at the first group, counter =
    -speed). The game puts out the first group on the next frame. The same for the special bubble formations 32-39, whose
    first group is empty (the game also puts out an object in slot 30 in the load frame).
  - Scripts whose first wait is not 0: the same as the loaded state (the same as the old write).
  - In both cases `$10D512` = 0 (a normal formation).
  - In the simulator, for all 240 combinations of script (0-39) x both directions x speeds 9, 14, 20, the 2P objects and
    formation values matched a start loaded by the game itself for 300 frames.
- Used both by the simulator's `Env.start_script` (all tools that make or check plans, paths, shot targets and dodge
  tables) and by the MAME demo write (`PerfectPlayer._inject`, `Practice1P._inject`). `NATURAL_START = False` gives the old write.
- In a normal match, the plan frame is now decided by the script's first wait (0: the loaded state is plan frame 1;
  otherwise plan frame 0). It used to be decided by whether the first group is out (`$10D50D`), which was one frame off for
  scripts 32-39, whose first group is empty.
- Remaining difference: for scripts whose first wait is 0, the simulator and the demo use the plan's input for frame 0->1,
  but the agent in a real match notices the formation in the plan-frame-1 state, so that frame keeps the waiting input.
  Checking all plans of character 3 both ways, 38 of 3682 plans gave a different result. Character 3's "chars" is the
  number of successes in both (the smaller).

### Result of re-checking the library

All keys and all plans (3682, excluding star-coin and hit plans) were re-checked with the new start, from the starting
states of 12 characters (the waiting position and +-4 dots horizontally; success = perfect without a hit in at least 2 of 3).
The list is in `agent_jp/perfect/natural_start_check.md` (Japanese).

- "chars" was set again for every usable plan. Character 3's result is also stored as "3" (from `perfect/base_state`).
- **Character 3 was added to `CHECKED_CHARS`.** Plans added from human records of character 1 and others are also used if
  they succeed for character 3 (they used to be excluded by the player speed `char_speed`).
- In 147 keys, the plans that succeed for character 3 were moved to the front (the order within each group is unchanged),
  because the dodge table (`tss_dodge.py`) is made for the first usable plan of a key.
- For the 19 keys where no plan succeeded for some character (0/1@11, 3/0@12, 4/1@16, 5/0, 8/0@11, 8/x@13, 19/x@8,
  20/x@18, 22/x@13, 22/x@16, 24/x@8, 26/0@20, 32/1), a copy of a plan of the same key delayed by 1-3 frames was added
  (`source: "shift"`, `shift`). The groups after the first come out one frame later, so delaying makes them match.
  In 22/1@16 the added plan succeeds for character 3, so it was put first.
- Shot targets (`shot_targets`), paths (`tss_plan_paths.json`) and dodge tables (`tss_dodge_profiles.json`) were rebuilt
  with the new start. No key in the dodge tables has a plan that fails by itself.

Keys (of 938) where the plan the agent picks succeeds with the same start as a real match:

| Character | Old picking, old library | This version |
|---|---|---|
| 3 | 921 | 938 |
| 1 | 920 | 938 |
| 2 | 927 | 938 |
| 4 | 926 | 938 |
| 5 | 917 | 938 |
| 6 | 926 | 938 |
| 7 | 923 | 938 |
| 8 | 925 | 938 |
| 9 | 923 | 938 |
| 10 (also 0) | 922 | 938 |
| 11 | 918 | 938 |
| 12 | 921 | 938 |

(Character 3's "old" count includes the frame 0->1 with the waiting input. No key had no plan, before or now.)

### MAME demo (new write)

20 keys were tried with the plan the agent picks in a real match (7-11 tries per key, 158 tries in all). **All were perfect**
(tries in which the round ended are not counted).

| Character | Keys |
|---|---|
| 3 | 22/1@16 (added plan), 12/0, 12/1@11, 13/1@15, 13/1@17, 21/0, 21/1@15, 29/0@12, 15/0, 5/0@8 |
| 11 | 20/0@18, 5/0, 8/0@11, 24/1@8 (added plan) |
| 9 | 8/0@13, 4/1@16 (added plan), 19/0@8, 22/0@16 |

### Plans for same-HP formations (`$10D512` = 1) (2026-12-04)

**Agent behavior** (`PerfectPlayer.EVEN_PLANS`)
- When a formation starts with `$10D512` = 1, the agent picks a usable plan by each plan's `"chars_even"` (the result
  checked as a same-HP formation, same form as `"chars"`). If there is none, it gives up the perfect. The log shows
  `same-HP formation ($x512 = 1)`.
- Moving ahead to the waiting position of the next formation picks the same way. Whether the next formation is a same-HP
  formation is decided by `$10D512` if the game has already selected it, otherwise by the remaining count `$10D511` being
  non-zero (never set for the bubble special formations 32–39).
- The check for missed bubbles in formation 12 (`tss_bubble12`) is not used, since there are no bubbles.
- With `EVEN_PLANS = False`, the normal-formation plans are used as before.
- Demo: `tss_p2_agent.py --perfect-demo --perfect-even` puts out formations as same-HP formations
  (`tss_perfect.script_start(..., even=True)`, `Env.start_script(..., even=True)`).

**How it was checked**: all plans were checked as same-HP formations from the start states of the 12 characters (otherwise as
above). The shot check at run time (`_filter_fire`) is included as in the agent. Since it skips shots at a zako whose HP is
already lower or whose bubble is gone, success grows a lot (character 3: 2313 plans without the check → 2941 with it, of 3701).

**Added plans**: for the (key, character) pairs with no successful plan (625 pairs), time-shifted plans of the same key,
plans of near speeds and mirrored plans of the other direction were tried, and 86 plans were added to 77 keys
(`source: "even"`, `even_from`; appended at the end of the key, so the choice in normal formations does not change).
The shot targets (`shot_targets`) of the original plan are used, with times adjusted. A search in the simulator
(14 waiting positions) found no plan for the remaining keys.

**Plans added from a human record** (2026-12-05): from a record of a human playing character 0 on same-HP formation 12 put
out with HP-SAME of the modified trainer ROM (see "practice MOD menu" above) (`rec/20261205_033850.tssrec`; 46 formations, 13 perfects
on 1P, all with `$10C512` = 1), 13 plans were made with `tss_human_ref.py replay` run as same-HP formations (`Env.start_script` with
`even=True`). All 13 succeed when traced (shifted starts 6/6). They were checked for the 12 characters (`chars_even`) and appended to
6 keys (12/0@8, 12/0@10, 12/0@16, 12/1@8, 12/1@10, 12/1@16) (`source: "human"`; they fail in normal formations for every character, so
`chars` is all 0 and they are not used in normal formations). The method waits for the groups without bubbles and blasts by killing the
8th or 9th zako with 2–3 shots.
In the same way, 27 plans were made from a character 1 record (`rec/20261205_034657.tssrec`; 69 formations, 27 perfects on 1P)
(26 traced, 1 searched from the human play; all with shifted starts 6/6), and appended to 10 keys (12/0@8, 12/0, 12/0@10, 12/0@16,
12/1@8, 12/1, 12/1@10, 12/1@11, 12/1@14, 12/1@16) (all fail in normal formations for every character).
From a character 11 record (`rec/20261205_035748.tssrec`; 34 perfects on 1P, formation 12 at speeds 8–16 and formation 21 at speeds
9–16), 29 plans (29 traced; the 4 that could not be traced were not found by the search either) were appended to 14 keys. Many plans
traced from the character 3 start state failed for character 11, so they were also traced from the character 11 start state
(`perfect/char_bases/base_c11.tssrec`), and 1 plan that reduces the characters with no plan (12/0, characters 11 and 12) was added.
21/1@11, 21/1@13 and 21/1@14 could not be traced from the character 11 start state (they fail in the simulator), so character 11 still
has no plan for them.
Further, from a character 3 record (`rec/20261205_040414.tssrec`; formation 12 at speeds 11–14, 14 perfects) and a character 2 record
(`rec/20261205_040707.tssrec`; formation 12 and formation 21/0 at speeds 8–20, 37 perfects), 14 + 34 plans were traced (37 more from the
character 2 start state). Only plans that reduce the characters with no plan were added: 2 plans for 12/1@12 and 12/1@13 (from the
character 3 record; both succeed for all 12 characters). The other keys already have a plan for same-HP formations.
From a character 4 and 5 record (`rec/20261205_041406.tssrec`; switched from character 4 to 5 with the practice menu; 16 perfects),
16, 15 and 12 plans were traced from the character 3, 4 and 5 start states, and 2 plans that reduce the characters with no plan were
added: 21/1 (character 4 record, F9757; 2 of 3 for character 11, 3 of 3 for the others) and 21/1@10 (character 4 record, F4298, traced
from the character 4 start state).
From a second character 11 record (`rec/20261205_041826.tssrec`; formation 21/1 at speeds 9 and 11–14 and 12/1@10; 11 perfects),
2 plans were added: 12/1@10 (F6844, traced from the character 3 start state) and 21/1@14 (F6162, traced from the character 11 start
state); both succeed for all 12 characters. For 21/1@11 and 21/1@13, the plans traced from the character 3 start state reach the perfect
but get hit from the character 11 start state (`perfect/char_bases/base_c11.tssrec`). In that start state something other than the
formation 21 column (an object on route `$033B0A`) passes the player's position; the formation 21 movement itself is the same.
From a character 12 record (`rec/20261205_042245.tssrec`; 4 perfects, 12/1@8 twice), 12/1@8 (F4440, traced from the character 12 start
state; succeeds for all characters except 4, 6 and 11) was added.
From a third character 11 record (`rec/20261205_043132.tssrec`; 21/1@11, 21/1@12 and 21/1@13; 9 perfects), 21/1@13 (F5273, traced from
the character 3 start state; succeeds for all 12 characters) and 21/1@11 (F3052, traced from the character 11 start state; succeeds for
all characters except 4) were added, so no key is left without a plan.

**Height for luring formation 21 (the rising column of 8)**: the column leader rises (route handler `$02FE72`) and starts circling when it
reaches Y = `$9800` (`$02FEAE`; frame 146 at speed 11, 179 at speed 9, 115 at speed 14; X = `$BC00` for 21/1, `$AC00` for 21/0). While it
circles, on the frame the direction to the player (`$029754`) falls within 90° of the leader's heading, it passes that heading to the
other 7 and moves straight. If, on the frame circling starts, the player is already level with the leader (Y ≥ about `$9800`) on the inner
side, straight up (heading `$2000`) is chosen on that frame and the column leaves off the top of the screen (simulator, 21/1@11 with
X = `$A400`: arriving at Y = `$9800` or `$9C00` before frame 146 sends the column up and away; arriving later makes it turn toward the
player at frames 195–207. At Y = `$9400` or lower it turns whenever the player arrives). When the lure position is high, entering it
after circling has started still pulls the column in.

Keys (of 938) where the plan the agent picks succeeds in a same-HP formation (simulator):

| Character | Before (normal plans) | After the 86 plans | After also the 79 plans from human records (characters 0, 1, 11, 3, 4, 12) (this version) | No plan (gives up the perfect) |
|---|---|---|---|---|
| 3 | 835 | 932 | 938 | 0 |
| 1 | 833 | 928 | 938 | 0 |
| 2 | 828 | 924 | 938 | 0 |
| 4 | 828 | 924 | 938 | 0 |
| 5 | 835 | 923 | 938 | 0 |
| 6 | 844 | 927 | 938 | 0 |
| 7 | 833 | 931 | 938 | 0 |
| 8 | 823 | 922 | 938 | 0 |
| 9 | 827 | 927 | 938 | 0 |
| 10 (and 0) | 846 | 927 | 938 | 0 |
| 11 | 820 | 916 | 938 | 0 |
| 12 | 831 | 922 | 938 | 0 |

- Keys with no plan: none (every one of the 938 keys has a same-HP plan for all 12 characters).
- In a same-HP formation 12 there are no bubbles and all zako of a group have HP 1. In the earlier human records, same-HP
  formation 12 was perfected 0 of 6 times (formation 21: 2 times, at speeds 18 and 20).

**MAME demo** (`--perfect-even`, the plan the agent picks)

| Character | Key: perfects / counted |
|---|---|
| 3 | 5/0 (the formation that failed in the test play) 7/7, 12/0 6/6, 12/1@11 6/7, 21/0 7/7, 21/1@15 7/7, 20/0@16 11/11, 22/0@13 11/11, 18/0@18 10/10, 13/1@15 10/10, 15/0 9/9, 29/0@12 14/14, 5/0@8 13/13, 6/0 13/13. 12/0@8 has no plan (not put out) |
| 11 | 1/0@8 10/10, 13/1@12 9/9, 16/0 10/10, 8/1@20 10/10, **7/0 0/11** |

- 7/0 (a plan added for character 11) shoots at frames 5–21 and blasts at frames 39–45, so it is sensitive to the timing
  at the start. Run with the 2P character 3, it was perfect 9 of 14 times; in the failures the HP of the 4th zako at
  frame 17 was 1 lower than in the simulator.
- The demo's character 11 only rewrites the 2P character number (`$10D007`), so it may differ from a real character 11
  (the other keys and the normal-formation demos of character 11 succeed).
- In one run of 12/1@11 no blast happened without being hit (cause not checked).

### Plans in fever (`chars_fever`, 2026-12-05)

Zako that appear in fever (`$10D251` != 0) become normal formation zako even with the bubble mark (bit 4) (P ROM `$02B144`-,
`docs/zako_and_blasts.md`). In fever, a plan that relies on popping bubbles to lower HP sees zako die in a different order
or at different times, and its chain may break (test play F30455: in fever, the bubbleless 5th zako died early and the
chain stopped at 4 of 8).

- Scripts with bubble-marked zako: 4, 6, 10-13, 15, 18, 20, 21, 25, 28-39 (23 scripts, 496 keys). Other scripts are not affected by fever.
- Whether a zako is a bubble zako is decided when it appears (the fever timer `$10D252` decreases by 1 per frame; in the
  simulator, a zako did not become a bubble zako when fever ended after it appeared). The frame the last bubble-marked zako
  appears was measured per script and speed and stored as `bubble_last` (script -> speed -> frame) in the library (the
  longest is frame 208 for 21 at speed 8; 4, 12, 20, 25 and 28 are frame 1).

**Agent behavior** (`PerfectPlayer.FEVER_PLANS`)
- When a formation starts in fever with at least `bubble_last` + 2 (`FEVER_MARGIN`) left on the timer (`fever_formation`),
  plans are chosen by each plan's `"chars_fever"` (results checked in fever; same form as `"chars"`).
  The log shows `fever (timer N): the bubble zako come as normal zako: plans checked in fever (chars_fever)`.
- When fever ends midway (bubble zako are mixed in), the normal plans (`"chars"`) are used and the log shows
  `fever ends ... before the last bubble zako comes`.
- Same-HP formations (`chars_even`) take precedence. For orb formations, the orb plans (`orb_plans`, not checked in fever)
  are searched first as before.
- Moving ahead to the next formation's waiting position and the practice menu (ZAKO = BLOK) choose the same way. The check
  for missed bubbles in formation 12 (`tss_bubble12`) is not used in fever.
- `FEVER_PLANS = False` uses the normal plans as before.
- Demo: `tss_p2_agent.py --perfect-demo --perfect-fever` puts out formations in fever (`$x251` = 1, timer `$x252` = `$300`)
  and chooses plans usable by `chars_fever` (`Env.start_script(..., fever=True)` writes the same). The `--perfect-even`
  demo now also chooses only from plans usable by `chars_even`.

**How it was checked**: all plans of the 496 keys were checked in fever from the start states of the 12 characters (2 or
more of 3 starts; for character 3 also the late start; with the run-time shot target check `_filter_fire`; same as for
same-HP formations). For the 19 keys / 66 pairs with no successful plan, time-shifted plans of the same key and plans of
nearby speeds were tried, and 19 plans were added to 19 keys (`source: "fever"`, `fever_from`. They are appended to the
end of each key's plans and have no `chars_even`, so the choice in normal and same-HP formations does not change; this
was confirmed in the simulator for all characters and keys). 5 of them are based on plans that were for other characters
(`for_chars`), added without the restriction (3 with unchanged timing).

Keys where the plan the agent chooses succeeds in fever (of the 496 keys with bubble zako, simulator):

| Character | Before (normal plans as they were) | Re-chosen by `chars_fever` | After adding 19 plans (this version) |
|---|---|---|---|
| 1 | 417 | 490 | 496 |
| 2 | 414 | 485 | 496 |
| 3 | 430 | 493 | 496 |
| 4 | 422 | 492 | 496 |
| 5 | 419 | 491 | 496 |
| 6 | 425 | 493 | 496 |
| 7 | 420 | 486 | 496 |
| 8 | 416 | 494 | 496 |
| 9 | 417 | 488 | 496 |
| 10 (and 0) | 426 | 492 | 496 |
| 11 | 420 | 490 | 496 |
| 12 | 419 | 492 | 496 |

- The earlier plans that fail in fever were mostly in formations 12, 29, 21 and 18.

**MAME demo** (`--perfect-fever`, character 3, the plan the agent picks; all keys whose earlier plan fails in fever):
12/0 6/6, 18/0 6/6, 28/1 6/6, 21/0 5/5, 29/1@14 (added plan) 4/4, 15/0@18 (added plan) 5/5, 20/0@16 5/5 (2 round-overs
not counted). In the record (13541 of 17062 frames in fever), no bubble zako appeared.

### When adding new plans

- Plans made with `tss_perfect.py`, `tss_plan_tool.py` and others are made with the new start (a normal formation).
- New plans have no `"chars_even"`, so they are not used in same-HP formations. They also have no `"chars_fever"`, so in fever they are chosen by `"chars"`.
- Character 3 also does not use a plan without "3" in "chars". `tss_char_check.py run --chars 3` checks from
  `perfect/char_bases/base_c3.tssrec` (this time "3" was taken from `perfect/base_state.tssrec`).

## Plans for orb formations (`orb_plans`, 2026-12-05)

When the orb is prepared (`$x240` = 1), each time the formation script puts out a zako with the mark (bit 5) the game decrements
`$x241`, and the zako for which it would go below 0 becomes the orb (P ROM `$02B132`). Shots do not work on the orb, so a normal plan
fails when the zako it shoots first or uses for luring becomes the orb (simulator: 582 of 3328 cases for character 3; see
`orb_fail_list.md`). Formations 0–31 have 4 or more marked zako (`orb_marks`), so for every K = `$x241` (0–3) the orb appears in that
formation. Formations 32–39 have no marks.

- Library: `orb_plans` (key → K → plans; a plan's `chars` are the results checked with the orb, `orb_k` is K), `orb_fail` (key → K →
  characters whose normal plan fails with the orb), `orb_marks` (script → number of marked zako).
- Agent (`tss_perfect_play.py`): K is taken from `$x240`/`$x241` on the frame before the formation starts (state 2; on the start frame
  the first group may already be out and `$x241` decremented) (`orb_k`), and `lookup` first looks for a usable plan in `orb_plans`. If
  there is none it uses the normal plan, but does not start a plan when the character is in `orb_fail`. The prediction of the next
  formation's waiting position does the same. A same-HP formation with an orb still uses the same-HP plans.
- Practice menu (ZAKO = BLOK): with HOSHI 1–4, K = HOSHI − 1; the orb formation is also written to the 2P side (`$x240` = 1,
  `$x241` = K) and demonstrated (it used to be skipped). It is skipped when both HOSHI and HP-SAME are not 0.
- How the plans were made: (1) a character 3 human record (`rec/20261205_050732.tssrec`; formation 0 in both directions at speeds 8–13
  and 20 with HOSHI 1–4 from the practice menu; 68 perfects) traced as orb formations: 67 plans (on the start frame of
  the record `$x241` is already decremented, so K comes from the menu's HOSHI, `$10BA19`). (2) For the 1049 failing cases (key and K),
  candidates from existing plans shifted in time, plans of nearby speeds and mirrored plans of the other direction, checked from each
  character's start state. (3) A simulator search for the 51 cases still without one (found for 15). Candidates were checked for the 12
  (4) A second character 3 human record (`rec/20261205_145056.tssrec`; formations 1, 3 and 4 with an orb; 149 orb
  perfects on the 1P side traced, 114 succeeded, 122 plans, 2026-12-05). Candidates were checked for the 12 characters and
  picked by how many of the characters whose normal plan fails they cover: 1288 plans for 1040 cases.
  (5) Ten more character 3 human records (`rec/20261205_155922`, `161000`, `162514`, `163702`, `165015`, `165534`, `171005`,
  `172027`, `173530`, `174551`; formations 16, 18, 21, 24, 28 and 29 with an orb) traced: 116 plans (perfects of an incomplete
  formation, i.e. fewer zako than the most seen for the same script, are not used as models: three 28/1@20 in 172027). (6) For 16/0@8
  (HOSHI 4), the normal plan plus one shot at the 11th (or 12th) zako (the 11th-zako one is 3/3 for all 12 characters).
- **Start-state fix (2026-12-05)**: the simulator's start states (`base_state.tssrec`, `char_bases/`) had 2 zako left on the 1P side,
  and an attack came to the 2P side around 118 F. It does not come in the practice menu, so plans whose chain was completed by that
  attack's blast failed in MAME (this is why 16/0@8 HOSHI 4 ended 10/11). With the 1P field cleared, all candidates (about 6000), the
  normal plans with an orb and the normal plans (no orb) were checked again, and `orb_plans`, `orb_fail` and `chars` were rebuilt.
  For normal plans (no orb) almost only characters 11 and 12 were affected; of the 23 keys that lost their plan, 20 were filled with
  another plan of the same key or a plan of a nearby speed (24/1@8, 28/1@8 and 29/1@16 remained for character 11; filled in the next item).
- **Character 11 human record (2026-12-05, `20261205_191847`, 1P side)**: perfects of 24/1@8 (4), 28/1@8 (2) and 29/1@16 (4) (no incomplete
  formations) were traced from character 11's start state with the 1P side cleared: 10 plans. For each key, one plan that is 3/3 for all 12
  characters was appended to the end of the normal plans (the plans other characters choose do not change). With an orb, character 11
  fails only 24/1@8 HOSHI 1, so another plan from the record (3/3 with HOSHI 1) was added as an orb plan for character 11, and
  29/1@16 HOSHI 1 (every character fails) was put in `orb_fail`.
- **12/0@8 for character 12**: the plan that filled it in the recheck (2/3 for character 12) was a plan for character 10 (`for_chars: [10]`),
  so the agent did not use it for character 12 (the fill did not look at `for_chars`). 12 was added to `for_chars`. This is the only such
  mismatch in the whole library.
- **Check for a bug that happens only with character 11 (2026-12-05)**: character 11 has more (key, K) with no plan in orb formations (54) than
  the other characters (12-24), so this was investigated. No bug was found; the cause is character 11's performance.
  - Simulator fidelity: stepping one frame from each frame's RAM and registers of the human record (1P = character 11) and comparing with
    the next recorded frame, 130 of 4105 frames (3.2%) differ. A comparison record (1P = character 2) gives 517 of 17263 (3.0%), and the
    differing places (object `+$33`, `+$14`-`+$17` and so on; timing of the RAM capture) are the same.
  - Start state: only `char_bases/base_c11.tssrec` had the 2P ship's `+$B5` (charge level went up) = 1 and `+$D0` = 2, but setting them to 0
    gave the same result for all 54 failing cases (the charge code clears `+$B5` every frame; `+$D0` is used only by the CPU logic).
  - The per-character tables (ship and shot speeds) match the ROM. No character 11 results are missing from the evaluations.
  - In 80 cases where character 11 fails and character 3 succeeds, replacing character 11's values in the simulator's ROM tables with
    character 3's raised the successes from 0 to 32 (shot speed only), 20 (ship speed only) and 48 (both). Character 11 has the fastest
    shot (`$400`; character 3 `$2C0`) and a fast ship (`$160`; character 3 `$0D0`), so the hit timing of plans made with character 3 shifts.
    Filling these needs plans made with character 11 (for example from human records).
- MAME practice menu (character 3): 0/0 (HOSHI 3, a plan from the human record) and 4/1@14 (HOSHI 3, a plan made from speed 15) both
  got a perfect. 16/0@8 (HOSHI 4, plan with the added shot): character 3 2/2, character 0 1/1 (4/4 in the NOFEVER 1 / 0 check).

Number of (key, K) with no usable plan in an orb formation (of the 3328 cases where an orb appears, simulator):

| Character | 3 | 1 | 2 | 4 | 5 | 6 | 7 | 8 | 9 | 10 (and 0) | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| Normal plans only (values of the recheck with the 1P side cleared) | 582 | 654 | 592 | 617 | 644 | 612 | 679 | 637 | 666 | 633 | 653 | 658 |
| After adding orb plans | 37 | 47 | 35 | 39 | 40 | 41 | 47 | 37 | 43 | 41 | 57 | 48 |
| After also adding the second human record | 24 | 29 | 29 | 28 | 32 | 30 | 32 | 27 | 28 | 29 | 37 | 37 |
| Rechecked with the 1P side cleared, plus records 155922–174551 | 14 | 18 | 17 | 14 | 17 | 12 | 19 | 14 | 17 | 17 | 53 | 24 |
| Plus the character 11 human records 192627 and 193647 | 14 | 17 | 16 | 12 | 14 | 11 | 17 | 13 | 14 | 14 | 37 | 17 |
| Plus the character 11 human records 195446-201519 | 13 | 16 | 16 | 11 | 12 | 10 | 17 | 13 | 12 | 12 | 24 | 15 |
| Plus the character 3 human records 211911 and 212937 | 11 | 14 | 15 | 9 | 10 | 8 | 16 | 11 | 11 | 10 | 24 | 15 |
| Plus the human records 214757 and 215819 with character switches | 9 | 14 | 13 | 9 | 10 | 8 | 14 | 10 | 11 | 10 | 23 | 14 |
| Plus the human records 220349 and 222711 | 9 | 13 | 12 | 9 | 10 | 8 | 12 | 10 | 11 | 10 | 17 | 13 |
| Plus the formation 29 HOSHI 1 search from other speeds | 7 | 12 | 10 | 7 | 8 | 7 | 11 | 9 | 10 | 9 | 15 | 11 |
| Plus the human record 235530 | 7 | 10 | 9 | 7 | 7 | 7 | 9 | 9 | 8 | 9 | 13 | 10 |
| Plus character 2's human record 002755 | 7 | 10 | 8 | 7 | 7 | 7 | 9 | 9 | 8 | 9 | 13 | 10 |
| Plus character 1's human record 002943 | 7 | 8 | 8 | 6 | 7 | 6 | 8 | 8 | 7 | 8 | 13 | 10 |
| After fixing replays and the start state, rechecking and replaying again | 5 | 7 | 7 | 5 | 6 | 7 | 5 | 8 | 5 | 7 | 11 | 6 |
| Plus 29/0 HOSHI 1 plans mirrored to 29/1 | 3 | 4 | 5 | 2 | 3 | 3 | 2 | 2 | 2 | 3 | 4 | 2 |
| Plus human record 023723 | 3 | 4 | 4 | 2 | 3 | 3 | 2 | 2 | 2 | 3 | 2 | 2 |
| Plus human record 024438 | 3 | 3 | 2 | 2 | 3 | 2 | 1 | 2 | 1 | 2 | 1 | 1 |
| Plus time-scaled 024438 plans for 29/1@19 and @20 | 1 | 1 | 1 | 1 | 1 | 1 | 0 | 1 | 0 | 1 | 0 | 0 |
| Plus characters 3 and 0 human records 030741 and 031809 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Rechecked on 2026-12-11; the 20 cases where the normal plan fails added to `orb_fail` | 0 | 8 | 3 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 8 | 1 |
| Plus human record 20261212_024836 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 1 |
| Plus human record 20261212_031522 (this version) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

61 cases remain (31 with K = 0, 16 with K = 3, 9 with K = 1, 5 with K = 2; formation 29: 19, 21: 8, 4: 6, 5: 5, ...); they are listed at
the end of `orb_fail_list.md` (Japanese only). Character 11 went up because many of its plans succeeded only thanks to the blast of the
start state's attack (the added cases are mostly character 11 alone). 1190 plans for 1016 cases.
After adding the character 11 human record: character 11 is 54 (one more, because 29/1@16 HOSHI 1 is now counted), the others are
unchanged; 1191 plans for 1017 cases.

**Character 11 human records (2026-12-05, `20261205_192627` and `20261205_193647`; 1P side, NOFEVER)**: 183 formations, mostly orb
formations with no plan for character 11, with 66 perfects (1P side; no perfects of incomplete formations). The orb-formation perfects were
traced from character 11's start state with the 1P side cleared: 52 plans (27 (key, K)). They were checked for all characters, and for each
(key, K) plans were picked greedily to fill the characters with no usable plan; 20 plans were appended to the end of the orb plans. The
`chars` of an added plan has only the values of the characters it fills (the plans other characters choose do not change; the results for all
characters are in `chars_all`). Filled: 17 for character 11, 7 for character 12 (including 12/1 HOSHI 1, 2 and 4), and 1-3 for each other
character (13/0@8 and 13/1@8 HOSHI 2 had no plan for any character). 43 cases remain (24 with K = 0, 10 with K = 3, 5 with K = 1, 4 with
K = 2); 1211 plans for 1025 cases. 12/1@17 HOSHI 3 (2 perfects) could not be made into a plan: both tracing and the search failed (filled by the next records).

**Character 11 human records, part 2 (2026-12-05, `20261205_195446`, `20261205_200510`, `20261205_201519`; 1P side, NOFEVER)**: 288
formations with 57 perfects. A perfect of an incomplete formation (one 21/1) and perfects where a star coin was taken while zako of the
formation were still there (`$10C510` = 1; all bubbles come off; one each of 18/0@11 HOSHI 4 and 21/0@20 HOSHI 1) were not used as models.
Star coins were also checked in the earlier character 11 records (191847-193647); all other pickups were after the formation's zako were
gone (no effect on the plans). 37 plans were checked for all characters and 13 were added: 13 cases filled for character 11, and 21/1@20
HOSHI 1 filled for 9 characters. 32 cases remain (21 with K = 0, 7 with K = 3, 3 with K = 1, 1 with K = 2); 1224 plans for 1032 cases.
Character 11's remaining 24 cases are formation 29 HOSHI 1 (17), 30/1@10 (4), and HOSHI 4 of 16/1, 18/1@8 and 31/0@14.

**Character 3 human records (2026-12-05, `20261205_211911`, `20261205_212937`; 1P side, NOFEVER, mostly formation 29 HOSHI 1)**: 125
formations on the 1P side with 4 perfects (one each of 29/0@16, @18, @19 and @20 HOSHI 1; no perfects of incomplete formations and no
star coin pickups). Replayed from character 3's start state with the 1P side cleared, @20 and @18 became plans (@19 and @16 failed both
the replay and the search). 29/0@20 HOSHI 1 is filled for 10 characters (1, 3-10) and 29/0@18 HOSHI 1 for 8 (1-6, 8, 10); both fail
for characters 11 and 12. 32 cases still remain (each still lacks a plan for some character); 1226 plans for 1034 cases.

**Human records with character switches (2026-12-05, `20261205_214757`, `20261205_215819`; 1P side, NOFEVER; the character was
changed midway in the trainer ROM menu)**: 126 formations on the 1P side with 22 perfects (no perfects of incomplete formations; the two
star coins were both taken after the formation's zako were gone). Each formation was replayed from the start state (1P side cleared) of
the character used at that time (`$10C007`), giving 17 plans (the 5 that failed to replay were not found by the search either). After
checking all characters, 7 plans were added. Filled: 13/0@8 HOSHI 2 (characters 2, 3, 8), 13/1@8 HOSHI 2 (7), 16/1@8 HOSHI 4 (2),
16/1 HOSHI 4 (7, 11, 12) and 18/0@15 HOSHI 4 (3); every case the records targeted is now filled. 13/0@7 HOSHI 2 (outside the recheck
range) also got a usable plan for characters 1-11. 27 cases remain (21 with K = 0, 4 with K = 3, one each with K = 1 and 2); 1233 plans for
1035 cases.

**Human records (2026-12-05, `20261205_220349`, `20261205_222711`; 1P side, NOFEVER; characters 1, 2, 7, 11, 12)**: 87 formations on
the 1P side with 37 perfects (no perfects of incomplete formations, no star coin pickups). All aimed at cases without plans; replayed from
the start state of the character used, they gave 25 plans (the two 18/1@11 perfects of character 1 failed both the replay and the search).
After checking all characters, 8 plans were added. Filled: 30/1@10 HOSHI 1-4 (character 11), 31/0@14 HOSHI 4 (11), 18/1@8 HOSHI 4
(7, 11, 12), 18/1@11 HOSHI 4 (1 and 7; 1 is filled by the plan from character 7's record) and 21/1@19 HOSHI 1 (2); every targeted case is
filled. 19 cases remain, all formation 29 HOSHI 1 (1241 plans for 1040 cases).

**Formation 29 HOSHI 1 searched from plans at other speeds (2026-12-05)**: for each speed without a plan, the orb plans (K = 0) of the same
formation and direction at other speeds (up to the 8 nearest) were used as guides. Each guide plan was run from character 3's start state to
get the times of bubble pops, hits and the detonation and the ship positions, which were stretched by the ratio of the speeds. Tried:
(a) the guide plan's input times stretched as they are, (b) `plan_shots` re-planning the shots with the stretched hits as goals (allowed
time error ±4 and ±8), and (c) (b) plus one extra hit on one zako 6-90 frames before the detonation (the green third zako right after the
red, index 2, and also indices 1, 3, 4, 5, 8, 9, 10). Formation 29 HOSHI 1 is detonated by killing the sixth zako (index 6); the chain
then takes the orb and indices 1 and 7, then index 2 (which takes two blast hits).
11 plans succeeded with character 3 (29/0@10, @11, @15, @19, @20, 29/1@12, @13); after checking all characters, 5 were added. Filled:
29/0@19 (11 characters, all but 12), 29/0@11 (11, 12), 29/1@12 (2, 3) and 29/1@13 (4, 5, 12). The 29/0@10, @15 and @20 plans
succeed with character 3 but fail for the characters still lacking a plan.
The extra hit on the third zako (c) could almost never be scheduled by the re-planning (only twice, both failed); every successful plan
is from (a) or (b). Extra hits on other indices did not succeed either. Nothing succeeded for 29/0@16-@18 or 29/1@15-@20.
Still 19 cases (each still lacks a plan for some character); 1245 plans for 1041 cases.

**Human record (2026-12-05, `20261205_235530`; 1P side, NOFEVER; formation 29/0 HOSHI 1, characters 1, 2, 7, 9, 11)**: 52 formations
on the 1P side (82 including the 2P side) with 16 perfects (29/0@10, @11, @15, @16; no perfects of incomplete formations, no star coin pickups). Replayed
from the start state of the character used, they gave 11 plans (character 2's 29/0@15 failed both the replay and the search). After
checking all characters, 3 plans were added. Filled: 29/0@10 (characters 1, 11), 29/0@11 (1, 7, 9) and 29/0@16 (2, 5, 7, 9, 11, 12; no
character had a plan there before. Character 1, whose record it is, succeeded only 1 of 3 times in the check and is not filled). Using the
new 29/0@16 plan as a guide, 29/0@15-@20 were searched again, but only a 29/0@15 plan (which fails for character 2) was found.
17 cases remain; 1248 plans for 1042 cases.

**Character 2's human record (2026-12-06, `20261206_002755`; 1P side, NOFEVER; 29/0@15 HOSHI 1)**: 4 formations on the 1P side (6 including
the 2P side) with 3 perfects (no perfects of incomplete formations, no star coin pickups). Replayed from character 2's start state, one
became a plan (the other two failed both the replay and the search); it was checked on all characters and added. 29/0@15 HOSHI 1 is now
filled for character 2 too (2 of 3 in the check), so every character has a plan for this key. 16 cases remain; 1249 plans for 1042 cases.

**Character 1's human record (2026-12-06, `20261206_002943`; 1P side, NOFEVER; formation 29 HOSHI 1)**: 98 formations on the 1P side (153
including the 2P side) with 3 perfects (one each of 29/0@16, 29/1@16 and 29/1@17; no perfects of incomplete formations, no star coin
pickups). Replayed from character 1's start state, 29/0@16 and 29/1@17 became plans (29/1@16 failed both the replay and the search). After
checking all characters, 2 plans were added: 29/0@16 (characters 1, 8) and 29/1@17, which had no plan for any character (1, 4, 6, 7, 9, 10).
Still 16 cases; 1251 plans for 1043 cases.

**After fixing replays and the start state (2026-12-06)**: the three causes in "Why replays failed, and the fixes" were fixed and things were
rechecked.
- Since attacks sent from the start state are now removed, all orb plans were rechecked for characters 6, 11 and 12 (the other characters'
  start states send no attack, and 1P's field had already been emptied for the checks). Changes in whether a plan reaches 2/3: character 11
  +53 / -11, character 12 +17 / -4, character 6 +26 / -9. The lost ones had succeeded thanks to the attack's blast. This opened new gaps
  such as 13/1@8 HOSHI 2 (character 6), 18/1@11 HOSHI 4 (11), 21/1@18 HOSHI 1 (11), 9/0@11 and 9/0@12 HOSHI 1 (11) and 29/0@11 (12),
  for 22 cases.
- Of 34 perfects in gap cases from the 45 records of 2026-12-05 to 06 (excluding incomplete formations and star coins), 33 replay with the
  fixed method; after checking all characters, 10 plans were added. 29/0@16-@19 are now filled for all characters, 29/1@16 for characters
  1, 7, 9, 11, 12, 29/1@17 for 2, 3, 5 and so on. 15 cases remain (1261 plans for 1044 cases); the list is at the end of `orb_fail_list.md`.
- For normal plans (`plans`), the same checker was run with `QUIET_P1` off and on for all characters, for normal and same-HP formations, and
  `chars` / `chars_even` were changed only for (plan, character) pairs whether reaching 2/3 changed (`chars` +1214 / -96, `chars_even`
  +961 / -49, mostly character 11). No character has a key without a usable plan (as before).
- MAME (modified trainer ROM, 2P is character 3): 29/0@16 HOSHI 1 (the replayed plan, `ytol` = $80) was 3/3 perfect.

**29/0 HOSHI 1 plans mirrored to 29/1 (2026-12-06)**: the 29 plans of 29/0 HOSHI 1 (K = 0) were mirrored with `mirror_entry` (X to
$16800 - X) and checked on all characters as 29/1 plans at the same speed. The zako appear in the same order and the same zako becomes the
orb on both sides, so many work as they are (at speeds 8, 10, 11, 15, 16 and others some plan succeeds for every character). Choosing those
that fill characters without a plan, 11 plans were added; 29/1@10, @11, @13, @16 and @17 are now filled for all characters (29/1@15 for all
but character 2, 29/1@18 for 7, 9, 11, 12, 29/1@20 for 2, 4, 6, 8, 10, etc.). The other gaps were also tried with mirrored plans of the
opposite direction, adding 21/1@18 HOSHI 1 (character 11, from 21/0@18). 9 cases remain (1273 plans for 1046 cases). MAME (2P is
character 3): the mirrored 29/1@16 HOSHI 1 was 3/3 perfect.

**Human record 023723 (2026-12-06)**: 13 side-1 perfects (character 11: 21/1@18 ×3, 9/0@11 ×5, 9/0@12 ×5; character 2: 29/0@20 ×1;
all HOSHI 1, complete formations, no star coin). The 12 of character 11 replayed as they were, and the 9/0@11 and 9/0@12 plans succeed
for most characters. The character 2 29/0@20 replay failed. The ship positions matched the record, but because of the plan's `approach`
(4: head to the firing position from 4 frames before the shot), the moves just before shots came 1-2 frames earlier than the human's,
so a shot left from a different position and the bubble pop at frame 60 (the 2nd zako) did not happen (a shot starts from the ship's
position of the previous frame, so moving right before firing makes a difference). With `approach` = 1 the ship follows the human almost
exactly (one frame differs) and 5/6 shifted starts succeed, so this plan (`"approach": 1`) was added. Character 11 of 9/0@11 and 9/0@12
and character 2 of 29/0@20 are now filled; 6 cases remain, all in 29/1 (1276 plans for 1046 cases).

**Human record 024438 and time-scaling its plans (2026-12-06)**: a record of 29/1 HOSHI 1 only, with 18 side-1 perfects (29/1@12: 10 with
characters 1, 6, 7, 9, 10; @14: 5 with 2, 11, 12; @15: 2 with 2; @18: 1 with 2. One @15 formation was incomplete (11 zako) and was
excluded; no star coin). The 16 of @12, @14 and @15 replayed as they were, and 29/1@12, @14 and @15 are now filled for all characters.
The @18 replay failed; with `approach` 1 it replays, but it is weak against shifted starts (2 of 6) and did not pass the all-character check.
Then these human plans (trigger on the 7th zako, popping the bubbles of the 7th, 2nd, 8th, 3rd, 9th and 4th) were used as hints for the
remaining 29/1@18, @19 and @20. Scaling the hit timings by the speed ratio and re-planning the shots with `plan_shots` for each character
found almost nothing. Scaling the whole human plan in time (the ratio also times 0.97 and 1.03), on the other hand, gave plans that succeed
for every character at 29/1@19 and @20 (from @12 plans: @19 characters 2, 4, 5, 6, 8, 10 and 3, @20 characters 1, 3, 5, 7, 9, 11; from a
@14 plan: @20 character 12; from the @18 plan: @19 character 1). These 5 plans were added; one case remains, 29/1@18 (characters 1-6, 8,
10) (1284 plans for 1046 cases). For 29/1@18, neither 620 plans scaled from other speeds (124 29/1 plans in the library, including those
added here, times 0.94-1.06) nor moving each shot of the human plan by ±1-2 frames gave a plan that succeeds from 2 or more starts in the
all-character check. In the human plan the chain after the trigger has a 36-frame gap, and shifting the start by one dot breaks the first
bubble pops. MAME (2P is character 3): 29/1@20 HOSHI 1, scaled by 0.582, was 3/3 perfect.

**Human records 030741 and 031809 of characters 3 and 0, and joining a broken chain with one shot (2026-12-06)**: records of 29/1@18
HOSHI 1 only, with 2 perfects by character 3 (both replay with 6/6 shifted starts) and none by character 0 (the same as character 10 in
the library; one perfect on an 11-zako formation was excluded as an incomplete formation). The character 3 plans filled 29/1@18 for
characters 3, 5 and others. Two character 0 takes (F5123, F15560) did what the perfects did: the blast of the trigger on the 7th zako
killed the 1st (red, the orb) and the 2nd at frame 178, and the orb blast killed the 8th at frame 214. But then the 3rd (green) survived
two blast hits and the chain broke. In the character 3 perfects, one more shot at frame 216-217 damages the 3rd, which the blast at frame
223 then kills. So the character 0 takes were replayed with one shot added on the 3rd right after the orb blast, searching its position
and frame. For F5123, a shot at frame 214-217 makes it perfect in the character 10 simulator (6/6 shifted starts), and the plan works for
every character but 5 in the all-character check (nothing was found for F15560). With this and the character 3 plans, 29/1@18 is filled
for all characters, and no orb formation case is left without a plan (1286 plans for 1046 cases). MAME (2P is character 3): 29/1@18
HOSHI 1 with the added shot was 3/3 perfect.

**Human record 20261212_024836 (2026-12-12; 1P side, practice menu BLOK, characters 1, 2 and 11)**: practice, with HOSHI set and with
the matching character, of 15 of the 20 cases added to `orb_fail` on 2026-12-11. Of 76 orb formations on the 1P side, 59 were perfect
(the one where the ☆ coin was taken was not used as a model; there were no perfects of incomplete formations). The other 58 were traced
from the human's character's start state with the orb (K = HOSHI − 1) into 56 plans; where the opposite direction had a case with no plan,
the mirrored plan was added too, and all were checked for every character with the orb. Plans were picked to fill the characters with no
usable plan: 16 plans were added (10/1@17 HOSHI 2 is the mirror of a 10/0@17 plan), filling the 15 cases plus 10/1@17 HOSHI 2. In the
all-character recheck, no picked plan fails, and 4 cases have no plan: 13/1 HOSHI 2, 26/1@12 HOSHI 4 and 29/1@16 HOSHI 3 for character 11,
and 4/0@12 HOSHI 1 for character 12 (1302 plans for 1055 cases; listed at the end of `orb_fail_list.md`, Japanese only).

**Human record 20261212_031522 (2026-12-12; 1P side, practice menu BLOK, characters 11 and 12)**: practice of the 4 remaining cases.
Of 61 orb formations on the 1P side, 32 were perfect (the one where the ☆ coin was taken was not used; no perfects of incomplete
formations). All other 31 were traced into plans; after the all-character check, 4 plans were added. No orb formation case is left
without a plan for any character (1306 plans for 1056 cases).

MAME (modified trainer ROM, practice menu BLOK with NOFEVER 1, 2P is the agent fixed to the character): the 20 plans added from the two
records, 3 tries each, gave 21/24 for character 1, 9/9 for 2, 24/24 for 11 and 3/3 for 12. The miss, 12/0@16 HOSHI 2 (character 1), was a
plan (F3979 of record 024836) that is 3/3 in the simulator but left one zako at frame 274 all three times in MAME; it was replaced by the
F5008 plan from the same record (3/3 in MAME). After the replacement: 60/60.


## Evaluating candidates in C, with a time limit (2026-12-08)

Near the reaper, one decision took 30-40 ms on average (one frame is about 16.7 ms), so inputs arrived late.

1. **Evaluate candidates inside C** (`tss_fastsim.FastSim.score_plans`, `Core.score` in `_tss_fastsim.c`; `--no-c-score` for the
   old way). The same calculation as `score_candidate` (first hit frame, minimum gap, bomb coin, frame where life really drops,
   room to the edges) is done inside C on each lookahead frame, without turning the record into Python values. Candidates are
   passed together in one call.
2. **Look ahead a shared start only once** (`share`). For moves changing direction midway (`EMERGENCY_FIRST` x 8), candidates with
   the same first `EMERGENCY_SWITCH` (6) frames are grouped, that part is run once, and each continues from that state (RAM, CPU and
   the evaluation so far).
3. **Time limit** (`EVAL_BUDGET_MS`, `--eval-budget`; default 10 ms, 0 = no limit). After the limit, the remaining candidates are not
   evaluated. The order is: the move being continued, the move toward the center, etc. -> the current direction -> the preferred
   direction -> other directions, and moves changing direction midway are examined only while time remains (only the evaluation
   order changes; the comparison is the same). At the end, `budget cuts` (times some candidates were not evaluated) and
   `emergency skips` (times moves changing direction midway were not examined) are shown.

1 and 2 do not change the results (12,300 matches with `score_candidate`: 67 states x 41 candidates x stopping at a hit or not;
without a limit, the closed loops with Python and C evaluation gave the same inputs for 12 states x 60 frames). The `score` line of
`check_fastsim.py` checks this too. With the learned value (`--value`) or unicorn, evaluation is done in Python as before (and the time
limit is not used). `--workers` 2 or more also used to go back to the evaluation in Python; since 2026-12-26 it shares the evaluation in C.

Speed (per state in this environment, stopping at a hit):

| | Python (before) | C evaluation | C evaluation + shared start |
|---|---|---|---|
| 9 directions | 19.0 ms | 15.6 ms | - |
| 32 moves changing direction | 58.7 ms | 58.5 ms | 44.0 ms |

Time per decision (40 frames from a state near the reaper): before, 33-38 ms on average -> C evaluation (no limit) 20-22 ms ->
8 ms with the 10 ms limit (max 14 ms).

Hits in a closed loop where inputs are delayed by the thinking time (states arriving while thinking get the previous input
without thinking; 67 states x 400 frames):

| | Python (before) | C evaluation (no limit) | C evaluation + 10 ms limit |
|---|---|---|---|
| delayed by the thinking time | 9 (6 states) | 7 (5 states) | 5 (5 states) |
| delayed by twice the thinking time | 18 (15 states) | 18 (14 states) | 11 (8 states) |

In a closed loop with a fixed 3-frame delay (regardless of thinking time), the 10 ms limit went from 13 to 17 hits (the benefit
of shorter delays does not show, and only the cost of unevaluated candidates does). Not yet checked in MAME.


## Rechecking side-steps and dodges during a plan while they run (2026-12-08)

The hit at frame 4536 of the test play `20261208_224930` (human vs agent; life 40 -> 16, the only hit in this record) was reproduced
by feeding the recorded states to the version of that time, and its cause was examined.

1. In the plan for formation 14 (frame 4519), an attack launching 20 frames later was predicted to come down on the plan's path,
   and the agent decided to "side-step left for 20 frames from frame 4526 to divert its aim" (the check then found no hit).
2. In that frame, the end-of-dodge check, aim checks for two attacks and the check whether the plan can continue came together and
   took 52 ms. The reply was late, and the previous input (right) stayed for 2 frames.
3. From the state of frame 4519, if right stays even 1 extra frame, the left side-step is hit by another sent attack 17 frames
   later (following the plan is not hit).
4. The side-step was not rechecked during its 20 frames, so it was hit at frame 4536. At the state where the side-step started
   (4526), left was hit 10 frames later, while staying or going right was safe.

Fixes (`tss_perfect_play.PerfectPlayer`):

- **Recheck at the state where a side-step starts** (`_shift_hits_now`): look ahead side-stepping right now, and the case where the
  reply is `MOVE_START_LAG` (2) frames late and the ship follows the plan meanwhile, to the end of the side-step +
  `MOVE_RECHECK_TAIL` (4) frames; if either loses life, do not side-step and continue the plan (`cancelled` in the `aim shift` stats).
- **Recheck dodges / side-steps / waits every frame while they run** (`_move_recheck`, `MOVE_RECHECK = 1`): look ahead the rest of
  the move + 4 frames from the current state, and if life drops, stop the move and choose again with `_dodge_decision` (continue the
  plan / another dodge / give up the plan for normal dodging). Stats: `move recheck` at the end. Checking every 3 frames found the
  hit only one frame before it, too late.
- **At most one aim check per frame** (`AIM_PER_FRAME = 1`); when less than `AIM_MIN_LEFT` (15 ms) of the frame's time
  (`--frame-budget`) remains, it is left for the next frame (`deferred` in the stats).
- `--no-move-recheck` disables the two rechecks above.

Tests continuing from this state in the simulator instead of the record (100 frames from frame 4519; the reply delay is 2 frames as
in the record, or 1 frame):

| | 2-frame delay | 1-frame delay |
|---|---|---|
| before (no recheck) | hit at frame 4529 | hit at frame 4536 |
| recheck at the start only | no hit (continues the plan without side-stepping) | no hit |
| recheck while running only (every frame) | no hit (stops going left at 4526 and returns to the plan) | no hit |
| recheck while running only (every 3 frames) | hit at 4529 (noticed at 4528, too late) | - |
| this version (all) | no hit | - |

In this version, since only one aim check runs per frame, the check of the slot-12 attack moved to the next frame, and from the
position after the delay it found that "every side-step that helps would touch a zako", so it did not side-step. In the 2-frame-delay
tests, the perfect of this formation was not taken in any case (before, it was lost to the hit as well). In the 1-frame-delay tests,
the formation did not end within the 100 frames.


## Making the reply in time for the frame (2026-12-09)

The states of two records (`20261208_224930` and `20261208_232635`, up to frame 12,000 each) were given to the agent in order
(the game follows the record), and the time of each decision was measured. In the previous version, 260 and 232 decisions took
longer than one frame (16.7 ms), and the longest took 332 ms and 549 ms. The long ones were the evaluation of dodge candidates
while a plan runs (14-20 ms each), the rescue lookaheads, the aim-shift check, the check of moving to the edge to lure
attacks (sometimes 8 lookaheads in a row in one frame), and lookaheads from states that advance no frame.

1. **Compute the avoiding direction of plan controllers in C** (`Core.avoid_pick`, `tss_perfect.AVOID_C`). The avoid part of
   `PlanController._move_bits` and `EvadeController` are called every frame during lookaheads. The results are the same as the
   Python code (11,705 calls from recorded states and 80,000 random cases; the `avoid` line of `check_fastsim.py` also checks
   this). However, the time spent calling Python during lookaheads was in fact much smaller than the profiler's estimate (about
   0.2 s over 9,000 frames of one record), so the gain from this is small.
2. **Give the evaluation of dodge candidates a time limit, and run shared starts only once** (`DODGE_EVAL_BUDGET` 10 ms,
   `DODGE_SHARE = -1`). `share = -1` was added to the C evaluation (`score_plans`): the candidates are sorted by their inputs,
   and for each length that neighbours share, the state reached there (RAM, CPU, the scores so far) is kept and the later
   candidates continue from it (candidates such as pressing the same direction for k frames share their start). The results
   are the same as looking ahead one by one (all equal over 3,781 evaluations and 78,315 candidates). The follow-the-plan
   candidate is always evaluated. If some candidates were left unevaluated by the time limit and the hit when following the
   plan is still some frames away (later than `RESCUE_CARRY_MIN` frames), the plan goes on for one more frame and those
   candidates are evaluated first in the next frame (`eval_cut` and `carried` in the final stats).
3. **Cut work at the soft time `FRAME_SOFT` (12 ms)**. Work that can be carried to the next frame (rescue lookaheads while the
   hit when following the plan is still some frames away, the aim-shift check, the check of moving to the edge to lure
   attacks) is cut at this time instead of `--frame-budget` (30 ms). The aim-shift check is put off to the next frame when less
   than `AIM_MIN_SOFT` (8 ms) of the soft time is left. The check of moving to the edge is split per lookahead and continues
   from the next frame's state (`lure_job`). Since 2026-12-26, a lookahead is not started when it is not expected to fit in
   this time ("Faster lookaheads and checks" below).
4. **Do not repeat lookaheads from states that advance no frame** (`_stuck` in `tss_fastsim.FastSim`). Depending on where the
   CPU was when Lua took the state, about 0.2% of recorded states never reach the first frame boundary. The lookahead inputs
   are applied at frame boundaries, so a state that did not reach a boundary within some number of instructions does not
   advance under the same or a smaller cap with any inputs. Before, each such lookahead spun up to the cap of 7.2 million
   instructions (about 48 ms). From the second time on, for the same state in the same frame, the same result is returned at
   once (the results were equal in 54 comparisons on 18 states).
5. **Send the expected input for the next frame with the reply** (`NEXT_HINT`; `--no-next-hint` disables it). The reply
   becomes "`A <bits> <frame> <next>`", and when the reply for the next frame does not arrive within `py_timeout` (50 ms),
   MAME's Lua uses `next` instead of keeping the previous input (`hinted` in the Lua log: of the `late` frames, those that used
   `next`). The guess is `PerfectPlayer.next_hint` while a plan runs (the rest of the dodging, side-stepping or waiting move,
   or the input of a copy of the plan's controller advanced by one frame with the player moved by one frame with the current
   input) and `Agent.next_hint` otherwise (the next move of the chosen move sequence and the next value of the fire cycle; no
   bomb). Older Lua ignores the third number and older Python does not send it, so any combination works.
6. **Skip more display-only routines in the lookahead** (6 entries added to `tss_fastsim.SKIP_DISPLAY`; README_fastsim.md,
   "Skipping display processing"): each player's status display, the background scroll, writing to the text layer, and the
   credit display. One lookahead frame goes from about 7,700 to about 5,600 instructions, and the lookahead results are the
   same as before the addition (21,511 runs from 1,475 states).

Time of one decision (ms):

| Record | Version | Mean | 90% | 99% | Max | Over 16.7 ms | Over 50 ms |
|---|---|---|---|---|---|---|---|
| 20261208_224930 (10,534 decisions) | before | 2.62 | 10.9 | 30.8 | 331.6 | 260 | 11 |
| | now | 2.25 | 10.8 | 15.7 | 74.8 | 91 | 1 |
| 20261208_232635 (12,333 decisions) | before | 1.98 | 10.4 | 30.2 | 548.6 | 232 | 3 |
| | now | 1.56 | 10.3 | 13.1 | 62.4 | 26 | 1 |
| 20261208_224930 | 1-5 (measured again) | 2.24 | 10.8 | 16.3 | 75.0 | 99 | 1 |
| | 1-6 | 1.92 | 9.8 | 14.7 | 72.3 | 82 | 1 |
| 20261208_232635 | 1-5 (measured again) | 1.54 | 10.2 | 13.0 | 48.8 | 28 | 0 |
| | 1-6 | 1.21 | 6.3 | 11.8 | 46.4 | 10 | 0 |

The last 4 rows measure the versions before and after 6 one after the other under the same conditions. Some frames return
a different input before and after 6 (11.5% and 1.4%). The differences start at frames where the candidate evaluation hit
its time limit (`EVAL_BUDGET_MS` 10 ms and others); being faster, more candidates get evaluated.

Most of the long decisions left are rescues where the hit when following the plan is within 6 frames, which use up to
`--frame-budget` (30 ms) by design. Lookaheads from states that need 0.3-6 million instructions to reach the first frame
boundary also remain.

How often the expected input for the next frame equalled the input actually returned in the next frame (from the same
recorded states; in brackets, keeping the previous input):

| | Record | Movement | Movement and shot |
|---|---|---|---|
| While a plan runs | 20261208_224930 | 91.3% (previous input 75.1%) | 89.8% (73.0%) |
| | 20261208_232635 | 91.8% (72.3%) | 91.0% (70.2%) |
| Otherwise | 20261208_224930 | 86.1% (85.6%) | 84.5% (52.3%) |
| | 20261208_232635 | 86.7% (86.5%) | 85.1% (59.2%) |

Computing the guess takes 0.05-0.07 ms on average while a plan runs, and 0.004 ms otherwise.

## A formula for sent attacks, the attack queue, and the engulf check (tss_attack_formula.py, 2026-12-18)

**A formula for how attacks fly (`tss_attack_formula.py`)**
- Predicts the path of sent attacks (kind 10 and 11) with a formula, without the simulator. The meaning of the values and the rules at launch are described at the top of the file (checked with 7 records).
- There are 3 ways to fly (object +$A1): 0 = parabola, 1 = straight line that bounces off the ceiling, 2 = vertical drop.
- Only 3 things are random: the spread of the aimed X (±(+$A3 × 4 dots)), a longer flight time, and the gravity while a vertical drop falls.
- `hit_chance` gives the chance (0-1) that an attack not yet launched comes near the player's path, summing over that randomness.

**A prefilter before the aim check during a plan (`PerfectPlayer.AIM_PREFILTER`, `--no-aim-prefilter`)**
- The check that shifts the aim of an attack launching during a plan (see "Diverting the aim of attacks launching midway through a plan" above) runs one lookahead per attack (about 5 ms).
- Before it, compute the chance with the formula (about 0.1 ms). If it is below `AIM_PRE_P` (0.03), skip the lookahead.
- The player's path is the plan's path (`tss_plan_paths`), approached from the current position at the player's speed. To cover the difference in the path, the near distance is `AIM_PRE_PAD` (6 dots) wider than `AIM_SAFE`.
- Attacks the formula does not handle (kind 12, way to fly 3 or more, already moving) still get the lookahead.
- When the player is more than `AIM_PRE_DEV` (8 dots) away from the plan's path, the lookahead runs without the formula too. In a test (15 rounds), the 5 attacks the formula missed were all in plans started 23-76 dots from the waiting position, or in the middle of a plan after a dodge.
- `--aim-pre-dry` (for testing) only counts the chances; it does not skip the lookahead and compares the two. `[agent] aim prefilter: {...}` at the end of a match shows the time of the formula and the lookahead, and, for each band of chance, whether the lookahead came near.

**The queue of attacks to send (`queued`, `Agent.ATT_QUEUE`, `--no-attack-queue`)**
- Attacks sent by 1P's chain first go into a queue (read position $10CAF0, write position $10CAF1, interval $10CAF2, contents from $10CB00). From there, one comes out in 2P's field every 9 runs of the game logic.
- Attacks are queued:
  - when a formation zako explodes and the chain count is an even number of 4 or more (Normal Attack);
  - when a sent attack is destroyed. Destroying a Normal Attack sends back a Reverse Attack; destroying a Reverse Attack sends back an Extra Attack (indestructible);
  - during a Fever ($10C251 not 0), each time the hit count goes up, except for the first hit.
- If no slot is free (2-17; 2-9 when $10CC00 is not 0), nothing comes out until one is free.
- The launch time of queued attacks (the run where it comes out + `LAUNCH_WAIT`) is also used to decide when to start moving to the edge (`lure_goal`). Waiting until the attack appears is sometimes too late to reach the far edge.
- Many attacks come out in the same run they are queued (about 40% in 2 records); those cannot be seen in advance. A prediction from the state one run earlier matched the run where it came out for 95% of the attacks (it is late when no slot is free; never early).
- `[agent] normal play: {...}` at the end of a match shows how far ahead the queue showed an attack (`queue_lead`) and how many it did not show (`queue_unseen`).

**Checking whether our Normal Attack is engulfed by the opponent's chain (`Agent.ENGULF_COUNT`, `--engulf-count`; off by default; counts only)**
- After a Normal Attack we sent (kind 10 in the opponent's field) launches, every `ENGULF_EVERY` runs, run the simulator `ENGULF_LOOK` runs ahead from that state. If it turns into an explosion (kind 0), it is "engulfed". An engulfed Normal Attack is sent back as a Reverse Attack.
- The lookahead runs at most once per frame, after the reply is sent and before the next state arrives (it does not delay the decision).
- In a prototype on 2 records, it caught 247 of the 248 engulfed attacks, mostly 20-50 runs ahead, with 21 false alarms, about 1.9 ms each.
- For now it only counts; the moves do not change. The results are in the `engulf_*` counts. It has not been checked in MAME yet.

**MAME comparison test (stopped early)**
- The test comparing the prefilter and the queue was stopped after 9 rounds, to put in the next 2 fixes (FIRE_MATCH and the Fever-start freeze) first.
- With so few rounds, the effect is not known yet.

## Giving the lookahead the same A as the A actually sent (`Agent.FIRE_MATCH`, `--no-fire-match`, 2026-12-18)

**What caused the hits**
- In rounds 3 and 9 of the 2026-12-18 comparison test, 2P was K.O.'d with 2 and 3 bombs left. Both went the same way:
  1. While clearing the remaining zako (goal clear), the player was hit by a zako with 1 health.
  2. The lookahead said "not hit" (first_hit 25) until 1 frame before.
  3. B was pressed during the knock-back after the hit (state 5), but no bomb fired.
  4. About 30 runs later, a nearby reaper hit.
- The lookahead expected the usual firing (`fire_at`) to destroy the zako, but the actual A was overridden by the clearing fire (`clear_fire`) and was not pressed.
- 4 of the 17 hits on 2P in the test went this way.

**Bombs during the knock-back (in the simulator, pressing B in each of 1P's states)**

| State | Bomb fired |
|---|---|
| 1 (normal) | 199/199 (2 frames after the press) |
| 5 (knock-back after a hit; 10-70 runs, mostly 30-40) | 0/300 |
| 6 (stun) | 48/164 (after recovering) |
| 3 (down / K.O.) | 0/300 |

- During state 5 the flag that blocks bombs (bomblock) stays 0, so the agent kept pressing a B that could not fire.

**What was fixed**
- When the actual A is overridden (`fire_override`: while clearing, and while not firing at the waiting position), the candidates in the lookahead get the same A (`_cand_fires`): the A actually sent in the first frame, and no firing after that (a more careful estimate, since it does not fire).
- The clearing-fire decision made for the lookahead is not counted (`clear_fire(count=False)`).
- In a smoke run (5 rounds, 1 machine): 0 errors, 0.60 hits on 2P per 10 minutes, and no hits while clearing that the lookahead missed.

## Looking past the freeze at the start of a Fever (`Agent.FREEZE_LOOK`, `--no-freeze-look`, 2026-12-18)

**How the freeze works (checked with recorded RAM and the simulator)**
- When either side's Fever starts ($10C251 or $10D251 goes 0 → 1), $10BB42 is not 0 for 36-48 frames, and the whole field stops (matched at all 21 Fever starts).
- No bomb fires during the freeze, whether B is pressed or held. The simulator reproduces the freeze.
- The freeze eats the lookahead (H = 24 frames), so a hit right after the freeze is not seen.

**An example (round 2 of the smoke run; K.O. with 1 bomb left)**
- At frame 357262, 1P's Fever started and the field stopped for 36 frames. Right after it, at frame 357299, the reaper hit.
- The box check in the lookahead said hit 1 frame ahead, but the real hit (the life dropping) was beyond H frames, so no bomb was used. The B pressed during the freeze at frame 357296 did not fire.
- In the simulator, pressing B before the freeze fires the bomb and avoids the hit.
- The records also show that the first hit in round 1 (Extra Attack, 40 → 16) and the first hit in round 3 (bubble, 40 → 32) of the same smoke run came from the same kind of freeze.

**What the agent does**
1. Check only when, for the chosen move, the box hits within H frames, the real hit looks later than `DANGER_BOMB` (10), and the field is not stopped now.
2. Run the chosen move (the same A as the candidates; after H frames, keep holding the last direction) `FREEZE_PROBE` (11) frames to see whether a freeze starts. If not, stop there (usually 0.1-0.5 ms). Even a state that does not reach the first frame boundary spins only for this many frames.
3. If it starts, count up to `FREEZE_ACT` (16) frames, leaving out the frozen ones, and see whether the life drops.
4. If it drops, check up to `FREEZE_CANDS` (12) candidates from the best the same way and switch to one where it does not drop (or, if none, where it drops latest).
5. If it drops within `DANGER_BOMB` for every candidate, bomb before the freeze.
- The log line is `[freeze] f...: the field stops in N frames (a Fever starts); ...`. `[agent] normal play: {...}` at the end of a match shows `freeze_probe`, `freeze_seen`, `freeze_danger`, `freeze_switch`, `freeze_bomb` and `freeze_ms`.

**Check on recorded states (from the actual positions, trying several moves as the chosen one)**

| Hit | When the freeze was seen | Result |
|---|---|---|
| First hit in round 1 (Extra Attack) | 11 frames before the freeze | Switch to a move that is not hit |
| Round 2 (reaper) | 11 frames before the freeze | Switch to a move that is not hit; if still there 2 frames before, bomb |
| First hit in round 3 (bubble) | 4-6 frames before the freeze | Switch to a move that is not hit |

- It took 3-5 ms per frame in the dangerous cases.
- In the MAME smoke run (still running), the `[freeze]` lines show the agent switching moves. No errors so far.

**Always look while there is an orb (`Agent.FREEZE_ORB`, `--no-freeze-orb`, 2026-12-27)**
- **Why**: at frame 44602 of the test play of 2026-12-27 21:01, a bomb was used right after an orb was destroyed. The detonation started a Fever and the freeze, and a nearby boss attack would have hit right after it.
- **Why it was missed**: step 1 above looks only when a box hits within H frames. The lookahead counts the frozen frames in H too, so close to the freeze nothing seemed to hit and no check was made.
- **Change**: while there is an orb on either field, the check is also made when no box seems to hit. Steps 2 and later are the same.
- `--no-freeze-orb` restores the previous behavior. The test results are at the end of the section on destroying the orb (`BOSS_PIN`).

## One-shot, Fever chain bridge and spawn shot (`ONE_SHOT`, `FEVER_BRIDGE`, `FEVER_SPAWN`, 2026-12-19 to 20)

All three are in `PerfectPlayer` (`tss_perfect_play.py`) and on by default. Turn them off with `--no-one-shot`, `--no-fever-bridge` and `--no-fever-spawn`.
At the end of a match, the `[agent] one-shot check: …` line shows how often each was checked and used.

**One-shot (`ONE_SHOT`, `OneShotController`)**
- A perfect needs "blast kills + 1 = zako that came". When blasts of the previous formation are still on the field and take this whole formation, there is no perfect (11 times in five records of 12/19).
- While a plan runs, before its detonation, check when a blast is on the field or the blast kills go up.
  - Look ahead with one-shot candidates (chase a target zako, or wait at an X on the zako's way; at most `ONE_SHOT_CANDS`) until the formation ends.
  - Switch only when a candidate ends in a perfect and the plan would not.
- Fire only while fewer shots are in the air than the target's health. Once one zako is lost outside the chain, stop firing.
- Test (8 cases that happened while a plan ran): perfects neither went up nor down. Where the record had the whole formation taken by blasts, the blasts sat where the zako come in (top of the screen), and no candidate's shot got there in time.

**Fever chain bridge (`FEVER_BRIDGE`)**
- A zako killed by a shot during a chain does not count as a hit. But its blast joins the chain, and zako it catches add hits (`docs/zako_and_blasts.md`, chapter 3).
- In a Fever, every hit from the 2nd sends a fast attack. Its level is set by the hit count when sent (2-5: 1, 6-10: 2, 11-15: 3, 16 or more: 4; health is level + 1; `attack_level`).
- In a Fever, while a plan runs and the 2P chain is going, check every `BRIDGE_EVERY` frames (at most `BRIDGE_TRIES` times).
  - Look ahead, until the formation ends, with the plan and with candidates that shoot one more zako of this formation.
  - Switch to a candidate that is not hit and raises the top hit count by `BRIDGE_MIN` or more (`BRIDGE_MIN_PERFECT`, and still a perfect, when the plan is expected to be a perfect).
- The look-ahead of the plan matches the real plan run.
  - It cancels shots the same way (`_filter_fire`).
  - If it gets hit, it dodges `BRIDGE_DODGE_LEAD` frames before, with candidates from the dodge table. If it is still hit, no comparison is made.
  - Only candidates that shoot into the running chain are used, and they must meet the same conditions with 1P idle (`BRIDGE_VERIFY`).
- Test (34 Fever scenes × 2): attacks sent 522 → 542, perfects 40 → 41, no damage.

**Spawn shot (`FEVER_SPAWN`, `SpawnShotController`)**
- All zako of a formation group are made on top of each other at the spawn point (outside the top of the screen, e.g. X $D000, Y $B800) and leave onto their path one at a time.
- Shots cannot reach the spawn point itself (shots vanish around Y $B250, and the player can only go to X $CFA0).
- But killing a zako that has just left, near the spawn point, makes its blast catch the rest still there, and the whole group joins the chain (the three yellow zako from frame 2137 of 20261219_230746: two shots right after they come out give 3 hits).
- During a spawn shot, no perfect is wanted. Shots are not cancelled by `_filter_fire` (to move as in the look-ahead).
- There are two uses.

*Spawn shot within a formation* (`_spawn_search`, when there is no chain-bridge candidate)
- Find the group's zako movement and the chain end frame with a look-ahead where the player does not move or fire (`_spawn_tracks`).
- Make candidates that hit a zako when it reaches shot height, before the chain ends (`_spawn_cands`; from the current height, or after moving up to `SPAWN_UP_Y`).
- Among those that shoot into the running chain, are not hit, send `SPAWN_MIN_SENT` or more attacks than the plan, and do not lower the top hit count, pick the one that sends the most (at most `SPAWN_MAX_TARGETS` targets).
- In the 34 test scenes it was never picked. The chain usually ended 3-12 frames after the check, and the plan keeps the chain going anyway.

*Spawn shot into the next formation* (`_xs_job`, `_xs_step`, 2026-12-20)
- Checked in a Fever when a formation ends with the 2P chain still going.
- After a formation ends, the next formation's zako are made at the spawn point about 20 logic frames later, and the chain lasts until the last blast is gone (about 33 logic frames). Shots take 7-20 logic frames to get there, so firing starts under that spawn point before the next formation comes out.
- The next formation's script, direction and spawn positions are known from the simulator look-ahead at formation over (all 22 places matched in record 231840; during slowdown the game logic advances only every other frame, so compare in logic frames).
- How it picks:
  1. From the state at formation over, find the next formation's zako movement and the chain end frame with a look-ahead where the player does not move or fire.
  2. Try candidates that hit before the chain ends, in look-aheads with 1P idle (`_chain_sim(after_over=True)`).
  3. Among those that shoot into the running chain and are not hit, pick the one with the largest total health of attacks sent, if it beats the estimate "if the next formation's plan is a perfect" (what the current chain sends + what the new chain sends at hits 2-n) by `SPAWN_NEXT_MIN_HP` or more.
  4. Check that it is not hit with the simulator's 1P either, and that the state now, after the checks, still meets the same conditions.
- Attacks are compared by total health, not count. Bridging sends at high hit counts, so even a few fewer attacks can be much tougher in total.
- Not used when the Fever is over `SPAWN_NEXT_FEVER_AT` logic frames after the next formation's zako appear (take the next formation's perfect bonus instead).
- Once picked, the next formation's plan is not started (survey outcome "skip"). After shooting, wait in place until the shot zako dies, then leave it to normal play.
- When something dangerous comes near, continue only when a look-ahead says `DODGE_H` more frames are not hit (`_xs_safe`); otherwise stop at once.
- Test: 55 places with "in a Fever, chain going, formation over" in three records, each run freely for 400 frames (sent attacks not removed).
  - Used at 2 places, no damage.

| Scene | Not used (top hits / attacks sent / total health) | Used |
|---|---|---|
| 230746 f=13844 | 18 / 13 / 44 | 18 / 15 / 52 |
| 231840 f=63194 | 15 / 17 / 53 | 21 / 19 / 73 |

**Test note (`tss_perfect.Env.step`)**
- With `QUIET_P1 = True`, `Env.step` removes attacks sent to 2P every frame (for building plans).
- Tests that run the agent freely in the simulator from record scenes with it have no attacks from 1P. Chains also get shorter than real, since they cannot catch sent attacks.
- The tests of the spawn shot into the next formation used `QUIET_P1 = False`. The earlier tests of one-shot, chain bridge and the spawn shot within a formation were made with attacks removed.
- The agent itself does not use `Env.step`, so real matches are not affected.

## Detonating the orb to get the Fever (aim at the orb first when clearing, `ORB_FIRST`; detonate with a charged shot, `tss_orb_charge.py`, 2026-12-20)

The orb is not destroyed by shots, only by blasts or bombs. Of the 40 orbs on 2P's side in 7 records, the 7 missed were all cases where the plan was stopped for danger or the reaper and the remaining time was not enough to reach the orb. Bombs are used only in danger, as before (never just to destroy the orb).

**Aiming first at a zako whose chain also takes the orb when clearing (`tss_zako_paths.ZakoClear.ORB_FIRST`, `--no-orb-first`)**
- When clearing the remaining zako, a zako whose chain takes the orb is chosen before any other candidate (before, its chain end was only treated as 60 frames earlier).
- In a test running freely from the frame the orb came (40 orbs), both on and off destroyed 33 and let 6 escape; only 2 scenes differed (both destroyed it a little earlier). No harm, but the misses did not decrease.

**Shooting a zako near the orb with a level-1 charged shot and detonating the orb with its blast (`tss_orb_charge.py`, `--no-orb-charge`)**
- A level-1 charged shot counts as a shot, and a zako it hits gives a blast. Released at level 1, it sends no extra attack and does not lower the gauge's maximum.
- In an orb formation (at the start of the warning, the orb preparation $10D240 = 1 is set and an orb comes in this formation), after the formation's zako come, A is held to keep a level-1 charge ready.
  - During a plan, A is held when the plan has no shots left (`PerfectPlayer.plan_fire_done`). The lookahead of the rest of the plan holds A too (`FastSim.p2_or`, `GameSim.p2_or`, `Agent.fire_hold`). Without this, a charged shot came out only in the lookahead and removed sent attacks, and the plan missed a danger.
  - In normal play, A is held without firing shots (dodging stays as it is). While zako clearing aims at a zako whose chain takes the orb, that takes over.
- While the orb is there, "release now" is looked ahead every 3 frames, and A is released if the orb goes within 100 frames with no hit for 60 frames after that. While waiting, the goal position is the one that destroys it soonest in a coarse X/Y grid of candidates.
- If the orb is expected to go anyway (the plan's chain etc.) when holding and staying, A is not released (an early release detonates it with fewer hits and the Fever is shorter).
- With no chance before just below level 2 ($1F80), A is released at level 1 and charged again. During a plan, it waits until the lookahead shows a release loses no zako outside the plan.
- `--no-orb-plan-hold` stops holding during a plan.

**Test** (40 orbs on 2P's side in 7 records. Free play from the start of the warning to 1600 frames after the orb's outcome. 1P uses the recorded input; sent attacks are kept)

| | Orbs destroyed / escaped | Fever frames | Perfects | Hits on 2P | 1P's K.O. (compared with no orb charge) |
|---|---|---|---|---|---|
| No orb charge (`--no-orb-charge`) | 30 / 10 | 31826 | 55 | 0 | — |
| Default (also holds during a plan) | 33 / 7 | 36918 | 50 | 0 | earlier in 12 scenes, later in 5, 2440 frames earlier in total, one more K.O. |
| `--no-orb-plan-hold` | 31 / 9 | 35527 | 54 | 0 | earlier in 8 scenes, later in 2, 780 frames earlier in total |

- No normal shots are fired while holding, so the total hits went down (1238 -> 1058). Still, with the extra Fever, 1P was K.O.'d sooner.
- Waiting until the expected escape before releasing (to detonate after more hits) did not raise the hits and let more orbs escape, so it is not used (31 destroyed).
- **Remaining issue**: when a level-1 charge that is no longer needed (after the orb went by the plan's chain or escaped) is released, Yan's charged shot comes out about 44 frames after the release and stays for 100 frames or more, rising slowly. It destroyed zako of the next formation and broke the perfect twice (of the 40, 3 releases were at level 1 or more). Choosing the release position and time by lookahead was also tried, but it did not work, because the next formation is not decided yet and the later moves differ from the lookahead.

**Stopping a plan bound to fail and detonating the orb (`OrbCharge.PLAN_STOP`, `--no-orb-plan-stop`, 2026-12-26)**
- **Why**: in the test play of 2026-12-26 16:52, 3 of 8 orbs escaped. For 2 of them, the chain had ended after the plan's last shot, and neither the perfect nor the orb could be reached any more. But the plan went on for 53 to 72 more frames until it judged that it had failed, and by then the orb was out of reach (0 of 90 positions tried). A level-1 release while it was waiting would have detonated the orb.
- **How**: with no shots left in the plan and the orb on the field, the lookahead shows every 6 frames what happens if the plan just goes on (0.7 ms each on average). If neither the perfect nor the orb is reached, the plan is stopped at once to detonate the orb (zako clearing shoots a zako whose chain also takes the orb with normal shots, or the charged shot destroys a zako near it). If either is expected, the plan goes on as before.
- After stopping, it is left to zako clearing only while clearing aims at a zako whose chain takes the orb right now. When it no longer does, the charge is held again.
- **Care taken in the judgement**: at first, some plans that would have succeeded were judged as failing, for two reasons: (1) the moment when a shot just fired is not an object yet was taken as the end of the chain, and (2) when 1P was K.O.'d in the lookahead, all zako disappear, and this was counted as a failure. Now the chain is over after 10 frames with neither blasts nor our own shots, and nothing is decided when 1P is K.O.'d. After that, in a test that did not stop the plans (the 71 formations below, 4 times each), all 32 judged as failing did fail.
- The lookahead of the rest of the plan is now in `PerfectPlayer.rest_inputs`, shared with the boss lure (`tss_boss_lure.py`). Its plan time was one frame late, and this was fixed as well, so "does continuing the plan send a boss attack?" is predicted more exactly too.
- Not used without the fast lookahead (`_tss_fastsim`) or with `--no-orb-plan-hold`.

**Test** (all 71 formations in which an orb came to 2P in the last 4 test plays. Free play for 700 frames from the start of the warning, 3 times each from different start frames: 211 runs, without 2 that could not run because they started from a mid-logic frame. 1P uses the recorded input)

| | Orbs destroyed / escaped / 1P K.O.'d before either | Fever frames | Perfects | Hits on 2P / bombs | 1P's K.O. |
|---|---|---|---|---|---|
| Before | 175 / 27 / 9 | 56964 | 181 | 0 / 5 | 109 |
| Now | 188 / 17 / 6 | 60690 | 179 | 0 / 2 | 114 |

- The new version stopped the plan midway in 44 runs, and the orb was destroyed in 42 of them (33 by the shots of zako clearing, 6 by the charged shot, 3 otherwise; the median from the stop to the detonation is 40 frames).
- **Test from the real situations**: reading the states of the real play in order, the plan would have been stopped in 18 of the 71 formations. Both versions were run 4 times each from just before that point: orbs destroyed 44 -> 64 of 72, 1P K.O.s 48 -> 64, hits on 2P 0 in both.
  - Of the 13 orbs that escaped in the real play, 6 escaped all 4 times with the previous version and were destroyed all 4 times with the new one.
  - In the 10 formations where the orb had been destroyed anyway, the mean length of the fever at its start is 538 -> 537 frames: not shorter.
  - One scene got worse (formation 25). After the stop, zako clearing and the charge took turns several times, and the orb was not destroyed in any of the 4 runs (4 of 4 with the previous version; 1P was K.O.'d in all 4 with both versions).
- **Effect elsewhere**: in 24 matches each at the real pace (16.9 ms per frame, 3,000 frames per match, `--workers 3`), previous / new version: hits 0 / 0, bombs 1 / 1, perfects 84 / 86, attacks sent 1603 / 1657, mean reply time 0.36 / 0.36 ms. Nothing got worse.
- **Real play in MAME**: in the test play of 2026-12-26 23:07 (10 rounds) it worked twice (frames 55778 and 77927, formations 1 and 27), and the orb was destroyed both times.

**Aiming at a zako that takes the orb comes first (`Agent.ORB_AIM_FIRST`, `--no-orb-aim-first`, 2026-12-27)**
- **Why**: in the test play of 2026-12-27 11:44, one orb escaped (frame 18370, formation 25). After the plan was stopped, zako clearing aimed at a zako whose chain also takes the orb, but hit it about 8 frames late, and its blast did not reach the orb.
- **How**: only while clearing aims right now at a zako whose chain also takes the orb:
  - **Shoot at the moment it hits**: also with a sent attack above the player, shoot as soon as the shot is known to hit. Before, an attack above meant firing at a fixed interval without looking at whether it hits. When it would not hit, the usual firing goes on and shoots down the attacks coming from above.
  - **Before the boss**: with a boss on our own field, go to the position to shoot that zako, not under the boss.
  - **Not from where the boss blocks the shot**: the boss stops shots, so they do not reach a zako above it. Positions below the boss's hit box (+-26 dots) widened by the shot's width (6 dots) are not used. If no other position is left, the boss is shot as before.
- Moves without a hit still come first, and no bombs are used for the orb.
- `--no-orb-aim-first` restores the previous behavior of all three.
- **Care taken**: at first, "release A and shoot in the next frame" was simulated as "keep it released". Moves that get through by shooting down an attack then looked dangerous, and in one scene the orb was no longer destroyed. The lookahead now uses the firing that really follows.

**Test** (with the clock stopped, to compare both versions under the same conditions; previous / new version)

| | Orbs destroyed | Escaped | Hits on 2P | Bombs of 2P | Attacks sent | Perfects |
|---|---|---|---|---|---|---|
| 39 scenes that aimed at a zako that takes the orb x 8 kinds of start (312 runs) | 264 / 293 | 45 / 16 | 0 / 0 | 13 / 6 | 5480 / 5903 | 150 / 150 |
| 71 formations in which an orb came to 2P x 3 (213 runs) | 190 / 195 | 13 / 8 | 0 / 0 | 5 / 3 | 4521 / 4735 | 177 / 176 |
| 72 scenes in the middle of a round x 3 (216 runs) | 60 / 60 | 9 / 9 | 0 / 0 | 3 / 3 | 4565 / 4458 | 250 / 247 |
| 22 scenes with bombs or hits x 4 (88 runs) | 5 / 5 | 0 / 0 | 0 / 0 | 16 / 16 | 1284 / 1282 | 21 / 19 |

- In the scene that led to this, the orb escaped in 5 of 8 runs with the previous version and in none with the new one.
- One scene got worse (formation 29, together with a boss): an orb that was destroyed with the previous version escaped in 3 of the 312 runs and in 2 of the 213 runs.
- **Matches at the real pace** (24 each, 3,000 frames per match, `--workers 3`): hits 0 / 0, bombs 0 / 0, perfects 90 / 91, attacks sent 1669 / 1655, orbs that escaped 1 / 0, mean reply time 0.29 / 0.29 ms (maximum 23.8 / 25.4 ms). Nothing got worse.
- **Replays of records** (4 records, 101,579 frames): with `--no-orb-aim-first`, all replies are the same as those of the previous version. The Japanese and English versions also reply the same.

**Do not go where the boss and the edge close in (`Agent.BOSS_PIN`, `--no-boss-pin`, 2026-12-27)**
- **Why**: a bomb was used at frame 30800 of the test play of 2026-12-27 16:31. Because of `ORB_AIM_FIRST`, the agent aimed at a zako at the left edge before the boss, and the boss came down and closed the way out.
- **How**: when a zako that takes the orb would be aimed at before the boss, and both of these hold, the boss is shot as usual instead of going after the zako:
  - The room between the boss (widened by the shot's width) and the edge, on the side of the shooting position, is narrower than 28 dots (`BOSS_PIN_ROOM`).
  - It is still narrow 60 frames later (`BOSS_PIN_LOOK`), and the boss has come down close to the height of the shooting position (within 40 dots, `BOSS_PIN_ABOVE`).
- The lookahead runs only once every 8 frames and takes less than 1 ms. Once the boss is seen to come down, the boss comes first for 60 frames.
- It is shown as `[boss] f...: the boss will come down beside the position ...`. `--no-boss-pin` restores the previous behavior.
- **Trade-off**: fewer bombs, but a few more orbs escape.

**Test** (version with both `FREEZE_ORB` and `BOSS_PIN`; with the clock stopped, to compare under the same conditions; previous / new version)

| | Bombs of 2P | Orbs that escaped | Hits on 2P | Attacks sent | Perfects |
|---|---|---|---|---|---|
| Bomb scene B (frame 30800 of 16:31) x 32 | 24 / 16 | 0 / 4 | 0 / 0 | 965 / 960 | - |
| Bomb scene D (frame 44602 of 21:01) x 32 | 2 / 0 | 0 / 0 | 0 / 0 | 766 / 776 | - |
| 39 scenes that aimed at a zako that takes the orb x 8 kinds of start (312 runs) | 6 / 7 | 16 / 16 | 0 / 0 | 5903 / 5672 | 150 / 154 |
| 71 formations in which an orb came to 2P x 3 (213 runs) | 3 / 3 | 8 / 10 | 0 / 0 | 4735 / 4572 | 176 / 181 |
| 72 scenes in the middle of a round x 3 (216 runs) | 3 / 0 | 9 / 12 | 0 / 0 | 4458 / 4362 | 247 / 247 |
| 22 scenes with bombs or hits x 4 (88 runs) | 16 / 17 | 0 / 0 | 0 / 0 | 1282 / 1289 | 19 / 20 |

- The 16 bombs left in scene B come from the starts 60 and 100 frames before the bomb (8 each), the same number as with the previous version. From the starts 150 and 220 frames before, they went from 8 to 0.
- The room and the other values were chosen by looking at scene B and 3 of the 39 scenes.
- **Matches at the real pace** (24 each, 3,000 frames per match, `--workers 3`): no hits on 2P, no bombs by 2P and no errors with either version. 88 / 90 perfects, 1,644 / 1,665 attacks sent, 20 / 20 orbs destroyed, 0.37 / 0.36 ms per reply on average. `BOSS_PIN` never came into play in these matches.
- **Replays of records** (10 records, 267,033 frames): with both options off, all replies are the same as those of the previous version. The Japanese and English versions also reply the same.

## Luring returned reverse attacks into blasts to send a boss attack (`tss_boss_lure.py`, `--no-boss-lure`, 2026-12-22)

Destroying 3 reverse attacks by blasts within one chain turns the third one into a boss attack (while our boss is not out; `docs/attacks.md`). When the opponent destroys 3 or more of our normal attacks, 3 or more reverse attacks come back, and we lure them into zako blasts. When a boss attack can be sent, a perfect plan is given up midway.

- **When**: our boss is not out, and "reverse attacks on the field and in the queue + those destroyed in the current chain (`$10D8F3`)" is 3 or more. While the opponent's chain is running, our normal attacks on the opponent's field are counted too (`EARLY`). A reverse attack aims at our position at the moment it leaves the opponent's field, so it is easier to lure if we choose our position before that.
- **Search**: random moves "go to a position, from some time on go to the next one, and from some time on shoot until a chain starts" are simulated (up to 2 per frame). When a move sends a boss attack and is not hit for 45 frames after it, it is simulated once more with 1P holding its current input (`CONFIRM`); if the result is the same, we switch to that move.
- **During a plan**: if continuing the plan is predicted to send a boss attack, the plan goes on. It is given up only when it is not.
- **While moving**: every 4 frames the rest of the move is simulated again from the real state. If the boss attack is not predicted any more, we search again, and go back to the usual play if nothing is found (at once if we would be hit; see "Give up at once when a hit is predicted" below). Bombs are not used for this.
- Not used while a level-2 charge for an extra attack is held, or without the fast simulator (`_tss_fastsim`).

**Test 1** (104 scenes in 7 records where 3 or more reverse attacks came back. 1P uses the recorded input)

| | Scenes with a boss attack | Perfects (judged by the game) | Hits on 2P |
|---|---|---|---|
| Off (`--no-boss-lure`) | 26 | 29 | 0 |
| Default | 55 | 24 | 0 |
| Do not count normal attacks on the opponent's field (`EARLY = False`) | 50 | 22 | 0 |
| Give up a plan only once 3 reverse attacks are there (`PLAN_N = 3`) | 53 | 25 | 1 |
| About 5 times more simulation (24 ms per frame on average, too slow in practice) | 63 | 22 | 0 |

- The simulation takes 5 ms per frame on average.
- Most of the remaining scenes have only 3 to 5 reverse attacks, or no zako on the field.

**Test 2** (MAME matches. 1P is the version used for comparison tests. Two runs of 25 in-game minutes each, about 48 minutes in total each)

| | Boss attacks (by chains) | Perfects | Bombs used by 2P | Hits on 2P | Bombs used by 1P |
|---|---|---|---|---|---|
| Off (`--no-boss-lure`) | 25 | 44 | 8 | 0 | 5 |
| Default | 47 (45 of them by lure moves) | 48 | 10 | 1 | 10 |

- 58 lure moves were started; 45 sent a boss attack, and 13 were stopped because it was not predicted any more. A plan was given up 17 times. No reply was late in the part where they were counted (about 52,000 frames of the first run).
- The one hit on 2P (a K.O. by a reaper) came about 10,000 frames after the last lure move had started, when the opponent's boss and a reaper drove us into a corner (no bombs left).
- 1P took no damage in any of the matches, so the effect on winning has not been confirmed.

### Give up at once when a hit is predicted (`HURT_NEAR`, 2026-12-26)

In the test play of 2026-12-26 (record `20261226_151922`, frame 22761) one bomb was used in the middle of a lure move. It started with a slowdown: the game went on by one step before the agent could decide, so a move down between two attacks came too late (0.02 to 0.06% of the game's steps go by without a decision). Right after that, the simulation said "hit in 16 frames", but the move went on while searching for another one (`KEEP_LOST`, 6 game steps; 12 frames here because of the slowdown), and by then every way out was closed.

- When a hit is predicted within 60 frames (`HURT_NEAR`), we do not go on searching but go back to the usual play (dodging) at once. If the chance is still there, a new move is searched for from the next frame on.
- When the game went on by a step without a decision, or the state prepared by the think-ahead was wrong, the rest of the move is simulated again at once instead of after 4 frames.
- When the rest of the move is simulated again, we look for a hit for at least 40 frames (`SAFE`), even if the chain is over.
- In the `[agent] boss lure` line shown when MAME disconnects, `lost` counts the moves given up, and `hurt` those given up because a hit was predicted.

| Test (the game run in the lookahead emulator) | | Before | Now |
|---|---|---|---|
| This scene (60 runs with different random numbers and check times) | Bombs used | 27 | 0 |
| | Boss attacks sent | 33 | 56 |
| 19 other scenes where a lure move was given up (3 test plays; 95 runs with different starting times) | Bombs used | 1 | 0 |
| | Boss attacks sent | 69 | 67 |
| Matches (at the real pace; 24 each, 3,000 frames per match) | Hits on 2P / bombs used by 2P | 0 / 2 | 0 / 1 |
| | Boss attacks sent | 31 | 31 |
| | Perfects (per minute) | 8.6 | 9.0 |

In the matches no lure move was given up because of a predicted hit, so the differences there are random variation (the matches only check that nothing else got worse). When the 3 records of the test play were replayed from a point after the lure moves that changed, the replies were the same as before in all 35,477 frames.

## Faster replies after a reaper appears (2026-12-23)

In recordings of 9 scenes with a reaper, 38% of the replies did not make it within one frame (16.7 ms).

1. **Faster lookahead** (`--no-hle` disables part of it) and **reaper prediction in C** (disable with `--no-death-c`).
   Neither changes the results (README_fastsim.md). The reaper prediction used to take about 2.8 ms per frame on average.
   (On 2026-12-26 the lookahead became about 3 times faster still; disable with `--no-dec`. See "Faster lookaheads and checks" below.)
2. **What is loaded at startup is excluded from garbage collection** (`gc.freeze`). Each time the millions of values in the plan JSON etc. were
   re-examined, about once per 1,000 frames, the reply stopped for around 200 ms.
3. **The state from MAME is received in bulk** (`SockConn`). Previously there was one receive call per byte (about 1,200 per frame).
4. **The deadline for evaluating candidates counts from the arrival of the state** (`FRAME_EVAL_MS` 13 ms, `--frame-eval`; 0 = off).
   `--eval-budget` (10 ms) counts from the start of the decision, so frames with long work before it (luring reverse attacks, clearing zakos, etc.) were late.
   Even when that work is long, evaluation gets at least `EVAL_MIN_MS` (4 ms).
5. **Lighter computation for clearing zakos** (`ZakoPaths.predict_seq` etc.; same results in 29,186 recorded frames; about 26% shorter).

Time to reply when the recorded states are sent in order at 60 fps (Linux; the left two columns are while a reaper is out, the right two while none is):

| | Before | Now | Before | Now |
|---|---|---|---|---|
| Replies | 4,995 | 4,995 | 956 | 956 |
| Mean | 12.61 ms | 7.29 ms | 8.09 ms | 6.10 ms |
| 90% | 23.44 ms | 14.39 ms | 17.68 ms | 14.07 ms |
| 99% | 35.43 ms | 19.92 ms | 25.17 ms | 20.19 ms |
| Max | 255.7 ms | 37.7 ms | 215.8 ms | 36.6 ms |
| Over 16.7 ms | 1,888 (37.8%) | 121 (2.4%) | 117 (12.2%) | 18 (1.9%) |

With all time limits removed, the replies before and now were the same in all 10,481 states.
In 63 free-running matches each from scenes with a reaper (run in the lookahead emulator, where the game waits for the reply), 2P was hit 0 times both before and now,
and used 1 bomb before and 3 now. Timing on Windows and in real MAME matches has not been measured.

## Faster lookaheads and checks (2026-12-26)

To make fewer replies miss the frame (16.7 ms), the lookahead itself and the Python called during lookaheads became faster, and
checks that are not expected to finish in time are now put off to the next frame.

1. **Decode the instructions beforehand in the lookahead** (disable with `--no-dec`; README_fastsim.md, "Decoding the
   instructions beforehand"). Lookaheads became about 3 times faster. The results do not change.
2. **Lighter Python called every frame during lookaheads**. The lookaheads for the one-shot, the chain bridge, the rescue and others
   inspect the position in a Python function every frame. With the faster lookahead, this part came to take most of the time.
   - The slots that hold a formation zako are found without checking the 30 objects one by one (`tss_perfect.zako_mask`).
   - Lookaheads whose returned list is not used make no record of each frame (`tss_perfect.run_quiet`).
   - Only the needed parts of the RAM are read. When 1P presses nothing in the lookahead, no Python is called for 1P's input (`no_input`).

   When the old and the new functions were run one after the other from the same positions during matches, the results of about
   14,000 lookaheads were all the same. One lookahead of the one-shot check went from 4.1 to 1.3 ms (together with 1).
3. **Put the next lookahead off to the next frame when it is not expected to fit in the soft time `FRAME_SOFT` (12 ms)**
   (`PerfectPlayer._run_job`, `JOB_MARGIN`). The checks of moving to the edge, the one-shot, the chain bridge and the spawn shot, and
   the check after a dodge of whether the plan has collapsed, are split per lookahead. Before, new lookaheads were started until the
   soft time had passed, so the reply was late when one started just before it. Now one is started only if 1.2 times the longest one of
   this frame fits in the time left. Because of this, a check can finish about one frame later.

Comparison (matches with the game run in the lookahead emulator; 2P with 9 characters, 24 matches each, 3,000 frames per match; Linux,
3 matches at the same time):

| | Before | Now |
|---|---|---|
| Mean time to reply | 2.86 ms | 1.73 ms |
| 99% | 17.1 ms | 9.9 ms |
| Replies over 16 ms | 929 (1.3%) | 83 (0.1%) |
| Perfects (per minute) | 8.5 | 8.6 |
| Attacks sent (per minute) | 78 | 79 |
| Hits on 2P / bombs used by 2P | 0 / 3 | 0 / 2 |

Most of the replies that still take more than 16 ms are the rescue and the check of dodges. When a decision is urgent, they use up to
`--frame-budget` (30 ms). Timing on Windows and in real MAME matches has not been measured.

## Thinking about the next state in the idle time, and sharing the evaluation among several CPU cores (`Ahead`, `--workers`, 2026-12-26)

Two mechanisms make the replies still earlier. Neither changes how the moves are chosen.

1. **Thinking about the next state in the idle time** (thinking ahead; `tss_p2_agent.Ahead`; on by default, turned off by `--no-ahead`).
   Until now Python only waited between sending a reply and the next state arriving (about 16 ms, while MAME runs the next frame). In this
   time the state one frame ahead is now built with the lookahead and the input just sent, and the decision for it is made. When the next
   state arrives, it is compared with the built one; if they are the same, the prepared input is sent at once. If not, the agent thinks
   about the state that arrived, as before.
   - The buttons 1P (the opponent) will press are unknown, so the lookahead assumes that 1P keeps holding the current ones. In frames where
     1P changes the buttons, the state being thought about is one frame old only for the 1P player, shots and charge gauge. The 2P field
     is the same.
   - When other values differ too (1P used a bomb, the random numbers shifted, the reply was late and the game went on with another input,
     etc.), the prepared input is not used. In the 56,247 states of three real match records this happened 52 times (0.09%). After a
     difference, thinking ahead pauses for a short while (4 decisions; doubled each time it differs again).
   - When the next state arrives before the thinking has finished, it is compared in the same way after the thinking ends.
   - Not used in demo and practice (`--perfect-demo`, `--perfect-menu`, `--practice-1p`) and with `--sim unicorn`.
   - When the connection to MAME ends, the number of times it was used etc. is shown in the line
     `[agent] think ahead: ready when the state arrived ...`.
2. **Sharing the evaluation of the candidates among several CPU cores** (`--workers N`, `tss_score_pool.py`; README_fastsim.md explains how).
   The candidates of the evaluation in C (`score_plans`) are shared among N processes, the agent itself included. The evaluation takes about
   1/1.6 of the time with 2 and about 1/2.1 with 3.
   - The results are the same as without sharing: all replies were identical for all 79,729 states of three real match records (compared
     with `--no-ahead`).
   - Until now, `--workers` (2 or more) could not be used together with the evaluation in C (2026-12-08); giving it switched back to
     evaluating each candidate in Python. In the version just before this section, the agent was faster without it (the mean time to
     reply was 1.09 ms without it and 1.22 ms with `--workers 3`).
   - The evaluation takes only about 15% of the time of a decision, so almost all of the gain comes from 1. Number 2 helps when thinking
     ahead could not be used and when there is much to think about.

Comparison (matches with the game run in the lookahead emulator at the real pace, 16.9 ms per frame; the opponent is the previous version; 2P
with 9 characters, 24 matches each, 3,000 frames per match; Linux, 4 CPU cores, 3 matches at the same time):

| | Before | Now (`--workers 3`) |
|---|---|---|
| Mean time to reply | 1.44 ms | 0.36 ms |
| 95% | 4.4 ms | 0.5 ms |
| 99% | 7.9 ms | 1.0 ms |
| Replies over 8 ms | 693 | 33 |
| Replies over 16 ms | 31 | 11 |
| Perfects (per minute) | 8.5 | 9.0 |
| Attacks sent (per minute) | 79 | 82 |
| Hits on 2P / bombs used by 2P | 0 / 1 | 0 / 0 |

In 70,192 of the 72,000 frames the input was ready when the state arrived (the next state came before the thinking had finished 40 times).
The replies that still take more than 8 ms are situations in which the thinking does not fit in one frame even ahead of time (in the cases
examined, the check of dodges and the rescue). The differences in strength are within the random variation.

It also worked in a test play on Windows and MAME (2026-12-26, `--workers 3`, 10 rounds): in 61,598 of 62,859 decisions (98%) the input
was ready when the state arrived. The prepared state was different 65 times, and the next state came before the thinking had finished 80
times. In every frame of the rounds, the input the game received was the agent's reply.
