# Running on 1P and agent vs agent matches (MAME)

The agent is written with 2P's addresses and coordinates, but `CONFIG.side` in the MAME Lua (`tss_p2_agent.lua`) lets it
control 1P, or lets two separate agents control 1P and 2P.

| `CONFIG.side` | side controlled by the AI | Python to connect |
|---|---|---|
| `2` (default) | 2P (as before) | `py_port` (default 5555) |
| `1` | 1P (2P stays the game's CPU) | `py_port` (default 5555) |
| `"both"` | 1P and 2P (agent vs agent) | 1P: `py_port1` (default 5556), 2P: `py_port` (default 5555) |

## How it works

- The Lua sends 1P's state (S, O, K lines) converted to 2P's coordinates (X + $4800), and tells Python it is on 1P with the
  5th field of the first M line. Input goes to 1P's pad (`P1 Up` etc.; buttons `CONFIG.btn_fire1` / `btn_bomb1`).
- Python (`tss_p2_agent.py`) swaps 1P and 2P in the received RAM and registers only when told it is on 1P (`tss_side.py`).
  The agent keeps thinking it is 2P, and the simulator looks ahead on the swapped RAM.
  Python's arguments are the same as on 2P; nothing needs to be added.
- Records (`--record`) hold the swapped view (2P's form), with `"side": 1` in the header.

## Usage

AI on 1P, the game's CPU on 2P (`CONFIG.side = 1`):

```
python3 tss_p2_agent.py --rom twinspri.zip --bios neogeo.zip
mame twinspri -autoboot_script tss_p2_agent.lua
```

Agent vs agent (`CONFIG.side = "both"`). Start two Pythons (they may be in folders of different versions):

```
python3 tss_p2_agent.py --port 5555 --rom twinspri.zip --bios neogeo.zip      # 2P
python3 ../agent_old/tss_p2_agent.py --port 5556 --rom twinspri.zip --bios neogeo.zip   # 1P
mame twinspri -autoboot_script tss_p2_agent.lua
```

### Running an older version on 1P (`tss_side_proxy.py`)

Versions of `tss_p2_agent.py` older than this feature do not read the side in the M line, so connected directly to 1P they
would run without swapping 1P and 2P. In that case put the relay (`tss_side_proxy.py`) in between. The relay swaps the RAM and
registers and fixes the addresses of W lines. Connect the current version directly, without the relay (going through the relay
does not swap twice, though).

```
python3 ../agent_old/tss_p2_agent.py --port 5566 --rom twinspri.zip --bios neogeo.zip
python3 tss_side_proxy.py --listen 5556 --agent 5566
python3 tss_p2_agent.py --port 5555 --rom twinspri.zip --bios neogeo.zip
mame twinspri -autoboot_script tss_p2_agent.lua      # CONFIG.side = "both"
```

## Recording wins and losses

At the end of every round, MAME's console shows a line like

```
[agent] round over at frame 7353: 1P life 0, 2P life 40 -> 2P, NORMAL ATTACK K.O., in-game time 2639 frames = 43.98 s  (1P 0 / 2P 1 / draw 0)
```

The K.O. type comes from `$10BB04`, and the elapsed time is in-game time (the number of game logic runs; slowdown
frames are not counted; 60 frames = 1 second) from the start of the round until a life becomes 0. The game's clock (`$10BB0A`)
stops at 999.98 s, but the Lua counts the writes to `$10BB0A`, so time beyond that is counted too (the line then ends with
`[the game's clock stopped at 999.98 s]`; see "Counting in-game time beyond 999.98 s" in README_replay.md). With
`CONFIG.result_file = "results.txt"`, a line "frame 1P-life 2P-life winner K.O.-type (0 NORMAL / 1 REVERSE / 2 EXTRA / 3 BOSS /
4 DEATH / 6 DOUBLE) elapsed-frames" is appended to the file per round. To keep matches as replays, see README_replay.md.
When comparing versions, also play with the versions swapped between 1P and 2P to cancel out side differences (the game
is almost symmetric, but 1P and 2P differ e.g. in the order random numbers are drawn). For unattended runs,
`CONFIG.autostart = true` and `CONFIG.randomize = true` (changes the random numbers every round) are useful.

## What was checked, and notes

- In recorded matches, running the simulator 30 frames from the RAM as is and from the swapped RAM matched in life for 53 and
  in the player for 49 of 56 positions. Mismatches are mainly positions where 1P and 2P draw random numbers in a different order.
  Only extra attacks still flying in (kind 12) are mirrored between 1P and 2P, so they are shown mirrored about the target column.
- On MAME, the AI on 1P against the game's CPU (2P) won all 7 rounds (no hits taken), and used perfect plans just like on 2P
  (66 perfects out of 94).
- `--perfect-demo` / `--perfect-menu` / `--practice-1p` (writes that spawn formations on the practice ROM) work only on 2P.
- The FBNeo Lua (`tss_p2_agent_fbneo.lua`) is still 2P only.
