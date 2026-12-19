# Tool for searching plans offline (tss_plan_tool.py)

For formations where the agent did not get a perfect, or formations you specify, this searches offline for perfect plans and
adds them to the agent's plan library (`perfect/tss_perfect_lib.json`). It works in the Windows command prompt.

## Requirements

- Python 3.10 or later (64-bit version from python.org)
- The agent set (the folder where `tss_agent_perfect.zip` was extracted). This tool is used in that folder too
- The `.pyd` of the fast lookahead (included in the set). It also works without it, but then needs unicorn (`pip install unicorn`) and is many times slower
- Your own `twinspri.zip` and `neogeo.zip`

## Simplest usage (search_failures.bat)

1. Open `search_failures.bat` in Notepad and edit the settings near the top.
   - `ROM`, `BIOS`: locations of the ROM files
   - `AGENT_REC`: records of the agent's test play (made with `tss_p2_agent.py --record rec`)
   - `HUMAN_REC`: records of human play (used as hints; either 1P or 2P side. If you have none, the same as `AGENT_REC` is fine)
   - `JOBS`: number of parallel searches (about the number of CPU cores - 1)
2. Running `search_failures.bat` does the following 3 steps in order.
   1. List from the records the formations where the agent (2P) did not get a perfect (`failures.txt`)
   2. Search for plans for those formations (`found.json`)
   3. After confirmation, add the found plans to the library (a backup is saved to `perfect\backup` before adding)
3. Restart the agent and it uses the new plans.

## Commands (plan_tool.bat or python tss_plan_tool.py)

| Command | What it does |
|---|---|
| `failures records... -o failures.txt` | lists 2P's formations in the records and writes those that were not perfects to `failures.txt` (one "character_number key" per line) |
| `search --rom ... --bios ... --from failures.txt [--records records...] [--jobs N] -o found.json` | searches plans for the listed formations |
| `search --rom ... --bios ... --char 3 --keys 25/1@12,6/1@15 -o found.json` | searches plans for the specified character and formations |
| `add found.json --rom ... --bios ... [--first]` | adds the found plans to the library |
| `status [--char 3 --missing -o missing.txt]` | number of formations with plans per character and speed (`--missing` lists formations with no plan) |

**Key**: "script/direction" (at speed 9) or "script/direction@speed". Script 0-39, direction 0 / 1, speed 8-20.
Character numbers are 0-12 (0 Load Ran, 1 Mackey & Pentel, 2 Arthur, 3 Yan, 4 Griffon, 5 Ria, 6 Tinker & Linker,
7 Nanjamonja, 8 de Kesbey, 9 Sprites, 10 Dark Ran, 11 Mevious, 12 Memory Queen).

### Search methods (--method)

- `sim`: search with the simulator only. Finds candidate zako and times for detonation (the player waits at 3 waiting positions), turns them into shot sequences and checks them.
  Takes about 3 minutes per formation (up to about 10 minutes).
- `human`: make plans from perfects of the same formation, direction and speed in records of human play (`--records`). Traces the human's movement; if that fails, remakes the plan
  using how the human did it (zako and time of detonation, pre-shooting) as hints. `--mirror` also uses records of the other direction, mirrored.
- `both` (default): both.

Found plans are checked from that character's starting state (`perfect\char_bases\base_c<number>.tssrec`) with 6 slightly shifted starts.
Only those that succeed in at least 2 of the first 3 shifted starts are written to `found.json`.

### Notes on add

