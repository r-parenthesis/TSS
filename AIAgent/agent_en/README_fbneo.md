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
- The agent itself (`tss_p2_agent_fbneo.lua` and `--pipe`) has not yet been run on FBNeo. On the Python side, only receiving
  states and replying was checked, with the pipe part replaced by a stand-in.
