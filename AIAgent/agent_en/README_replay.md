# Recording matches as replays and watching them later (MAME)

Agent matches (AI vs CPU, agent vs agent, etc.) and normal play without the agent can be saved with MAME's input recording
(`.inp`) and played back later to watch. Playback does not need Python (the agent).

## Recording (normal play)

When a person plays without the agent, MAME's `-record` alone is enough (no Lua needed).

```
mame twinspri -record play1.inp
```

MAME's inp folder gets `play1.inp`.

## Recording (agent matches)

Just add `-record <name>.inp` to the usual command (the settings of `tss_p2_agent.lua` stay as they are).

```
mame twinspri -record match1.inp -autoboot_script tss_p2_agent.lua
```

MAME's inp folder (`input_directory`; default `~/.mame/inp` on Linux, the `inp` folder in MAME's folder on Windows) gets these
two files. Keep and copy them together.

| file | contents |
|---|---|
| `match1.inp` | MAME's input recording (pad input, including the input given by `tss_p2_agent.lua`) |
| `match1.inp.ram` | values `tss_p2_agent.lua` wrote to RAM ("frame address value" lines) |

The `.inp` does not contain the values `tss_p2_agent.lua` writes to RAM (switching CPU to human, the random positions of
`randomize`, W lines of the perfect demo). Without them the playback goes out of sync, so only while recording with `-record`,
the Lua also writes them to `.inp.ram`.

## Playback

```
mame twinspri -playback match1.inp -autoboot_script tss_replay.lua
```

The same for recordings of normal play (`mame twinspri -playback play1.inp -autoboot_script tss_replay.lua`). Without an
`.inp.ram`, it is played back as a recording of normal play. Normal play can also be played back without `-autoboot_script`, but
with `tss_replay.lua` the K.O. type and elapsed time of each round are shown.

- Plays back at normal speed. Fast-forward with MAME's controls (e.g. F10 to remove the speed limit).
- `tss_replay.lua` reads `match1.inp.ram` and writes the same values on the same frames as when recording.
- At the end of every round, the K.O. type and in-game elapsed time are printed to MAME's console (same form as `tss_p2_agent.lua`).
- Add `-exit_after_playback` to close when playback ends, or `-aviwrite match1.avi` to save a movie.

## Notes

- Play back with the same MAME version and ROM as when recording.
- Do not change game settings (e.g. difficulty in service mode) between recording and playback. MAME saves the Neo Geo backup RAM
  (`nvram/twinspri/saveram`) on exit and loads it at the next start. In tests, when another MAME exited between recording and
  playback and changed it, round results, K.O. types and times were all the same, but RAM differed.
- Do not save or load states while recording.
- The FBNeo Lua (`tss_p2_agent_fbneo.lua`) does not support this yet.

## What was checked

- Normal play: 1P driven only by pad input (a test Lua presses the pad in place of a person; it writes nothing to RAM), 2P the
  game's CPU, recorded with just `-record` and played back. All 20 RAM checksums (every 600 frames) matched, and the results of
  3 rounds were shown.
- Recorded and played back 2P AI vs CPU (`randomize = true`, which rewrites random positions at round start):
  - 1st test: for all 3 rounds, the end frame, winner, K.O. type and in-game time matched the recording.
  - 2nd test: all 27 RAM checksums (every 600 frames) and the RAM (64KB) at frames 3000, 9000 and 15000 matched between recording and playback.
