# Character 0: plans whose post-hit success rate dropped compared with 1.3.1

Checked on 2026-12-12. After 1.3.1 (commit 39bbe42, whose `tss_perfect_lib.json` sha1 starts with 28a0c3cb), faster plans were added for character 0 (handled as 10 in the library) in 41 formations: 25 merged on 2026-12-11 and 16 merged on 2026-12-12.

The plan the agent picks with each library was compared in the simulator (`tss_plan_faster.Checker.dmg6`). Six ship states, 0–48 frames after a hit, were built from MAME records of character 0 being hit. Each plan was started from those states and the perfects were counted.

- Of the 41 formations, 25 dropped, 15 stayed the same and 1 improved (29/1@11, 2/6 → 3/6).
- The 7 formations that dropped by 2/6 were reverted to the 1.3.1 plans by removing the added plan ("reverted" below). After that, 34 formations differ from 1.3.1. Of those, 18 dropped, each by only 1/6; the total went from 73 to 56.
- Time is the frame at which the formation ended from the unshifted start.

| Formation | Post-hit (1.3.1 → faster) | Change | Time (1.3.1 → faster) | Merged on | Now |
|---|---|---|---|---|---|
| 13/0 | 5/6 → 3/6 | -2 | 246 F → 240 F | 2026-12-11 | reverted |
| 13/1 | 5/6 → 3/6 | -2 | 246 F → 240 F | 2026-12-11 | reverted |
| 15/0@12 | 2/6 → 0/6 | -2 | 201 F → 195 F | 2026-12-11 | reverted |
| 22/0 | 5/6 → 3/6 | -2 | 255 F → 249 F | 2026-12-11 | reverted |
| 33/0@20 | 6/6 → 4/6 | -2 | 219 F → 201 F | 2026-12-11 | reverted |
| 33/1@20 | 6/6 → 4/6 | -2 | 219 F → 201 F | 2026-12-11 | reverted |
| 35/0 | 3/6 → 1/6 | -2 | 213 F → 204 F | 2026-12-11 | reverted |
| 0/0@8 | 2/6 → 1/6 | -1 | 183 F → 150 F | 2026-12-12 | faster plan |
| 0/1@8 | 2/6 → 1/6 | -1 | 183 F → 150 F | 2026-12-12 | faster plan |
| 11/1 | 2/6 → 1/6 | -1 | 243 F → 150 F | 2026-12-12 | faster plan |
| 16/0 | 1/6 → 0/6 | -1 | 180 F → 135 F | 2026-12-12 | faster plan |
| 16/0@8 | 1/6 → 0/6 | -1 | 210 F → 150 F | 2026-12-11 | faster plan |
| 16/1 | 1/6 → 0/6 | -1 | 180 F → 132 F | 2026-12-12 | faster plan |
| 18/1 | 5/6 → 4/6 | -1 | 231 F → 222 F | 2026-12-11 | faster plan |
| 30/0@11 | 1/6 → 0/6 | -1 | 201 F → 150 F | 2026-12-11 | faster plan |
| 30/0@8 | 1/6 → 0/6 | -1 | 243 F → 192 F | 2026-12-11 | faster plan |
| 32/0@10 | 2/6 → 1/6 | -1 | 237 F → 216 F | 2026-12-11 | faster plan |
| 32/1@10 | 2/6 → 1/6 | -1 | 237 F → 225 F | 2026-12-11 | faster plan |
| 33/0@18 | 6/6 → 5/6 | -1 | 225 F → 183 F | 2026-12-11 | faster plan |
| 33/0@19 | 6/6 → 5/6 | -1 | 222 F → 204 F | 2026-12-11 | faster plan |
| 4/0@18 | 2/6 → 1/6 | -1 | 201 F → 195 F | 2026-12-11 | faster plan |
| 4/1@17 | 6/6 → 5/6 | -1 | 219 F → 210 F | 2026-12-11 | faster plan |
| 5/0 | 5/6 → 4/6 | -1 | 261 F → 249 F | 2026-12-11 | faster plan |
| 9/0 | 1/6 → 0/6 | -1 | 189 F → 141 F | 2026-12-12 | faster plan |
| 9/0@10 | 1/6 → 0/6 | -1 | 171 F → 132 F | 2026-12-12 | faster plan |

## MAME check (2026-12-12)

Trainer ROM, NODEATH, character 0 on 2P. The 24 candidate formations from 2026-12-12 were split into 4 groups of 6, and each group ran for 10 minutes.

| Library | Clean starts | Starts right after a hit |
|---|---|---|
| Previous library (6fc7870) | 288/288 | 45/66 |
| All 24 candidates merged | 296/296 | 29/66 |
| 16 merged, 8 weak ones left out | 308/308 | 35/59 |

The 8 left out are 35/1@11, 35/0@11, 35/1@12, 35/0@12, 4/1@20, 14/0@17, 14/1@17 and 11/0; each dropped by 2/6 or more after a hit in the simulator. The 25 formations merged on 2026-12-11 were not run in MAME with the 1.3.1 plans, so there is no comparison for them.
