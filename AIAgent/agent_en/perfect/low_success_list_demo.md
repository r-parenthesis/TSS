# Formations with low success rates without interference, and formations with no known way (2026-11-28, MAME demo)

**Scope**: formations 0-7 at speeds 9 and 12, formations 8-35 at speeds 9, 12, 15 and 20. Both directions for all, 256 keys in total.

**Method**
- On the practice ROM, 1P does nothing. Outside of plans, the demo removes reapers and sent attacks.
- For each key, only the first plan the agent uses was tried.
- The 232 keys with plans were first tried 2-3 times each, and the 64 keys below 80% were retried 5-10 times each in short sessions.
  - In the first long session, plans that normally succeed sometimes failed (state seems to drift over long runs). So the retried results are used.
- The first attempt after startup always fails, so it is not counted.

**Result**: of the 232 keys with plans, **36 keys** have a success rate below 80%.

## 1. Low success rate (below 80%)

| Key | Successes/attempts | Failure reasons | Plan |
|---|---|---|---|
| ~~10/0@12~~ | 6/8 (75%) -> with a plan from a human model 22/22 (11-29) | incomplete chain 2 | wait at [(0, '0xa400', '0x5000')], pop all bubbles, 5 shots |
| ~~15/1~~ | 5/9 (56%) -> with a plan from a human model 23/23 (11-29) | incomplete chain 4, hit 4 | wait at [(0, '0xb400', '0x5000')], 2 shots |
| ~~16/1@12~~ | 6/9 (67%) -> with a plan from a human model 23/23 (11-29) | incomplete chain 2, timeout 1, hit 3 | speed 9 plan with time scaled by 9/12: mirrored: wait at [(0, '0xc4 |
| ~~18/0~~ | 4/7 (57%) -> with a plan from a human model 18/18 (11-29) | incomplete chain 2, timeout 1, hit 2 | shot steps #2×1@0 → #7×1@0 → #0×2@122 |
| ~~20/0@12~~ | 2/8 (25%) -> with a plan from a human model 25/26 (11-29) | incomplete chain 6 | wait at [(0, '0xb400', '0x5000')], pop all bubbles, 4 shots |
| ~~20/0@15~~ | 1/7 (14%) -> with a plan from a human model 27/27 (11-29) | incomplete chain 6 | wait at [(0, '0xb400', '0x6800')], pop all bubbles, 4 shots |
| ~~20/1@15~~ | 1/7 (14%) -> with a plan from a human model 27/27 (11-29) | incomplete chain 6 | mirrored: wait at [(0, '0xb400', '0x6800')], pop all bubbles, 4 |
| ~~22/1@20~~ | 3/5 (60%) -> with a plan from a human model 23/23 (11-29) | incomplete chain 2 | speed 9 plan with time scaled by 9/20: mirrored: wait at [(0, '0xb4 |
| ~~23/1@15~~ | 5/9 (56%) -> with a plan from a human model 26/26 (11-29) | incomplete chain 4, hit 4 | wait at [(0, '0xa400', '0x5000')], 3 shots |
| ~~24/1@12~~ | 0/8 (0%) -> with a plan from a human model 23/23 (11-29) | incomplete chain 8 | mirrored: wait at [(0, '0xa400', '0x5000')], 3 shots |
| ~~24/0@20~~ | 0/8 (0%) -> with a plan from a human model 28/28 (11-29) | incomplete chain 8 | wait at [(0, '0xa400', '0x5000')], 3 shots |
| ~~24/1@20~~ | 0/9 (0%) -> with a plan from a human model 28/28 (11-29) | incomplete chain 9 | mirrored: wait at [(0, '0xa400', '0x5000')], 3 shots |
| ~~25/1~~ | 6/9 (67%) -> with a plan from a human model 19/19 (11-29) | incomplete chain 3 | mirrored: wait at [(0, '0xb400', '0x6800')], pop all bubbles, 4 |
| ~~25/0@15~~ | 4/8 (50%) -> with a plan from a human model 27/27 (11-29) | incomplete chain 4 | wait at [(0, '0xb400', '0x6800')], pop all bubbles, 4 shots |
| ~~25/1@15~~ | 2/8 (25%) -> with a plan from a human model 27/27 (11-29) | incomplete chain 6 | mirrored: wait at [(0, '0xb400', '0x6800')], pop all bubbles, 4 |
| ~~25/0@20~~ | 0/7 (0%) -> with a plan from a human model 25/27 (11-29) | incomplete chain 7 | wait at [(0, '0x9c00', '0x8000')], pop all bubbles, 4 shots |
| ~~25/1@20~~ | 2/9 (22%) -> with a plan from a human model 25/27 (11-29) | incomplete chain 7 | mirrored: wait at [(0, '0x9c00', '0x8000')], pop all bubbles, 4 |
| ~~27/0@15~~ | 3/7 (43%) -> with a plan from a human model 24/24 (11-29) | incomplete chain 2, timeout 2, hit 3 | speed 9 plan with time scaled by 9/15: lure [(0, '0x9c00', '0x |
| ~~27/1@20~~ | 1/7 (14%) -> with a plan from a human model 28/28 (11-29) | incomplete chain 4, timeout 2 | mirrored: wait at [(0, '0xc400', '0x5000')], 2 shots |
| ~~28/0@12~~ | 0/8 (0%) -> with a plan from a human model 23/23 (11-29) | incomplete chain 8, hit 8 | wait at [(0, '0xa400', '0x5000')], pop all bubbles, 4 shots |
| ~~28/1@12~~ | 0/6 (0%) -> with a plan from a human model 23/23 (11-29) | incomplete chain 4, timeout 2, hit 1 | mirrored: wait at [(0, '0xa400', '0x5000')], pop all bubbles, 4 |
| ~~28/0@15~~ | 1/9 (11%) -> with a plan from a human model 23/23 (11-29) | incomplete chain 8 | wait at [(0, '0xa400', '0x5000')], pop all bubbles, 4 shots |
| ~~28/1@15~~ | 7/9 (78%) -> with a plan from a human model 23/23 (11-29) | incomplete chain 1, timeout 1 | mirrored: wait at [(0, '0xb400', '0x5000')], pop all bubbles, 4 |
| ~~28/0@20~~ | 2/9 (22%) -> with a plan from a human model 26/26 (11-29) | incomplete chain 7, hit 6 | wait at [(0, '0xa400', '0x5000')], pop all bubbles, 3 shots |
| ~~28/1@20~~ | 1/8 (12%) -> with a plan from a human model 26/26 (11-29) | incomplete chain 5, timeout 2 | speed 9 plan with time scaled by 9/20: mirrored: wait at [(0, '0xb4 |
| ~~29/0~~ | 0/7 (0%) -> with a plan from a human model 14/14 (11-29) | incomplete chain 4, timeout 3, hit 1 | wait at [(0, '0x9c00', '0x8000')], pop all bubbles, 10 shots |
| ~~29/1@20~~ | 0/9 (0%) -> with a plan from a human model 23/25 (11-29) | incomplete chain 9 | wait at [(0, '0xb400', '0x6800')], pop all bubbles, 8 shots |
| ~~30/0@15~~ | 0/8 (0%) -> with a plan from a human model 22/22 (11-29) | incomplete chain 8 | wait at [(0, '0xa400', '0x5000')], pop all bubbles, 5 shots |
| ~~30/1@15~~ | 1/9 (11%) -> with a plan from a human model 22/22 (11-29) | incomplete chain 8 | mirrored: wait at [(0, '0xa400', '0x5000')], pop all bubbles, 5 |
| ~~30/1@20~~ | 6/10 (60%) -> with a plan from a human model 24/24 (11-29) | incomplete chain 4 | mirrored: wait at [(0, '0xb400', '0x5000')], 4 shots |
| ~~31/0@12~~ | 4/6 (67%) -> with a plan from a human model 17/17 (11-29) | incomplete chain 1, timeout 1, hit 1 | speed 9 plan with time scaled by 9/12: move sideways from slightly below center; comes down diagonally |
| ~~31/0@15~~ | 7/10 (70%) -> with a plan from a human model 20/20 (11-29) | incomplete chain 3 | speed 9 plan with time scaled by 9/15: move sideways from slightly below center; comes down diagonally |
| ~~32/1~~ | 3/5 (60%) -> with a plan from a human model 17/17 (model collecting the star coin) (11-29) | incomplete chain 2 | shot steps #0×3@156 |
| 32/0@20 (assumes star coin) | 6/8 (75%) | incomplete chain 2 | wait at [(0, '0xa400', '0x5000')], 2 shots |
| 32/1@20 (assumes star coin) | 5/10 (50%) | incomplete chain 5 | mirrored: wait at [(0, '0xa400', '0x5000')], 2 shots |
| 35/0@20 (assumes star coin) | 3/9 (33%) | incomplete chain 6 | wait at [(0, '0xc400', '0x5000')], 3 shots |

## 2. No way found (no plan): 24 keys

| Formation | Keys |
|---|---|
| 20 | ~~20/0@20~~ -> with a plan from a human model 23/23 (11-29) |
| 21 | ~~21/0@20 21/1@20~~ -> with a plan from a human model 23/24 (11-29) |
| 29 | ~~29/0@12 29/0@15 29/0@20 29/1@12 29/1@15~~ → plan from a human model (11-29) |
| 30 | 30/0@12 30/1@12 |
| 32 | ~~32/0@12 32/0@15 32/1@12 32/1@15~~ → plan from a human model (collecting the star coin, 11-29) |
| 33 | ~~33/0@12 33/0@15 33/1@12 33/1@15~~ → plan from a human model (collecting the star coin, 11-29) |
| 34 | 34/0@15 34/1@12 34/1@15 |
| 35 | 35/0@12 35/0@15 35/1@12 |

## 3. Only plans unusable in real matches: 12 keys

These plans assume collecting the star coin or getting hit, and work only in the demo.

32/0 32/0@20 32/1@20 33/0 33/0@20 33/1 33/1@20 34/0@20 34/1 34/1@20 35/0@20 35/1@20

Together, 2 and 3 mean that **36 keys** of the 256 in scope have no way to perfect in real matches.
They are formations 20 and 21 at speed 20, formations 29 and 30, and special bubble formations 32-35.
