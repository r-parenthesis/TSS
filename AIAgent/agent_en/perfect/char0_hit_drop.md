# Character 0: plans whose success rate right after formation-zako contact dropped compared with 1.3.1

Checked on 2026-12-12. After 1.3.1 (commit 39bbe42, whose `tss_perfect_lib.json` sha1 starts with 28a0c3cb), faster plans were added for character 0 (handled as 10 in the library) in 41 formations: 25 merged on 2026-12-11 and 16 merged on 2026-12-12.

The plan the agent picks with each library was compared in the simulator (`tss_plan_faster.Checker.dmg6`). Six ship states, 0–48 frames after contact with a formation zako, were built from MAME records of character 0 being hit. Each plan was started from those states and the perfects were counted.

- Of the 41 formations, 25 dropped, 15 stayed the same and 1 improved (29/1@11, 2/6 → 3/6).
- The 7 formations that dropped by 2/6 were reverted to the 1.3.1 plans by removing the added plan ("reverted" below). After that, 34 formations differ from 1.3.1. Of those, 18 dropped, each by only 1/6; the total went from 73 to 56.
- Time is the frame at which the formation ended from the unshifted start.

| Formation | Right after contact (1.3.1 → faster) | Change | Time (1.3.1 → faster) | Merged on | Now |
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

| Library | Clean starts | Starts right after contact |
|---|---|---|
| Previous library (6fc7870) | 288/288 | 45/66 |
| All 24 candidates merged | 296/296 | 29/66 |
| 16 merged, 8 weak ones left out | 308/308 | 35/59 |

The 8 left out are 35/1@11, 35/0@11, 35/1@12, 35/0@12, 4/1@20, 14/0@17, 14/1@17 and 11/0; each dropped by 2/6 or more right after contact in the simulator. The 25 formations merged on 2026-12-11 were not run in MAME with the 1.3.1 plans, so there is no comparison for them.

## Plans made from human play (2026-12-12)

For the formations in the table above, plans that trace the perfect runs in records of a human playing 1P (BLOK mode, character 0) were made (`tss_human_ref.py replay`). They were chosen as follows.

- Not more than 3 F slower than the current plan, and with success right after contact no lower than both the current plan and the 1.3.1 plan. Among those, the one with the most successes right after contact.
- Runs that took the ☆ coin are not used. But formations 32-35 are special formations whose coin appears with the formation, so taking the coin is the standard way. The frame the coin is taken (`star_by`) is measured in the simulator and stored (`Checker.star_by` in `tss_plan_faster.py`).
- They were re-verified with `tss_plan_faster.py merge` before being added (plans that fail in a formation with an orb were not added).

| Formation | Current plan → plan from human play | Right after contact |
|---|---|---|
| 13/0 | 246 F → 237 F | 5/6 → 5/6 |
| 13/1 | 246 F → 240 F | 5/6 → 5/6 |
| 15/0@12 | 201 F → 192 F | 2/6 → 5/6 |
| 22/0 | 255 F → 252 F | 5/6 → 5/6 |
| 16/0 | 135 F → 120 F | 0/6 → 2/6 |
| 16/1 | 132 F → 114 F | 0/6 → 2/6 |
| 16/0@8 | 150 F → 126 F | 0/6 → 2/6 |
| 9/0 | 141 F → 144 F | 0/6 → 6/6 |
| 9/0@10 | 132 F → 123 F | 0/6 → 4/6 |
| 30/0@8 | 192 F → 189 F | 0/6 → 1/6 |
| 30/0@11 | 150 F → 147 F | 0/6 → 1/6 |
| 32/1@10 | 225 F → 225 F | 1/6 → 6/6 |
| 33/1@20 | 219 F → 204 F | 6/6 → 6/6 |
| 35/0 | 213 F → 207 F | 3/6 → 5/6 |
| 4/0@18 | 195 F → 192 F | 1/6 → 6/6 |
| 4/1@17 | 210 F → 204 F | 5/6 → 6/6 |
| 5/0 | 249 F → 252 F | 4/6 → 6/6 |

Formations not changed:
- 0/0@8, 0/1@8, 11/1: every plan from human play failed in the formation with an orb (the current plan succeeds).
- 18/1: on re-verification, the success right after contact was the same as the current plan.
- 32/0@10, 33/0@18, 33/0@19, 33/0@20: no plan met the rule (the fast ones are weak right after contact, and the strong ones are more than 3 F slower).

MAME (training ROM, NODEATH, 2P is character 0, four instances at once for 10 minutes each):

