# Fast lookahead (tss_fastsim)

A C extension module version of the agent's lookahead (`tss_sim.py`, which runs the 68000 with unicorn).
68000 execution uses Musashi (MIT license; `fastsim_src/MUSASHI_README.txt`).
Usage and results are the same as `tss_sim.GameSim`, and one lookahead (24 frames) is about 4-5 times faster
(since 2026-12-26 about 3 times faster still, because the instructions are decoded beforehand; see "Decoding the instructions beforehand" below).

The ROMs are not included. Use your own `twinspri.zip` (and `neogeo.zip`).

## Using it on Windows (64-bit)

`tss_agent_perfect.zip` (the full agent set) already contains the fast version. In the extracted folder, do steps 2 and 3 below.
`tss_fastsim_win64.zip` (the fast version only) is meant to be extracted **over** an existing agent folder. Extracting it alone into another folder
does not give a working agent (`tss_speeds.py` and others are missing).


1. Put the `.pyd` matching your Python version in the same folder as `tss_p2_agent.py`.

   | Python | File |
   |---|---|
   | 3.10 | `_tss_fastsim.cp310-win_amd64.pyd` |
   | 3.11 | `_tss_fastsim.cp311-win_amd64.pyd` |
   | 3.12 | `_tss_fastsim.cp312-win_amd64.pyd` |
   | 3.13 | `_tss_fastsim.cp313-win_amd64.pyd` |
   | 3.14 | `_tss_fastsim.cp314-win_amd64.pyd` |
   | 3.15 | `_tss_fastsim.cp315-win_amd64.pyd` |

   These are for the 64-bit Python from python.org (they cannot be used with free-threaded Python).
   `python --version` shows your version. You can put all of them there; only the matching one is loaded.

2. Check that it works.

   ```
   python check_fastsim.py --rom twinspri.zip --bios neogeo.zip
   ```

   If `reference: 96/96 match` and `OK` are shown, it works correctly (same results as computed with the Linux version).
   It also checks that the version that skips the display routines (`skip display`), the way the agent passes inputs
   (`fast inputs`), the lookahead that stops at a hit (`stop on hit`), evaluating candidates together (`score`, also with
   `share` and `share = -1`), the avoiding direction of plan controllers (`avoid`; C against Python), the fast-forward of
   small loops (`loop fast-forward`), the table of pre-decoded instructions (`pre-decoded table`) and the reaper prediction
   (`reaper prediction`), a lookahead continued from the state one frame ahead (`next state`) and the shared evaluation of the
   candidates (`shared evaluation`) each give the same results. When a result differs
   from the reference, the differing parts are shown (`objects` (object lists), `path` (player positions), `boxes` (the
   record of hitboxes etc.), `ram`, `regs`). After changing the recorded values, rebuild the reference file with
   `--make-reference` (it was rebuilt on 2026-12-08 to include the player state `pstate` added to the record).
   If unicorn is also installed, `--unicorn` also compares with the unicorn version.

