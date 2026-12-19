# Record for finding where MAME stopped (tss_p2_agent.lua)

When the MAME screen freezes, this record shows where in a frame's processing it stopped (2026-12-13).
`tss_p2_agent.lua` writes it to a file, one line per frame.

## Settings

In `CONFIG` of `tss_p2_agent.lua`.

| Item | Default | Meaning |
|---|---|---|
| `trace_file` | `"tss_trace.txt"` | File to write. `nil`: not written |
| `trace_rotate` | `18000` | Every this many frames (about 5 minutes), what was written so far is moved to `tss_trace.txt.old` and the file starts over |

- The file is made in the folder MAME was started from (such as the folder with `mame.exe`).
  At start, MAME's console shows `[agent] trace: writing to tss_trace.txt`.
- The two files together are about 1-2 MB at most.
- It is written without a buffer, so what was written remains even if MAME is closed by force.

## Reading a line

A line starts with `<frame> +<ms since the previous frame>`. Every 600 frames `@<time>` is added.
Then a mark follows for each stage, in order.

| Mark | Meaning |
|---|---|
| `c` / `c+` / `c-` | Going to connect to Python / connected / could not connect |
| `s` | Finished reading the state and putting it in the form to send |
| `w` | Starting to send |
| `W<ms>` / `Wx` | Finished sending (ms taken) / could not send |
| `r<ms>` | The reply came (ms waited) |
| `t<ms>` | The reply did not come within `py_timeout` (0.05 s) |
| `th` | Then the "input for the next frame" attached to the previous reply was used |
| `x` | Record only (does not wait for a reply) |
| `a` | Finished outputting the input |
| `e<ms>` | This frame's Lua work finished (ms taken) |

With `side = "both"`, each side's marks are preceded by `1P` / `2P`.

A normal line:

```
6001 +3 s w W0 r0 a e1
```

## When MAME froze

After closing MAME, look at the last line of `tss_trace.txt` (if it froze right after a 5-minute boundary,
also look at the end of `tss_trace.txt.old`).

| Last line | Where it stopped |
|---|---|
| Ends with `e` | The Lua work had finished. MAME stopped after that (in emulation or drawing) |
| Ends with `w` | The write to Python (socket) did not return |
| Ends after `W` | While waiting for the reply or outputting the input |
| Ends with `c` | While connecting to Python |
| Has no `s` | While reading the state |

- When MAME exits normally, a `# stop <date time>` line is added at the end. It is not added when MAME is closed by force.
- Also check whether `+<ms>` or `e<ms>` grew, or `t` repeated, before it stopped.

Send the last few dozen lines of the file together with the record files, and they will be examined.
