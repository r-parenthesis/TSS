# Running on FBNeo (tss_p2_agent_fbneo.lua)

How to run the agent on FBNeo (Windows) instead of MAME. The Python side (`tss_p2_agent.py`) is the same as for MAME;
start it with `--pipe`.

## Usage

1. Start Python first (other options are the same as with MAME):

   ```
   python tss_p2_agent.py --pipe --rom twinspri.zip
   ```

   `[agent] waiting on named pipes \\.\pipe\tss_agent_up / \\.\pipe\tss_agent_down (FBNeo)` means it is waiting.
2. Start twinspri in FBNeo, open `tss_p2_agent_fbneo.lua` from Game > Lua Scripting > New Lua Script Window and press Run.
   `[agent] connected to Python (named pipes)` means it is connected.
3. Play 1P against the CPU; the AI drives 2P.

Stop the script and Run it again to reconnect while Python keeps running.
When Python is not reachable, the simple logic in Lua (`local_decide`) plays, and it reconnects every `py_retry` frames.

## First: turn off FBNeo's SOCD (required)

FBNeo has an "SOCD" feature for opposite directions held together, on by default (Last Input Priority 8 Way).
With it on, when the input reverses direction at once (e.g. right to left), that direction is dropped for one frame
(`interp` in `src/burn/devices/joyprocess.h`). The agent often reverses direction at once, so it cannot follow its plans
(in the test record `20261205_151618.tssrec`, the input was changed on 207 of the 6674 frames where the AI drove 2P).

Choose **"P2 Disable SOCD"** in the menu **Input > SOCD Settings** (FBNeo saves the setting).
Also choose "P1 Disable SOCD" when the 1P side is driven by an AI or a script.
If it runs with SOCD on, the Lua console shows "the input given to 2P differed from the input the game received ... times".

## Settings (CONFIG in Lua)

The same items as the MAME version (`tss_p2_agent.lua`): `mode`, `versus`, `p1_cpu`, `randomize`, `autostart`, `log_file`,
`send_ram`, `send_always`, `perfect_demo`. Items only in the FBNeo version:

| Item | Default | Meaning |
|---|---|---|
| `pipe_name` | `"tss_agent"` | Named pipe name. Match Python's `--pipe NAME` (change it to run two at once) |
| `btn_up` .. `btn_bomb` | `"P2 Up"` .. `"P2 Button B"` | 2P input names (FBNeo names) |
| `btn_coin` / `btn_start` / `btn_p1a` | `"P1 Coin"` / `"P1 Start"` / `"P1 Button A"` | Inputs pressed by `autostart` |

There is no `py_host`, `py_port` or `py_timeout`.

## Differences from the MAME version

- **Transport**: FBNeo's Lua has no sockets, so Lua opens, with `io.open`, the named pipes Python creates: `\\.\pipe\tss_agent_up`
  (Lua -> Python) and `\\.\pipe\tss_agent_down` (Python -> Lua). The lines (`S`/`O`/`K`/`R`/`C`/`E`, replies `W`/`A`) are the same as the MAME version.
  With `--pipe`, Python also answers record-only states (`X`) with an `A` line.
- **Waiting for the reply**: a pipe cannot be read without waiting, so Lua waits every frame until Python replies (no `py_timeout`).
  On frames where Python's look-ahead takes longer than a frame (about 16.7 ms), the game slows down by that much. Input is never late.
  (The MAME version keeps the previous input when the reply is late.)
- **While the AI is not driving 2P**, the 2P input is left alone (a person can play with the 2P pad).
- **Frame numbers** are counted by Lua (frames since Run), so record (`--record`) frame numbers differ from MAME's.
- **Registers** are read with `memory.getregister("m68000.d0")` etc. Checked on 64-bit FBNeo
  (the probe script in `fbneo_probe/`). On 32-bit builds running the 68000 on A68K the values may be wrong.

## What has and has not been checked

- RAM, registers, named pipes and input in FBNeo's Lua were checked with `fbneo_probe/tss_fbneo_probe.lua`.
- The agent itself (`tss_p2_agent_fbneo.lua` and `--pipe`) worked in a test play (`rec/20261205_151618.tssrec`, 2P Yan Yanyan):
  19 of the 28 2P formations were perfect. SOCD was on at the time and changed some inputs.
- From that record's states, running the simulator 1 to 10 game-logic passes ahead with the recorded input and comparing with the
  record: where SOCD did not change the input, 398 of 403 matched. The 5 that did not are cases such as a formation starting during
  slowdown, which also happen on MAME. The look-ahead works on FBNeo as it does on MAME.

- In-game time (the game logic run count at the end of the S line; see "Counting in-game time beyond 999.98 s" in README_replay.md):
  up to 999.98 s it is counted from the difference of `$10BB0A`. After that, if FBNeo's Lua can watch writes
  (`memory.registerwrite`), it is counted from the number of writes; otherwise frames are counted (slowdown frames included, so
  approximate; a `[time]` line says so at the start). Not yet checked on FBNeo.