| Formations | Library | Clean starts | Starts right after contact |
|---|---|---|---|
| 13/0, 13/1, 15/0@12, 22/0 | Plans from human play | 244/246 | 70/70 |
| Same | Previous plans | 288/288 | 28/28 |
| 16/0, 16/1, 9/0, 16/0@8, 30/0@8, 30/0@11, 32/1@10, 4/0@18, 4/1@17, 5/0 | Plans from human play | 260/260 | 101/110 |
| Same | Previous plans | 286/286 | 38/56 |
| 35/0, 33/1@20, 9/0@10 | Plans from human play | 316/316 | 60/60 |

The 2 failures of 13/1 from clean starts happened at the same point in 2 of the 4 instances (the chain stopped at 8 of 12); the cause is not known.

## Merging the rest of the search (evening of 2026-12-12)

From the rest of the search results (`faster_result2.json`, updated 2026-12-12 18:01), the 32 faster plans not in the previous file were re-verified (`--dmg-tol 1`). The 5 whose success right after contact dropped by 2/6 or more (24/0@10, 10/0@15, 22/1@17, 26/1@12, 10/1@15) were not merged.

With the other 27 merged, MAME gave 44/74 for starts right after contact, lower than 68/92 before (clean starts 320/320 and 291/291). So the 12 whose success right after contact dropped by 1/6 in the simulator were removed, and only the 15 below were kept (303 F faster in total).

| Formation | Current plan → faster plan | Right after contact |
|---|---|---|
| 14/1@15 | 192 F → 138 F | 6/6 → 6/6 |
| 14/0@15 | 192 F → 144 F | 6/6 → 6/6 |
| 26/0@10 | 138 F → 93 F | 1/6 → 1/6 |
| 24/1@13 | 165 F → 129 F | 1/6 → 1/6 |
| 24/1@12 | 162 F → 138 F | 1/6 → 1/6 |
| 9/0@11 | 144 F → 126 F | 1/6 → 1/6 |
| 24/1@11 | 162 F → 147 F | 1/6 → 1/6 |
| 22/0@16 | 171 F → 159 F | 4/6 → 4/6 |
| 1/1@8 | 135 F → 126 F | 1/6 → 1/6 |
| 17/1@10 | 162 F → 153 F | 1/6 → 1/6 |
| 8/1 | 138 F → 129 F | 1/6 → 1/6 |
| 17/0@11 | 153 F → 147 F | 1/6 → 1/6 |
| 28/0@15 | 138 F → 132 F | 1/6 → 1/6 |
| 28/1@15 | 138 F → 132 F | 1/6 → 1/6 |
| 8/0 | 138 F → 132 F | 1/6 → 2/6 |

Removed 12: 24/0@13, 24/1@10, 24/0@11, 24/0@12, 22/0@17, 25/0, 25/1, 9/0@12, 9/1@12, 18/1@19, 33/1@18, 33/1@19.

In MAME, even the 15 that did not drop in the simulator gave 31/50 for starts right after contact, somewhat lower than 45/59 before. There are few starts per formation, so this is not conclusive (26/0@10 was 0/2, against 8/8 before).

## Using the previous plan only with an orb (2026-12-12, night)

The plans from human play for 0/0@8, 0/1@8 and 11/1 failed only for one K of the orb formation, so they were not merged. `tss_plan_faster.py merge` now has `--orb-keep`: for each K the new plan fails, the current plan is kept as an orb plan (`orb_plans`). The agent looks there first in orb formations, so it normally uses the new plan and the previous plan only with an orb at that K.

| Formation | Current plan -> plan from human play | Right after contact | K that fails with an orb | Result |
|---|---|---|---|---|
| 0/1@8 | 150 F -> 153 F | 1/6 -> 5/6 | 3 | merged (K = 3 uses the previous 150 F plan) |
| 0/0@8 | 150 F -> 144 F | 1/6 -> 4/6 | 2 | not merged |
| 11/1 | 150 F -> 150 F | 1/6 -> 4/6 | 2 | not merged |

Besides the orb, the plans for 0/0@8 and 11/1 get hit when the detonating shot misses and the player stays at the detonation position (the current plans do not). So they were not taken even with `--orb-keep`.

The orb check (character 10, all 3328 cases) found no missing plan and no failure.

## Plans made from human play (2026-12-12, night; record 20261212_233235)

Plans were made from a record of human play of 11 of the 12 removed formations and 0/0@8. The rule is the same as before (at most 3 F slower than the current plan, successes right after contact at least those of the current plan and 1.3.1, and better in one of the two). They were merged with `--orb-keep`.

