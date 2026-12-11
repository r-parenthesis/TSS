# Keys with no usable plan, per character (updated 2026-12-11)

Results checked in the simulator for each character.
The targets are 938 keys: formations 0-35, both directions, speeds 8-20.
For the keys listed here, the agent does not go for a perfect when playing that character.
Since 2026-12-11, formations with even health (`chars_even`) and during fever (`chars_fever`) are listed separately from normal formations.
On 2026-12-11, the plans the agent picks were checked with the unshifted start (exactly at the plan's waiting position) and plans that fail are no longer used (`tss_plan_faster.py nominal`). This left 20 combinations without a usable plan (0 before).
On the same day, plans made from a record of a human playing those characters, 20261211_232430 (1P side; only perfects on complete formations, none that took a star coin), were added, bringing it back to 0.
Character 0 uses plans checked with character 10 (same performance).
Characters 5 and 9 were checked from character 10's starting state with only the character number rewritten (there are no records of 2P playing 5 or 9).
The remaining keys of characters 5 and 9 were filled with plans made from records of a human playing characters 5 and 9 (20261201_225601, 20261201_230400; both on the 1P side).

| Character | 3 | 0 | 1 | 2 | 4 | 5 | 6 | 7 | 8 | 9 | 10 | 11 | 12 |
|---|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 11-29 | 0 | - | 1 | 4 | 9 | - | 5 | 3 | 3 | - | 9 | 35 | 13 |
| 12-01 | 0 | 0 | 0 | 0 | 0 | 8 | 0 | 0 | 0 | 15 | 0 | 0 | 0 |
| 12-05 (rechecked with the 1P side cleared) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 3 | 0 |
| 12-05 (after adding the character 11 human record) | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| 12-11 (after removing plans that fail from the unshifted start), normal formations | 0 | 0 | 0 | 2 | 2 | 1 | 0 | 0 | 1 | 0 | 0 | 1 | 0 |
| 12-11, formations with even health | 0 | 0 | 0 | 4 | 4 | 0 | 0 | 0 | 1 | 0 | 0 | 1 | 0 |
| 12-11, during fever | 0 | 0 | 0 | 0 | 0 | 1 | 0 | 0 | 0 | 0 | 0 | 0 | 2 |
| 12-11 (after adding plans from the human record 20261211_232430), normal, even health and fever | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |

## Character 3 (0 combinations)

none

## Character 0 (0 combinations)

none

## Character 1 (0 combinations)

none

## Character 2 (0 combinations)

2026-12-11: none (the combinations below were filled with plans for character 2 made from the human record 20261211_232430; each succeeds from 3 of 3 shifted starts in the simulator)

- normal formations: 8/0@20, 8/1@20
- formations with even health: 3/0@17, 4/1@15, 13/0@11, 13/1@11

## Character 4 (0 combinations)

2026-12-11: none (the combinations below were filled with plans for character 4 made from the human record 20261211_232430; each succeeds from 3 of 3 shifted starts in the simulator)

- normal formations: 8/0@19, 8/1@19
- formations with even health: 8/0@19, 8/0@20, 8/1@19, 8/1@20

## Character 5 (0 combinations)

2026-12-11: none (the combinations below were filled with plans for character 5 made from the human record 20261211_232430; each succeeds from 3 of 3 shifted starts in the simulator)

- normal formations: 4/1@15
- during fever: 4/1@15

## Character 6 (0 combinations)

none

## Character 7 (0 combinations)

none

## Character 8 (0 combinations)

2026-12-11: none (the combinations below were filled with plans for character 8 made from the human record 20261211_232430; each succeeds from 3 of 3 shifted starts in the simulator)

- normal formations: 0/0@11
- formations with even health: 0/0@11

## Character 9 (0 combinations)

none

## Character 10 (0 combinations)

none

## Character 11 (0 combinations)

2026-12-11: none (the combinations below were filled with plans for character 11 made from the human record 20261211_232430; each succeeds from 3 of 3 shifted starts in the simulator)

- normal formations: 0/0@11
- formations with even health: 0/0@11

2026-12-05: none (the remaining 24/1@8, 28/1@8 and 29/1@16 were filled with plans made from a record of a human playing character 11, 20261205_191847 (1P side); each is 3/3 for all 12 characters)

## Character 12 (0 combinations)

2026-12-11: none (the combinations below were filled with plans for character 12 made from the human record 20261211_232430; each succeeds from 3 of 3 shifted starts in the simulator)

- during fever: 25/0@20, 25/1@20
