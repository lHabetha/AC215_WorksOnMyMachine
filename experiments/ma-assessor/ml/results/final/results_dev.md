Split `dev`: 362 views, 60 unclear (left out), 97 with a change. Weighted to the 4,000-parcel random frame. Percent, with 90 % bootstrap intervals.

## Any change

| Method | Average precision | Precision | Recall | 'No change' right | Flagged | Located recall |
|---|---|---|---|---|---|---|
| M | 27 (22 to 34) | 34 (24 to 47) | 30 (21 to 39) | 86 (81 to 89) | 15 | 18 |
| A | 37 (30 to 47) | 29 (22 to 37) | 66 (55 to 77) | 90 (86 to 94) | 39 | 37 |
| B | 26 (21 to 34) | 24 (18 to 30) | 68 (58 to 78) | 89 (85 to 93) | 50 | 26 |
| D | 17 (14 to 21) | 9 (4 to 18) | 3 (1 to 6) | 82 (78 to 86) | 6 | 1 |
| E | 34 (26 to 45) | 41 (30 to 54) | 42 (32 to 53) | 88 (84 to 91) | 18 | 30 |
| fused | 44 (36 to 53) | 43 (32 to 56) | 40 (30 to 51) | 87 (83 to 91) | 16 | 41 |

## Prefilter: recall of changed views when this share of views is kept

| Method | 5 % | 10 % | 20 % | 30 % | 50 % | 70 % |
|---|---|---|---|---|---|---|
| M | 14 (10 to 19) | 21 (15 to 28) | 31 (22 to 40) | 37 (29 to 46) | 55 (50 to 61) | 73 (70 to 77) |
| A | 13 (10 to 21) | 25 (17 to 32) | 34 (26 to 44) | 52 (41 to 62) | 72 (62 to 82) | 81 (71 to 90) |
| B | 10 (6 to 15) | 17 (11 to 24) | 24 (17 to 33) | 37 (26 to 46) | 68 (53 to 75) | 83 (74 to 90) |
| D | 2 (0 to 5) | 7 (3 to 10) | 17 (14 to 20) | 27 (25 to 30) | 48 (46 to 50) | 69 (68 to 70) |
| E | 12 (8 to 20) | 29 (18 to 36) | 43 (33 to 52) | 46 (37 to 57) | 61 (51 to 70) | 76 (70 to 82) |
| fused | 18 (14 to 26) | 29 (22 to 38) | 41 (31 to 51) | 54 (43 to 64) | 73 (63 to 83) | 86 (77 to 95) |

## Per kind: precision / recall / average precision (number of positive views)

| Method | new_building | addition | outbuilding | pool | deck | solar | paving | dock | demolition | site_work | other |
|---|---|---|---|---|---|---|---|---|---|---|---|
| M | 50 / 88 / 47 (8) | not attempted (12) | 38 / 18 / 9 (20) | not attempted (13) | not attempted (32) | not attempted (20) | not attempted (32) | not attempted (2) | not attempted (6) | not attempted (4) | not attempted (9) |
| A | 100 / 12 / 13 (8) | 0 / 0 / 2 (12) | 32 / 16 / 8 (20) | 0 / 0 / 1 (13) | 33 / 2 / 5 (32) | 7 / 3 / 3 (20) | 12 / 15 / 9 (32) | not attempted (2) | 0 / 0 / 1 (6) | 100 / 28 / 29 (4) | 5 / 78 / 4 (9) |
| B | 100 / 75 / 75 (8) | 29 / 38 / 13 (12) | 35 / 14 / 7 (20) | not attempted (13) | not attempted (32) | not attempted (20) | not attempted (32) | not attempted (2) | 2 / 50 / 1 (6) | not attempted (4) | not attempted (9) |
| D | not attempted (8) | not attempted (12) | not attempted (20) | 3 / 14 / 2 (13) | not attempted (32) | not attempted (20) | not attempted (32) | not attempted (2) | not attempted (6) | not attempted (4) | not attempted (9) |
| E | 60 / 38 / 18 (8) | 5 / 5 / 2 (12) | 40 / 33 / 20 (20) | 80 / 28 / 25 (13) | 11 / 6 / 9 (32) | 37 / 46 / 22 (20) | 45 / 49 / 34 (32) | not attempted (2) | not attempted (6) | 0 / 0 / 1 (4) | not attempted (9) |
| fused | 54 / 88 / 62 (8) | 23 / 44 / 14 (12) | 48 / 53 / 26 (20) | 67 / 28 / 23 (13) | 18 / 6 / 9 (32) | 16 / 49 / 14 (20) | 46 / 39 / 29 (32) | not attempted (2) | 4 / 17 / 2 (6) | 100 / 14 / 17 (4) | 26 / 19 / 10 (9) |

## Average precision by group (view level)

| Method | building | pool | deck | deck or paving | solar |
|---|---|---|---|---|---|
| M | 21 (13 to 33) | not attempted | not attempted | not attempted | not attempted |
| A | 20 (11 to 33) | 1 (1 to 2) | 5 (3 to 9) | 13 (9 to 20) | 3 (2 to 7) |
| B | 28 (19 to 41) | not attempted | not attempted | not attempted | not attempted |
| D | not attempted | 2 (1 to 3) | not attempted | not attempted | not attempted |
| E | 21 (13 to 36) | 25 (9 to 50) | 9 (4 to 14) | 37 (25 to 51) | 22 (8 to 52) |
| fused | 38 (27 to 55) | 23 (5 to 47) | 9 (4 to 14) | 33 (23 to 46) | 14 (7 to 28) |

## Size of a located change (detector area against the labelled outline)

| Method | Sizes compared | Median error | Median ratio |
|---|---|---|---|
| M | 18 | 23 (6 to 226) | 1.05 |
| A | 18 | 55 (33 to 85) | 0.50 |
| B | 22 | 29 (15 to 55) | 0.82 |
| D | 1 | 92 (92 to 92) | 0.08 |
| E | 41 | 46 (41 to 53) | 0.55 |
| fused | 60 | 46 (30 to 53) | 0.71 |
