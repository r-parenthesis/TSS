# Formations with low perfect success rates, and formations with no known way (as of 2026-11-28)

Data used: actual matches in MAME (AI vs CPU, normal ROM)
- 13 matches of 2400 seconds (plus 2 partial ones), from the tests of the waiting position, decoy and dodge-and-return mechanisms.
- Plans were started 2,365 times; formations appeared 5,129 times.
- The previous version (11-25, counts from the practice ROM demo) was replaced by this table.

## 1. Success rates in actual matches (per formation)

**Columns**
- Failure reasons are split into 3.
  - Aborted by attack: a reaper or sent attack approached and the plan was abandoned
  - Incomplete chain: the formation ended but the perfect condition was not met
  - Hit: hit midway through the plan
- "Plan success rate" excludes the attempts aborted by attacks. It shows how good the plan itself is.

| Formation | Successes | Aborted by attack | Incomplete chain | Hit | Overall rate | Plan success rate |
|---|---|---|---|---|---|---|
| 0 | 80 | 38 | 12 | 14 | 56% | **75%** |
| 1 | 38 | 23 | 4 | 0 | 58% | 90% |
| 2 | 28 | 10 | 4 | 4 | 61% | **78%** |
| 3 | 63 | 38 | 2 | 1 | 61% | 95% |
| 4 | 15 | 16 | 1 | 0 | 47% | 94% |
| 5 | 43 | 110 | 7 | 4 | **26%** | 80% |
| 6 | 78 | 53 | 6 | 2 | 56% | 91% |
| 7 | 85 | 36 | 16 | 6 | 59% | **79%** |
| 8 | 44 | 62 | 10 | 15 | 34% | **64%** |
| 9 | 57 | 67 | 17 | 7 | 39% | **70%** |
| 10 | 54 | 81 | 16 | 3 | 35% | **74%** |
| 11 | 65 | 51 | 9 | 3 | 51% | 84% |
| 12 | 19 | 15 | 0 | 1 | 54% | 95% |
| 13 | 23 | 42 | 0 | 2 | 34% | 92% |
| 14 | 38 | 34 | 0 | 0 | 53% | 100% |
| 15 | 13 | 26 | 5 | 0 | 30% | **72%** |
| 16 | 22 | 22 | 3 | 1 | 46% | 85% |
| 17 | 16 | 42 | 0 | 5 | **25%** | **76%** |
| 18 | 12 | 20 | 0 | 1 | 36% | 92% |
| 19 | 19 | 54 | 0 | 0 | **26%** | 100% |
| 20 | 15 | 33 | 5 | 0 | **28%** | **75%** |
| 21 | 10 | 17 | 1 | 1 | 34% | 83% |
| 22 | 21 | 53 | 0 | 0 | **28%** | 100% |
| 23 | 18 | 11 | 1 | 2 | 56% | 86% |
| 24 | 28 | 32 | 3 | 1 | 44% | 88% |
| 25 | 14 | 15 | 0 | 0 | 48% | 100% |
| 26 | 9 | 24 | 1 | 3 | **24%** | **69%** |
| 27 | 10 | 17 | 4 | 3 | 29% | **59%** |
| 28 | 29 | 40 | 5 | 1 | 39% | 83% |
| 30 | 5 | 4 | 3 | 1 | 38% | **56%** |
| 31 | 35 | 44 | 0 | 1 | 44% | 97% |
| 34, 35, 38 (bubble) | 3 | 5 | 0 | 2 | 30% | 60% |

(Formations 29, 32 and 33 never had a plan started in actual matches. See 2 below)

### Keys with low plan success rates (4 or more attempts excluding those aborted by attacks)