- New plans are used only by the character they were searched for (the plan's `for_chars`). Other characters' plans are unchanged.
- With `--first`, that character uses the new plans before the existing ones. Without it, they are used only when the existing plans cannot be used.
  Formations chosen by `failures` already have plans, so replacing them requires `--first`.
- The player paths of the added formations (`perfect\tss_plan_paths.json`; used for reaper prediction) are rebuilt.
- The table of times when dodging is allowed during a plan (`perfect\tss_dodge_profiles.json`) can hold only one plan per formation,
  so it is not rebuilt (rebuilding would make the table entries for other characters' plans unusable). New plans do not dodge midway;
  when in danger, the plan is abandoned and the agent switches to evasion.
- To undo, copy the backup file shown over `perfect\tss_perfect_lib.json`.

## Notes

- The reason the agent missed a perfect is not necessarily the plan (it dodged a sent attack, replies were late, etc.).
  In the 2026-12-02 test play, the main cause was a lookahead bug (ROM areas being overwritten; fixed).
  It is recommended to test-play again with the fixed agent before choosing formations with `failures`.
- A plan that succeeds in the simulator does not necessarily succeed in real matches (slight differences from MAME, opponent attacks, etc.).
  Check with test play after adding.

## Searching for plans faster than the current ones (tss_plan_faster.py, 2026-12-09)

Searches offline on your own PC for plans that decide the perfect earlier than the plans the agent uses now. Upload the result
file to the Claude Code conversation and the plans can be merged into the library of the agent under development.

### Usage

1. Open `search_faster.bat` in Notepad, edit the settings near the top and run it.
   - `ROM`, `BIOS`: location of the ROM files
   - `CHARS`: character numbers to search (comma separated; default 3)
   - `HUMAN_REC`: human play records (used as hints; leave as is if you have none)
   - `JOBS`: parallel jobs (about the number of CPU cores - 1)
   - `HOURS`: stop starting new formations after this many hours (0 runs to the end)
   - `SIDE`: leave empty (default) to search for faster plans. With `same` / `opp` / `both`, search for plans that succeed
     more often when the player is on that side of the center line (`same` is the side the formation comes from, `opp`
     the other side; see "Searching plans for each side of the player" below)
   - `SIDE_SLACK`: with `SIDE`, plans up to this many frames slower than the main plan are also taken (default 30)
   - `OUT`: result file (default `faster_result.json`)
   If you stop it (close the window or press Ctrl+C), running it again continues where it stopped. The result file is
   rewritten each time a formation is finished, so a partial file can be used as it is.
2. Upload the result file (`faster_result.json`) to the Claude Code conversation and ask it to merge the plans.
   Claude Code merges them with `python tss_plan_faster.py merge <file> --rom ... --bios ...`.
3. Test-play with the merged agent.

The commands can also be used directly:

| Command | What it does |
|---|---|
| `search --rom ... --bios ... [--chars 3,12] [--keys 25/1@12,...] [--speeds 9-14] [--records records...] [--jobs N] [--hours H] [-o file]` | search for faster plans |
| `search ... --side same\|opp\|both [--side-slack 30]` | search for plans that succeed more often for each side of the player ("Searching plans for each side of the player" below). 2026-12-15 |
| `show file` | list the results (for each character and formation, the perfect frame and robustness of the current and new plans) |
| `merge file --rom ... --bios ... [--dry-run] [--chars 3]` | check the results again and merge them into the library (where the agent under development is) |
| `nominal --rom ... --bios ... [--chars 2,5] [--keys ...] [--jobs N] [--dry-run]` | check the plan the agent picks for each character with the unshifted start (exactly at the plan's waiting position) and stop using plans that fail for that character (`chars`, `chars_even`, `chars_fever` set to 0). 2026-12-11 |
| `sides --rom ... --bios ... [--chars 1,2] [--keys ...] [--jobs N] [--what both\|normal\|slow] [--dry-run]` | measure the successes of plans when the player starts on the same side or the opposite side of the center line (`chars_side`) and write them to the library. The agent uses them to choose plans by the player's side when a formation appears ("Choosing plans by the player's side" in README_start_survey.md). Builds dodge tables and player paths for the plans chosen by side if missing. 2026-12-15. With `--what slow`, the successes with the player right after contact (299 left on the timer, 3 spots on that side) are written to `chars_side_slow` and summarized |
| `waits --rom ... --bios ... [--chars 1,2] [--keys ...] [--jobs N] [--min-gain 2] [--no-path] [--dry-run]` | for formations whose zako move the same wherever the player is when they appear (`wait_forms`), choose the waiting position and control (as the plan says / by hit frames) of the main plan again for each character and write them to the library (`waits`; "Waiting positions for each character" below). 2026-12-16 |

### Waiting positions for each character (waits, 2026-12-16)

In formations whose zako do not depend on where the player is when they appear (1, 3, 5-11, 15, 17, 19, 20, 23-25, 27-30;
`wait_forms` in the library), a plan is not tied to its waiting position as long as the zako are shot the same way. `waits`
chooses the waiting position of the main plans of these formations again for each character.

1. From the current waiting position (`px`, `py`), the successes from 6 starts (shifted by +-8 dots) are counted for the
   normal player and for the player right after contact (299 left on the timer).
2. On a grid with X at +-12, 24, 36 dots from the waiting position and Y from $5000 to $8000, the points more than 8 dots
   away from the waiting position are tried once each, normal and right after contact. Of the points where both succeed,
   the nearest 8 are checked from the same 6 starts.
3. If a point has at least as many normal successes and at least `--min-gain` (default 2) more successes right after
   contact, the point with the most successes right after contact, then the most normal successes, is written to the
   plan's `waits` (X, Y and successes for each character). If none is found, a value written before is removed.
4. Control by hit frames (below) is also measured from the same 6 starts at the waiting position and taken if it succeeds
   more often than the grid points under the same conditions (the grid point if equal). `path` and `shots` are written to
   `waits`; X and Y are the waiting position. `--no-path` skips this comparison.
5. When `waits` has a value for the character, the agent goes there and waits instead of `px`, `py`. With `path`, it moves
   with control by hit frames instead of the plan. Neither is used in formations with equal health, during a fever or when
   going for a star. `--no-wait-pos` turns both off; `--no-path-ctl` turns off only control by hit frames.

Control by hit frames (`tss_perfect.PathController`):

- The player's position at each frame when the plan is followed from its waiting position (the path, written in `path` as
  runs of moves) and the frame and height where each shot hit (`shots` = [frame fired, frame hit, height]) are recorded. A
  shot that touches a zako stops there and disappears a few frames later, so the stop is taken as the hit (shot objects
  $105B00, $105C00).
- A shot is fired at the frame when, from the current height at the current shot speed ($2C0 normally, $240 right after
  contact), it reaches that height at the recorded hit frame. When lower than the path, it fires earlier and follows the
  path that much ahead. From 6 frames before a shot, it goes straight to that shot's X (right after contact the player is
  also slower: $D0 -> $A0).
- Started from the waiting position without contact, it moves the same as the plan (same hit frames).
- A form that does not fix the firing height (always firing from the current height) was also tried, but as there can be at
  most 2 shots, plans that fire several shots in a row while moving up gave no shot when fired from lower, so it was not
  usable.

Over all characters, the waiting positions of 1376 of 6240 pairs were chosen again (the version without control by hit
frames), and the successes from 6 shifted starts (of 37440) went from 36845 to 36931 for the normal player and from 14298 to
20490 right after contact. In the MAME demo (character 3, the 114 pairs with new waiting positions, without choosing by side or
right after contact), perfects starting right after contact were 175/203 (27/140 with `--no-wait-pos`) and normal ones
107/115 (104/113).

Comparing control by hit frames too, 1864 pairs were chosen again (564 of them with control by hit frames): normal 36845 ->
36948, right after contact 14298 -> 23092. In the MAME demo (character 3, the 67 pairs that took control by hit frames),
perfects starting right after contact were 100/152 (6/100 with `--no-path-ctl`) and normal ones 88/97 (95/100; most of the
difference came from the first formation of a demo or right after being hit. A demo of only 3/0@20 gave 23/23).

When plans are replaced by `merge` or other commands, measure `waits` again.

### Searching plans for each side of the player (--side, 2026-12-15)

When a formation appears and the player is far from the plan's waiting position, on one side of the center line, the agent
switches to a plan that succeeds more often when started from that side (`chars_side`; "Choosing plans by the player's side"
in README_start_survey.md). With `--side`, search looks for plans for this switch instead of faster plans.

1. For each character, formation and side, the plan the agent now uses on that side (the main plan and
   `PerfectPlayer.side_pick`) is started with the player at the 3 spots on that side (`PerfectPlayer.SIDE_STARTS`) and the
   successes are counted. If all 3 succeed, nothing is searched. Pairs with fewer successes in the library (measured by
   `sides`) are searched first. So the later part is a run of pairs where all 3 succeed, which finish one after another
   without a search (the log says "no search needed (side_ok)": they are not skipped; the check confirms that the current plan
   is enough on that side).
2. Candidates (`lib`, `human`, `sim` of `--method`) are tried from that side in the same way, and those that succeed more
   often are kept. They must also succeed at least twice from the normal starts (3 starts around the waiting position),
   finish the perfect no more than `--side-slack` frames (default 30) after the main plan, and, started right after contact,
   not succeed more than `--dmg-tol` times less than the current plan. The one with the most successes from that side,
   then the fastest, is chosen.
3. `merge` checks them again and appends the taken plans after the formation's plans. The main plan does not change; the
   agent chooses them only when the player is on that side (not in formations with equal health or during a fever). If the
   same `merge` replaces the main plan of the same character and formation with a faster plan, the side plan is not taken
   (search again).
4. Faster plans found without `--side` also get their side counts (`chars_side`) measured and written when `merge`
   merges them (2026-12-15). The former main plan stays, so if a faster plan is weak on a side, the agent switches to the
   former plan or another one on that side. The report shows the side counts of the current and new plans. Dodge
   tables are built for former plans chosen by side if missing.

### How search works

For each character and formation with a current plan (by default, formations whose library perfect frame is late first):

1. Measure the frame where the perfect is decided with the plan the agent uses for that character (chosen as in `PerfectPlayer.lookup`).
2. Make candidates (`--method`; default `all`).
   - `lib`: other plans of the same formation (in the library but unused because an earlier plan is chosen first), and mirrored
     plans of the other-direction formation
   - `human`: made from the perfects in human play records (`--records`) (same as `human` in `tss_plan_tool.py`).
     Perfects caused by the blast of the previous formation, those where the star coin was taken and those of incomplete
     formations (fewer zako appeared than the formation has) are not used
   - `sim`: simulator search. For each of 3 waiting positions (7 with `--wide`), detonation candidates are tried earliest first,
     only up to the time that could still end earlier than the current plan (`t_max` of `tss_perfect.find_windows`), and turned
     into shot sequences. Up to `--windows` (default 40) candidates are tried per waiting position. The detonating zako may be hit
     within 3, 6 or 10 frames of the window; every distinct shot sequence found this way is tried
   - `quick` is `lib` and `human` only (fast)
3. Check the candidates the same way the agent runs them (`demo=False`, with the shot target check; the targets are recomputed
   from the character's start state), and take the earliest-ending one that meets all of the following.
   - It decides the perfect at least `--min-gain` (default 6) frames earlier than the current plan
   - Its successes out of 3 starts shifted sideways (same as `chars` in the library; for character 3, `base_state.tssrec`, and for
     formations whose first script wait is 0 also a start one frame late) are at least 2 and at least the current plan's
   - Its successes out of 6 shifted starts are at least the current plan's
   - In orb formations (when there is no orb plan), it succeeds whenever the current plan does
     (with `--orb-keep` on merge, a plan that falls short only here is also taken, and for each K it fails the current plan is
     kept as that character's orb plan (`orb_plans`). The agent looks there first in orb formations, so it normally uses the
     new plan and the previous plan only with an orb at that K. Since 2026-12-12)
   - It is not hit when the detonating shot misses and the player stays at the detonation position (if the current plan is not)
   - Its successes when started with the player right after contact at the plan's waiting position (6 starts) are not more
     than `--dmg-tol` (default 2) below the current plan's (since 2026-12-11; in real matches a formation often comes right
     after the player is hit by a 1P attack). **Right after contact** means after touching a formation zako and getting
     control back from the knock-back and the stun, while movement and shots are slow (player `+$78` = 1; it ends when
     timer `+$76` = 299 frames reaches 0; "Movement" in `../docs/controls.md`). The player starts with 299 left on the
     timer (the moment control comes back), from 6 starts shifted by 8 dots sideways and vertically, the waiting
     position included (since 2026-12-15; before that, the player during the knock-back and the stun was
     used, from MAME records in `perfect/hit_states.json`)
   `sim` candidates that end early but only lack successes from shifted starts (3 or 6) are also retried, up to `--refine`
   (default 4) per formation, with one firing action at a time shifted by +-2 or +-4 frames or by +-$180 sideways (up to 24 plans
   per candidate).
   In formation 16, a shifted start (3 or 6 starts, right after contact too) that crosses the center line to the side the
   formation comes from starts 1 dot inside the opposite side instead (since 2026-12-16; `tss_perfect.start_x`; the checks in
   `tss_char_check.py`, `tss_human_ref.py` and `tss_near_speed.py` do the same). The first group of zako (4 zako) in formation 16
   chooses its direction by which side of the center line the player's X is on in the frame they appear, and moves 47-50 dots
   away on the side the formation comes from (on the opposite side the movement is the same for any X). Plans waiting near the
   center line were tried against that other formation before (e.g. 2 of the 6 starts right after contact). The counts by side
   (`sides`) put the player on that side on purpose, so they are not moved.
   The results for formations with even health (`chars_even`) and during fever (`chars_fever`) are also measured and stored in
   the plan. If the new plan fails there, the agent uses the previous plan only in that case.

Speed guide (Linux, 1 core): about 20 s for formations found by `lib` alone, about 3 minutes when `sim` is searched (up to about 10 minutes; about twice that with `--wide`).
Since more candidates are searched (2026-12-11), `sim` takes about 8-9 times longer than before. Add `--windows 6 --refine 0` to get close to the old speed.

### What merge does

- Checks the plans in the result file again on the spot. They are compared again with the plan the agent uses with the current
  library, and only those meeting the same conditions as search are merged (fine even if the library changed since the search).
  It stops if the ROM (`224-p1.p1`) differs from the one used for the search.
- A new plan is put at the head of the formation's plans so that only that character uses it (`for_chars`). Other characters'
  plans do not change. The plan's `faster` keeps the perfect frames of the previous and new plans.
- Updates the list of characters whose normal plan fails in orb formations (`orb_fail`) to the new plan's results.
- Rebuilds the player paths (`tss_plan_paths.json`) and builds the tables of times when dodging during a plan is allowed
  (`tss_dodge_profiles.json`) for the new plans only (the table name is "key|first 60 characters of the plan's note";
  `tss_dodge.alt_key`).
- Keeps the library before merging and a table of results (`faster_merge_<date>.md`) in `perfect\backup`.

### Plans that fail from the unshifted start (nominal)

The library's `chars` is the number of successes out of 3 starts shifted sideways (unshifted, +-8 dots), and the agent uses plans
with 2 or more. So a plan that fails from the unshifted start but succeeds from the 2 shifted starts could be used. The agent moves
exactly to the plan's waiting position before starting, so such plans often fail (found on 2026-12-11, e.g. formation 4 with
characters 2 and 5). `nominal` checks the plans the agent picks (normal, even health, fever) with the unshifted start; if one
fails, its result is set to 0 and the plan picked next is checked. The library before the change is kept in `perfect\backup`.

### Cautions

- Plans are checked only in the simulator. They are not checked in the MAME demo (the `mame` result) or in real matches. Test-play
  after merging.
- The library used when searching is the one in your local agent package. It does not matter if it differs from the library of
  the agent under development, since merge compares again.