| Formation | Current plan -> plan from human play | Right after contact | MAME right after contact (new / before) |
|---|---|---|---|
| 9/1@12 | 144 F -> 105 F | 1/6 -> 2/6 | 10/10 / 0/3 |
| 9/0@12 | 144 F -> 111 F | 1/6 -> 2/6 | 7/7 / 1/7 |
| 24/0@13 | 165 F -> 135 F | 1/6 -> 3/6 | 1/1 / 12/12 |
| 22/0@17 | 162 F -> 153 F | 2/6 -> 5/6 | 3/3 / 14/14 |
| 33/1@18 | 225 F -> 216 F | 6/6 -> 6/6 | 9/9 / 9/9 |
| 25/0 | 165 F -> 153 F | 1/6 -> 3/6 | 5/6 / 5/7 |
| 24/0@11 | 162 F -> 153 F | 1/6 -> 2/6 | 5/8 / 2/2 |
| 24/1@10 | 174 F -> 162 F (the previous plan with an orb at K = 0) | 2/6 -> 3/6 | 4/4 / 5/5 |
| 25/1 | 165 F -> 153 F | 1/6 -> 1/6 | 6/16 / 4/8 |

In total this is 165 F faster (162 F with 0/1@8 from the previous section). For 24/0@11, 24/1@10 and 25/1, the plan with the most successes got hit when the detonating shot missed, so the next plan was used.

Formations not changed:
- 0/0@8, 24/0@12: every plan that met the rule got hit when the detonating shot missed (the current plan does not).
- 18/1@19: no plan met the rule (the faster plans are weak right after contact).

MAME (ND, 4 x 600 s; the 9 formations above and 0/1@8): clean starts 325/325 (before 305/305), starts right after contact 57/72 (before 57/74). The orb check (character 10, all 3328 cases) found no missing plan and no failure.

## Merging the continued search (2026-12-13)

Of the continued search results (`faster_result2.json`, updated 2026-12-13 09:18), the 64 faster plans not in the earlier files were checked again. In the previous section, plans that lost 1/6 right after contact also did worse in MAME, so this time they were merged with `--dmg-tol 0` (no plan with fewer successes right after contact than the current plan) and `--orb-keep`. 25 were taken (none kept the previous plan for an orb). Of these, the 7 whose success rate right after contact dropped in MAME were removed, and the 18 below were kept (333 F faster in total). The other 39 all had fewer successes right after contact than the current plan.

| Formation | Current plan -> faster plan | Right after contact |
|---|---|---|
| 10/1@18 | 126 F -> 120 F | 2/6 -> 2/6 |
| 26/1@8 | 243 F -> 186 F | 6/6 -> 6/6 |
| 20/1@10 | 126 F -> 114 F | 1/6 -> 1/6 |
| 28/1@18 | 120 F -> 111 F | 1/6 -> 1/6 |
| 3/0@17 | 117 F -> 105 F | 1/6 -> 1/6 |
| 24/1@16 | 117 F -> 108 F | 1/6 -> 1/6 |
| 30/0@19 | 120 F -> 96 F | 1/6 -> 1/6 |
| 10/0@20 | 114 F -> 108 F | 1/6 -> 1/6 |
| 10/1@20 | 114 F -> 108 F | 1/6 -> 1/6 |
| 10/0@19 | 186 F -> 114 F | 1/6 -> 1/6 |
| 26/0@20 | 108 F -> 90 F | 1/6 -> 1/6 |
| 26/1@20 | 111 F -> 81 F | 1/6 -> 1/6 |
| 0/0@13 | 105 F -> 96 F | 1/6 -> 1/6 |
| 26/0@15 | 102 F -> 90 F | 1/6 -> 1/6 |
| 0/0@15 | 96 F -> 90 F | 1/6 -> 1/6 |
| 23/0@15 | 96 F -> 90 F | 1/6 -> 1/6 |
| 0/0@14 | 99 F -> 93 F | 1/6 -> 1/6 |
| 9/0@20 | 87 F -> 54 F | 0/6 -> 0/6 |

MAME (ND, 4 x 600 s; 25 formations; before = da58fea): clean starts 349/349 (before 298/298), starts right after contact 63/101 (before 81/123).

The 7 removed (MAME right after contact, new / before): 3/1@17 (2/5 / 11/12), 10/1@19 (0/2 / 2/2), 28/0@18 (3/4 / 6/6), 1/0@8 (2/3 / 3/3), 9/0@15 (2/4 / 4/6), 9/1@20 (2/3 / 3/4), 0/1@15 (2/4 / 3/5).

3/0@17 and 24/1@16 had no starts right after contact in the 25-formation check, so they were checked again on their own (showing only one formation repeats the same flow every time, so runs mixed with other formations to change the flow were added).