3. When the agent starts, it uses the fast version automatically (`[agent] lookahead: tss_fastsim.FastSim` is shown at startup).
   If `(skip display: on, pre-decoded: on)` follows, it also uses the table of pre-decoded instructions. With `pre-decoded: off`,
   the `.pyd` is old or is a build that cannot use the table (the results are the same, but the lookahead is about 3 times slower).

   ```
   python tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --workers 3
   ```

   `--workers 3` shares the evaluation of the candidate moves among 3 processes, the agent itself included (see "Sharing the evaluation of
   the candidates among several CPU cores" below). `[agent] predictor ready (evaluation shared by 3 processes)` shows that it is shared.
   MAME needs CPU time too, so use at most the number of CPU cores - 1. The agent also runs without it, and the chosen moves are the same.
   `[agent] think ahead: on` means that the agent thinks about the next state in the idle time after sending a reply (turned off by
   `--no-ahead`).

   `--sim unicorn` uses the previous version, `--sim fast` uses only the fast version (error if missing).
   If you use only the fast version, unicorn does not need to be installed.

## Using it on Linux

The fast version in the agent package (zip) is only the Windows `.pyd`. On Linux, build it once from the included source
(`fastsim_src`). The agent also starts without the fast version, but then the lookahead uses the unicorn version
(`pip install unicorn` is needed), which is 4-5 times slower.

1. Install what the build needs (gcc and the Python development headers). For example, on Debian or Ubuntu:
   `sudo apt install build-essential python3-dev`.

2. Build it in the same folder as `tss_p2_agent.py`.

   ```
   python3 setup_fastsim.py build_ext --inplace
   ```

   This makes a file such as `_tss_fastsim.cpython-313-x86_64-linux-gnu.so` (the name depends on the Python version).
   Rebuild it when you change the Python version.

3. Check that it works.

   ```
   python3 check_fastsim.py --rom twinspri.zip --bios neogeo.zip
   ```

   If `OK` is shown at the end, it works correctly (it checks the same things as step 2 for Windows).

4. Start the agent. If `[agent] lookahead: tss_fastsim.FastSim` is shown at startup, the fast version is in use.

   ```
   python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip --workers 3
   ```

   The `.bat` files (`plan_tool.bat`, `search_failures.bat`, `search_faster.bat`) are for Windows. On Linux, run the
   `python` commands written in them directly (for example `python3 tss_plan_faster.py ...`).

Checked (2026-12-11, folder unpacked from the 1.3.1 zip, Linux, Python 3.13): the build works and `check_fastsim.py` shows `OK`
(0.65 ms per lookahead). Connected to MAME for 150 seconds (character 4, demo of 8/0@19 and 8/1@19), it ran with the fast
version: 16/16 perfects, no errors.

## Building it yourself

- Linux / macOS: `python3 setup_fastsim.py build_ext --inplace`
- Windows (with the Visual Studio C++ build tools): `python setup_fastsim.py build_ext --inplace`
  (building with MSVC has not been tried; MSVC builds cannot use the table of pre-decoded instructions, so they are slower
  than the bundled `.pyd` files)
- Building for Windows from Linux (MinGW-w64): `sh build_fastsim_win.sh <extracted Windows Python> <e.g. 313> <output dir>`.
  The Windows Python headers and DLL are in the NuGet `python` package (inside `tools/`).
  The bundled `.pyd` files were made this way.
- Profile-guided build (PGO; about 1% faster with gcc on Linux; about 5-8% before the instructions were decoded beforehand):
  1. `FS_PGO=gen FS_PGO_DIR=$PWD/fastsim_pgo python3 setup_fastsim.py build_ext --inplace --force` builds the recording version
  2. Run the agent or `check_fastsim.py` with that version (the execution profile is recorded in `fastsim_pgo/`)
  3. Rebuild with `FS_PGO=use FS_PGO_DIR=$PWD/fastsim_pgo python3 setup_fastsim.py build_ext --inplace --force`

  The bundled Windows `.pyd` files are built without PGO (the profile recorded on Linux could not be used by MinGW gcc
  for `m68k_execute`, where most of the time was spent). The recording version (`FS_PGO=gen`) does not use the table of
  pre-decoded instructions.
- Measuring build: `FS_PROFILE=1 python3 setup_fastsim.py build_ext --inplace --force`. After `_tss_fastsim.prof_enable()`,
  `prof_hist()` (instructions per address during lookahead; 4 bytes x 8M, indexed by address / 2) and `prof_stats()` (time spent in C) are available.
  It counts every instruction, so it is slow (it does not use the table of pre-decoded instructions either).
- After changing the instruction handlers in `fastsim_src/m68kops.c`, rewrite `fs_dec_list.h` with
  `python3 fastsim_src/gen_dec_list.py` before building.

## How it works, and notes

- Memory mapping, frame boundaries (`$00492A`, where the main flow waits for the next frame), how inputs are given,
  and the recorded values (objects, player position, hitboxes, coin, bomb count, life) are the same as `tss_sim.py`.
- The only difference from the unicorn version is the V flag of SR (a unicorn bug; the next instruction overwrites it, so behaviour is unaffected).
  The workaround for unicorn's instruction bugs (`_MEMSHIFT_SITES` in `tss_sim.py`) is not needed.
- At the frame boundary (`$00492A`), the "wait for the next frame" routine (`$0048EA`) and the call return address (`$F00000`),
  an ILLEGAL instruction (`$4AFC`) is placed, only in the lookahead CPU's memory, and execution stops there (since 2026-12-04; previously the address
  was checked after every instruction). What the original instructions did (leaving the `cmp.w`/`beq` wait loop, `moveq #0,d0`) is done
  by the stop handler instead. Results are the same as before (checked with the 96 cases of `check_fastsim.py` and 1080 agent evaluations).
  The instruction limit (`max_insn_per_frame`) is counted in clock cycles (assuming 12 cycles per instruction).
