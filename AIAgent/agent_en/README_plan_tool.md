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
  Takes about a minute per formation.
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