| Key | Successes/attempts | Main failures |
|---|---|---|
| 15/1@15 | 1/4 | incomplete chain 3 |
| 2/1 | 1/4 | incomplete chain 3 |
| 9/1@15 | 2/7 | incomplete chain 4, hit 1 |
| 17/0@12 | 2/5 | hit 3 |
| 5/0@14 | 2/5 | hit 3 |
| 11/1@15, 20/1@12, 8/0@15 | 2/4 | incomplete chain 2 |
| 6/1@11 | 4/8 | incomplete chain 4 |
| 9/1@13 | 5/10 | hit 4 |
| 8/1@13 | 10/19 | hit 8 |
| 9/1@10 | 7/13 | incomplete chain 6 |
| 2/0@12 | 5/9 | hit 4 |
| 0/1@12 | 21/33 | hit 12 (20/20 in the demo; apparently because the start position differs in actual matches) |
| 7/1@12 | 11/17 | incomplete chain 6 |

### Formations with a large share of attempts aborted by attacks

These are formations with long plans or long waits.
- 5 (110/164)
- 19 (54/73)
- 22 (53/74)
- 17 (42/63)
- 13 (42/67)
- 26 (24/37)

This is where the "dodge and return to the plan" mechanism (`--dodge`, under test) is expected to help.

## 2. No known way (no plan)

### (a) No plan at the basic speeds (9, 12, 15, 20)

Plans unusable in actual matches (those assuming collecting the star coin or getting hit) are counted as missing.

| Formation | Directions and speeds with no plan | Notes |
|---|---|---|
| 0, 1, 2, 4, 5, 6, 7 | 15 and 20 in both directions | groups 0 and 1 appear only in the first 8 formations of a round, so they are rarely fast |
| 3 | 20 in both directions | same as above |
| 20 | 20 in direction 0 | |
| 21 | 20 in both directions | |
| 29 | 12, 15, 20 in direction 0; 12, 15 in direction 1 | appeared 101 times in actual matches, never with a plan |
| 30 | 12 in both directions | |
| 32 (bubble) | all speeds in direction 0; 12, 15, 20 in direction 1 | same script as 36 |
| 33 (bubble) | all | same script as 37 |
| 34 (bubble) | 15, 20 in direction 0; 9, 12, 15, 20 in direction 1 | same script as 38 |
| 35 (bubble) | 12, 15, 20 in direction 0; 12, 20 in direction 1 | same script as 39 |

### (b) Mismatch with the speeds that appear in actual matches (the biggest gap)

In actual matches, formation speeds take various values between 9 and 20. But most plans were made only at 9, 12, 15 and 20. So **for 54% of the formations that appeared, there was no plan for that speed and no plan could be used.**

| Speed | Times appeared | Times a plan could be used | Library keys |
|---|---|---|---|
| 9 | 269 | 269 | 72 |
| **10** | 434 | 19 | 1 |
| 11 | 877 | 439 | 21 |
| 12 | 763 | 693 | 63 |
| **13** | 798 | 266 | 18 |
| **14** | 766 | 58 | 5 |
| 15 | 557 | 480 | 49 |
| **16** | 353 | 86 | 14 |
| 17 | 152 | 17 | 5 |
| 18 | 87 | 15 | 6 |
| 19 | 49 | 3 | 4 |
| 20 | 24 | 20 | 52 |

Combinations that most often had "no plan for that speed" in actual matches (top):
- 2/1@11 (65 times)
- 6/0@10 (42 times)
- 20/0@11 (37 times)
- 26/1@11 (32 times)
- 11/0@13 (31 times)
- 2/1@10 (30 times)
- 31/1@14, 3/0@14 (28 times each)
- 14/1@13, 3/0@10, 4/0@10 (27 times each)

The speed distribution changes with match conditions (AI vs CPU, character, round length), so this is a rough guide.

## 3. Candidate improvements

1. **Make plans for intermediate speeds (10, 13, 14, 16)**
   - Try plans for nearby speeds as is in the simulator and register them if they succeed (cheap).
   - If not, search at that speed or use human plans.
2. **Reduce attempts aborted by attacks**
   - Dodge and return to the plan (`--dodge`, under test in MAME).
3. **Review keys with poor plans**
   - Targets include 27, 30, 8, 26, 9, 15, the hits of 0/1@12 and 8/1@13, and the incomplete chains of 7/1@12.
4. **Make plans for formations without plans**
   - 29 and the special bubble formations (32-35). Human models would make this faster.