- The inputs of `predict_run` (`p2_input` / `p1_input`) accept, besides functions, integer sequences (in order t = 1..) and integers (the same value throughout).
  With sequences or integers, Python is not called during the lookahead.
- `predict_run(..., stop_on_hit=True)` stops the lookahead at the frame where 2P's life (`$10D014`) drops.
- **Skipping display processing** (`FastSim(..., skip_display=True)`; the default. Disable in the agent with `--no-skip-display`):
  only in the lookahead CPU's memory, an RTS is placed at the entry of routines that exist only for the screen display (`tss_fastsim.SKIP_DISPLAY`).

  | Address | Routine | Share of lookahead instructions |
  |---|---|---|
  | `$0021B0` | sorts objects into display order (the list at `$108500`) | about 12% |
  | `$00307A` | sprite display (writes to the video hardware `$3C0000`) | about 40% (including callees) |
  | `$002FE8` | transfer to the text layer (FIX) | about 5% |
  | `$004744` | color calculation (color tables from `$109000`) | about 7% |

  One lookahead becomes about 2 times faster (2.29 -> 1.16 ms for `check_fastsim.py`).
  What was checked:
  - On 814 states from 4 records of test plays and MAME tests, the lookahead results of 9 directions x 24 frames and 400 frames of random input
    (object list, player position, hitboxes, coin, bomb count, life) were all identical to those without skipping.
  - The only RAM differences were the display fields of objects (`+$14` to `+$35` of each object), the display order lists (`$108500`-, `$1082E8`),
    the sprite display work area (`$108290`-`$10829D`), the text layer and color tables (`$10A000`-, `$109000`-), and the stack.
    In the ROM, `$108290`-`$10829D` is read only by the display routines and debug display.
  - `check_fastsim.py` compares the version without skipping against the reference file (which includes the whole RAM), and checks that the skipping version
    gives the same lookahead results as the non-skipping one (`skip display: 96/96 same results`).

  On 2026-12-09 the following routines were added (one lookahead frame goes from about 7,700 to about 5,600 instructions; one lookahead of
  9 directions x 24 frames from the agent's states goes from about 1.5 to about 1.1 ms). The shares are of the lookahead instructions before the addition.

  | Address | Routine | Share of lookahead instructions |
  |---|---|---|
  | `$01AB5C` | each player's status display (display fields `$10C015`, `$10C060`- / `$10D015`, `$10D060`-, `$10BB70`-, text layer) | about 19% |
  | `$0051B6` | writes the background layers' scroll values to the video hardware (shared part of `$0051A8`, `$0051AE`, `$0051B4`) | about 4% |
  | `$00CDDC` | writes a string to the text layer | about 3% |
  | `$01780A` | advances the background scroll and draws the newly visible part (`$108200`- display positions, `$004A3C`, `$004A30`) | about 2% |
  | `$00C358`, `$00C48E` | credit display (called from the "wait for the next frame" routine `$0048EA`) | about 1% |

  What was checked:
  - With the profiling build, the RAM written by these routines (including callees) was collected, and reads of it by other code were counted
    per reading instruction address. The only readers were display routines (the text layer transfer queue `$10A000`-, color tables `$109000`-),
    sending sound commands (`$108084`), the text work area (`$10B900`-; the reader writes it first), and these routines themselves
    (`$0051B6` reads `$108222` and others). Bytes such as `$10D015`, which looks like the displayed life, are read only inside `$01AB5C`.
  - On 1,475 states taken from 60 records of test plays and MAME tests, the lookahead results of 7 inputs x 24 frames and of 600 frames
    (every 3rd state) and 1,200 frames (every 4th state) of random input (object list, player position, hitboxes, coin, bomb count, life,
    fault count) were all identical to those before the addition (10,817 and 10,694 runs). The only RAM differences were in the bytes written above.
  - `check_fastsim.py` passes everything (`skip display: 96/96 same results` and the rest).
  - When the states of 2 records are given to the agent in order, the mean time of one decision went from 2.24 to 1.92 ms and from 1.54 to
    1.21 ms, and the number of decisions over 16.7 ms from 99 to 82 and from 28 to 10 (perfect/README_perfect.md, "Making the reply in time for the frame").
- **Evaluating candidates together** (`score_plans`; 2026-12-08): the same calculation as the agent's candidate evaluation
  (`tss_p2_agent.score_candidate`) is done inside C on each lookahead frame, and only the results are returned (the record is not
  turned into Python values). Candidates with the same inputs for the first frames can run that part once and continue (`share`),
  and a time limit (`budget`) can be given. The `score` line of `check_fastsim.py` checks that the results are the same
  (perfect/README_perfect.md, "Evaluating candidates in C, with a time limit").
  With `share = -1` (2026-12-09), the candidates are sorted by their inputs, and for each length that neighbours share, the
  state reached there is kept and the later candidates continue from it (shared starts found automatically; the first
  candidate is evaluated first). The instruction cap is counted per candidate from the start of its lookahead (the cap is
  reached at the same point as when looking ahead one by one).
- **Avoiding direction of plan controllers** (`Core.avoid_pick`; 2026-12-09): the avoid part of
  `tss_perfect.PlanController._move_bits` and the calculation of `tss_perfect_play.EvadeController` are done in C
  (`tss_perfect.AVOID_C`). The results are the same as the Python code; the `avoid` line of `check_fastsim.py` checks this.
- **States that advance no frame** (2026-12-09): when a lookahead spun up to its instruction cap without reaching the first
  frame boundary, a later lookahead from the same state (the same ram and regs) with the same or a smaller cap returns the
  same result (no frame advanced) at once (`predict_run`, `score_plans`; counted in `FastSim.stuck_skips`). The lookahead
  inputs are applied at frame boundaries, so up to the first boundary the run is the same whatever the inputs
  (perfect/README_perfect.md, "Making the reply in time for the frame").
- **Inlined memory access** (2026-12-08): memory reads and writes inside the CPU code use `fastsim_src/fs_mem.h`
  (the mapping table is a fixed array, 2 / 4 bytes are read and written at once, and the address mask is a constant).
  Host instructions dropped by about 11% and one lookahead got about 7% faster (Linux gcc; median of 30 alternating runs each,
  because timings vary a lot). The results are unchanged (969 checks: 9 directions x 24 frames from 67 states, 400 frames of
  random input, the per-frame call mode and lookahead from a broken state, including the whole RAM, registers and fault counts).
- **Fast-forwarding small loops** (`fastsim_src/fs_hle.c`, `FastSim(..., hle=True)`; default; disable in the agent with `--no-hle`; 2026-12-23):
  in 8 small loops (`$002244`, `$007EFE`, `$007FEC`, `$00741C`, `$007A16`, `$02A5EC`, `$00D9A6`, `$0297A6`) that call the objects in
  order, check hits, copy a list, or search the direction table, the uneventful iterations (empty slots, opponents that do not hit, etc.)
  are advanced together in C. Iterations where something happens still run in the 68000 code. If that part of the P ROM differs from the
  original, the loop is left alone. Registers, RAM and clock counts are also the same as without it; the `loop fast-forward` line of
  `check_fastsim.py` checks this.
- **Shortcut for work RAM and P ROM accesses** (`fs_mem.h`; 2026-12-23): only the address range is checked (no mapping-table lookup).
  Together with the fast-forward, a 24-frame lookahead from agent states went from about 1.35 to about 1.04 ms (gcc on Linux).
  Compared with the build before the change in 4,560 cases (about 300,000 frames, including broken states), the results, RAM, registers,
  faults and clock counts were all the same.
- **Reaper movement prediction** (`_tss_fastsim.death_arrival`, `death_escape`, `fs_death.h`; 2026-12-23; disable with `--no-death-c`):
  the same computation as `death_arrival` and `Agent.death_escape_cont` in `tss_p2_agent.py`, done in C (about 30 times faster). The results
  are the same; the `reaper prediction` line of `check_fastsim.py` checks this. Values C does not handle (non-integer positions etc.) are computed in Python.
- **Decoding the instructions beforehand** (`fastsim_src/fs_dec.c`, `FastSim(..., dec=True)`; default; disable in the agent with `--no-dec`; 2026-12-26):
  for every instruction, Musashi's `m68k_execute` reads the opcode, looks up its handler, calls it and returns, and the handler
  extracts the register numbers and extension words every time. Now a table holds the handler to use for every address of the fixed
  P ROM area (`$000000`-`$0FFFFF`), and each handler ends by going directly to the handler of the next instruction.
  - The handlers are made by compiling `m68kops.c` a second time. Besides one handler per instruction type (333), the 400 opcodes and
    the 500 pairs of consecutive instructions that run most often in lookaheads have handlers of their own with the register numbers
    etc. fixed (`fs_dec_list.h`, written by `gen_dec_list.py`). Flags (N Z V C) that later instructions always overwrite are not computed.
  - Instructions that access anything outside the work RAM and the fixed P ROM area, instructions located elsewhere (BIOS calls etc.),
    and the part close to the clock cycle limit are run one instruction at a time with the previous code. The place where a lookahead
    stops and the clock counts do not change either.
  - Lookaheads from agent states became about 3.3 times faster with `predict_run` and about 3.9 times faster with `score_plans`
    (gcc on Linux; 0.30 -> 0.11 ms per lookahead for `check_fastsim.py`). The speed on Windows has not been measured, but a test play
    there showed `pre-decoded: on`, so the table works on Windows (2026-12-26).
  - The table takes about 8 MB more memory per agent process.
  - It works only with compilers that can turn the call at the end of a handler into a jump (gcc / clang with optimization). Whether
    they really became jumps is checked at startup, and the table is not used if they did not. Builds that cannot use it (MSVC,
    `FS_PGO=gen`, `FS_PROFILE`) automatically run the previous code.
  - What was checked: compared with the original handlers from random states (every instruction, every pair of instructions, and random
    instruction sequences; about 10 million runs in total) and in about 4,500 lookaheads from agent states and broken states, the
    results, RAM, registers, flags, clock counts and fault counts were all the same. The `pre-decoded table` line of
    `check_fastsim.py` also checks this.
- The agent also works with an old `.pyd` that lacks these four (the fast-forward, the shortcut for memory accesses, the reaper prediction, the pre-decoded table); it is just not faster.
- **Sharing the evaluation of the candidates among several CPU cores** (`tss_score_pool.py`, `FastSim.pool`; `--workers N` of the agent; 2026-12-26):
  the candidates given to `score_plans` are shared among N processes, the agent itself included. It works with the existing `.pyd` files.
  - Inside one process, the extension module can run only one lookahead at a time (it holds a single 68000 state). That is why the work is
    shared among processes, not threads. The RAM (64 KB) is written once into shared memory; the inputs of the candidates and the results
    go through pipes (about 0.05 ms for a round trip).
  - The agent itself also evaluates, starting from the most important candidates. When a helper process is late (for example because other
    programs are using the CPU), the agent waits a little and then evaluates that part itself. A late helper is not used for a while, and a
    process that has ended is removed and the rest go on.
  - In 1,713 evaluations from real match records, all results were the same as with one process. One evaluation took 1.67 ms on average with
    1 process, 1.02 ms with 2, 0.78 ms with 3 and 0.70 ms with 4 (Linux, 4 CPU cores; not measured on Windows).
  - Each helper process takes about 30 MB of memory.
  - Only the evaluation of the usual candidate moves is shared. Lookaheads in which Python inspects the states on the way (the one-shot,
    luring boss attacks, the rescue, etc.) are not.
  - From 2026-12-08 until partway through 2026-12-26, giving `--workers` 2 or more switched the evaluation in C off and went back to the
    older, slower way (Python evaluates each candidate). That way is now used only with the learned value (`--value`), unicorn or
    `--no-c-score`.
- **Building the state one frame ahead** (thinking ahead in the agent, `tss_p2_agent.Ahead`; turned off by `--no-ahead`; 2026-12-26): the RAM
  (`sim.u.mem_read`) and registers (`sim.core.get_regs()`) after running `predict_run` for just one frame are the same as in the next state
  that arrives, except for fields used only for drawing and places that change with the buttons 1P presses. In the idle time after sending a
  reply, the agent already makes the decision for this state (`perfect/README_perfect.md`, "Thinking about the next state in the idle time").
- Musashi has one CPU per process. Several `FastSim` objects can be created in one process, but they do not run in parallel
  (to run in parallel, use separate processes, as `tss_score_pool.py` above does).