| Formation | MAME right after contact (new) | MAME right after contact (before) | Simulator (new and before) |
|---|---|---|---|
| 3/0@17 | 24/34 (71%) | 26/31 (84%) | 1/6 (only 48 frames after contact succeeds) |
| 24/1@16 | 17/41 (41%) | 15/33 (45%) | 1/6 (only 48 frames after contact succeeds) |

3/0@17 is somewhat lower with the new plan, and 24/1@16 is about the same. Both have few starts and the difference is not clear, so both keep the new plans. The orb check (character 10, all 3328 cases) found no missing plan and no failure.

## Merging the continued search (2026-12-13, afternoon)

Of the continued search results (`faster_result2.json`, updated 2026-12-13 14:49), the 5 faster plans not in the earlier files were checked again with `--dmg-tol 0` and `--orb-keep`, as in the previous section. 3 were taken, 27 F faster in total (none kept the previous plan for an orb). 9/0@18 and 8/0@20 were not taken because their successes right after contact drop from 1/6 to 0/6.

| Formation | Current plan -> faster plan | Right after contact |
|---|---|---|
| 8/1@20 | 72 F -> 63 F | 1/6 -> 1/6 |
| 9/0@19 | 72 F -> 60 F | 0/6 -> 0/6 |
| 9/1@19 | 72 F -> 66 F | 0/6 -> 0/6 |

For 9/0@19 and 9/1@19, both the current and the new plans succeed in 2 of 3 and 4 of 6 shifted starts.

MAME (ND, 4 x 600 s; the 3 formations above in different orders; before = da58fea): clean starts 324/325 (before 257/259), starts right after contact 73/176 (before 89/222). Right after contact per formation: 8/1@20 22/46 (before 36/65), 9/0@19 25/66 (before 24/77), 9/1@19 26/64 (before 29/80). The one clean failure happened with the previous plan (used for even-health formations and the like). The orb check (character 10, all 3328 cases) found no missing plan and no failure.

## Plans made from human play (2026-12-13; records 20261213_145306 and 20261213_150426)

Plans were made from records of human play of 6 of the 7 formations removed in the previous section and of 3/0@17 (same rule as before; plans that get hit when the detonating shot misses are left out). With all 7 merged, MAME gave 91/135 (67%) for starts right after contact, lower than 137/172 (80%) before (2fcc0fb). Only the 2 formations that improved were kept (90 F faster in total).

| Formation | Current plan -> plan from human play | Right after contact (simulator) | MAME right after contact (new / before) | Result |
|---|---|---|---|---|
| 10/1@19 | 186 F -> 117 F | 1/6 -> 3/6 | 11/16 / 9/16 | merged |
| 9/1@20 | 87 F -> 66 F | 0/6 -> 1/6 | 7/13 / 2/10 | merged |
| 3/1@17 | 117 F -> 69 F | 1/6 -> 1/6 | 11/16 / 14/16 | reverted |
| 28/0@18 | 123 F -> 111 F | 1/6 -> 1/6 | 22/31 / 36/39 | reverted |
| 9/0@15 | 90 F -> 81 F | 1/6 -> 1/6 | 21/28 / 45/53 | reverted |
| 0/1@15 | 96 F -> 90 F | 1/6 -> 2/6 | 3/12 / 4/9 | reverted |
| 3/0@17 | 105 F -> 69 F | 1/6 -> 1/6 | 16/19 / 27/29 | reverted |

As with the searched plans, plans that do not lose successes right after contact in the simulator often did worse in MAME. The 6 simulator starts right after contact do not seem to be enough to tell how a plan does in MAME. The orb check (character 10, all 3328 cases) found no missing plan and no failure.

## Plans made from human play (2026-12-13, evening; record 20261213_154549)

Plans were made from a record of human play of 24/1@16, 9/0@18 and 8/0@20 (same rule as before).

| Formation | Current plan -> plan from human play | Right after contact (simulator) | MAME right after contact (new / before) | Result |
|---|---|---|---|---|
| 8/0@20 | 72 F -> 63 F | 1/6 -> 1/6 | 28/58 / 26/55 | merged |
| 9/0@18 | 78 F -> 69 F | 1/6 -> 1/6 | 57/79 / 80/93 | reverted |

MAME (ND, 4 x 600 s; before = 6f8f3a6): clean starts 322/322 (before 322/324; both failures before were with the current 9/0@18 plan). 9/1@20 (10/18, before 7/21) and 10/1@19 (11/19, before 2/7), run alongside, did better with the plans merged in the previous section.

For 24/1@16, every plan from human play was more than 3 F slower than the current plan (108 F, 1/6 right after contact), so none met the rule (the best trade-offs between speed and successes right after contact were 114 F with 2/6, 120 F with 3/6 and 150 F with 6/6). The orb check (character 10, all 3328 cases) found no missing plan and no failure.
