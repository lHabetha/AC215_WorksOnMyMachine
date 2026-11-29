Split `test`: 354 views, 52 unclear (left out), 88 with a change. Weighted to the 4,000-parcel random frame. Percent, with 90 % bootstrap intervals.

## Any change

| Method | Average precision | Precision | Recall | 'No change' right | Flagged | Located recall |
|---|---|---|---|---|---|---|
| M | 24 (19 to 32) | 35 (22 to 50) | 18 (11 to 28) | 84 (80 to 88) | 10 | 17 |
| A | 33 (24 to 45) | 30 (23 to 39) | 55 (43 to 66) | 88 (84 to 92) | 33 | 34 |
| B | 34 (26 to 46) | 22 (17 to 29) | 56 (44 to 68) | 86 (80 to 90) | 45 | 28 |
| D | 22 (16 to 30) | 40 (16 to 70) | 8 (2 to 14) | 83 (79 to 86) | 4 | 2 |
| E | 43 (31 to 56) | 40 (29 to 53) | 41 (31 to 53) | 87 (83 to 91) | 18 | 30 |
| fused | 61 (51 to 71) | 55 (43 to 67) | 56 (44 to 68) | 90 (87 to 93) | 18 | 47 |

## Prefilter: recall of changed views when this share of views is kept

| Method | 5 % | 10 % | 20 % | 30 % | 50 % | 70 % |
|---|---|---|---|---|---|---|
| M | 11 (7 to 15) | 19 (13 to 26) | 33 (24 to 41) | 41 (34 to 50) | 58 (52 to 65) | 75 (71 to 79) |
| A | 13 (7 to 18) | 20 (12 to 33) | 36 (27 to 47) | 47 (37 to 59) | 65 (53 to 77) | 80 (67 to 88) |
| B | 16 (11 to 24) | 26 (16 to 34) | 30 (21 to 41) | 36 (28 to 50) | 63 (52 to 75) | 76 (64 to 85) |
| D | 9 (4 to 15) | 14 (9 to 20) | 24 (20 to 29) | 33 (30 to 37) | 52 (50 to 55) | 71 (70 to 73) |
| E | 16 (9 to 24) | 29 (19 to 38) | 47 (36 to 58) | 67 (54 to 76) | 75 (67 to 84) | 85 (80 to 90) |
| fused | 25 (17 to 31) | 32 (25 to 44) | 60 (50 to 72) | 74 (63 to 83) | 82 (75 to 93) | 95 (88 to 100) |

## Per kind: precision / recall / average precision (number of positive views)

| Method | new_building | addition | outbuilding | pool | deck | solar | paving | dock | demolition | site_work | other |
|---|---|---|---|---|---|---|---|---|---|---|---|
| M | 26 / 100 / 26 (5) | not attempted (11) | 38 / 10 / 12 (20) | not attempted (13) | not attempted (36) | not attempted (14) | not attempted (23) | not attempted (1) | not attempted (12) | not attempted (3) | not attempted (6) |
| A | - / 0 / 0 (5) | 7 / 9 / 2 (11) | 0 / 0 / 5 (20) | 0 / 0 / 2 (13) | - / 0 / 7 (36) | 12 / 4 / 6 (14) | 20 / 28 / 9 (23) | not attempted (1) | 9 / 8 / 5 (12) | - / 0 / 1 (3) | 2 / 60 / 5 (6) |
| B | 100 / 60 / 60 (5) | 21 / 36 / 17 (11) | 90 / 19 / 23 (20) | not attempted (13) | not attempted (36) | not attempted (14) | not attempted (23) | not attempted (1) | 2 / 33 / 20 (12) | not attempted (3) | not attempted (6) |
| D | not attempted (5) | not attempted (11) | not attempted (20) | 0 / 0 / 2 (13) | not attempted (36) | not attempted (14) | not attempted (23) | not attempted (1) | not attempted (12) | not attempted (3) | not attempted (6) |
| E | 24 / 40 / 40 (5) | 0 / 0 / 1 (11) | 27 / 30 / 24 (20) | 17 / 16 / 10 (13) | 6 / 3 / 7 (36) | 12 / 29 / 26 (14) | 33 / 50 / 34 (23) | not attempted (1) | not attempted (12) | 0 / 0 / 1 (3) | not attempted (6) |
| fused | 38 / 100 / 91 (5) | 8 / 45 / 10 (11) | 28 / 34 / 29 (20) | 22 / 22 / 10 (13) | 13 / 3 / 7 (36) | 14 / 49 / 28 (14) | 29 / 47 / 40 (23) | not attempted (1) | 24 / 33 / 12 (12) | - / 0 / 1 (3) | 8 / 13 / 4 (6) |

## Average precision by group (view level)

| Method | building | pool | deck | deck or paving | solar |
|---|---|---|---|---|---|
| M | 17 (10 to 28) | not attempted | not attempted | not attempted | not attempted |
| A | 8 (4 to 12) | 2 (1 to 3) | 7 (5 to 9) | 18 (11 to 30) | 6 (1 to 18) |
| B | 33 (18 to 53) | not attempted | not attempted | not attempted | not attempted |
| D | not attempted | 2 (1 to 3) | not attempted | not attempted | not attempted |
| E | 25 (14 to 48) | 10 (2 to 35) | 7 (5 to 11) | 38 (22 to 55) | 26 (8 to 49) |
| fused | 32 (22 to 50) | 10 (2 to 34) | 7 (5 to 12) | 46 (31 to 62) | 28 (10 to 53) |

## Size of a located change (detector area against the labelled outline)

| Method | Sizes compared | Median error | Median ratio |
|---|---|---|---|
| M | 19 | 20 (11 to 231) | 1.00 |
| A | 13 | 59 (58 to 81) | 0.42 |
| B | 25 | 55 (21 to 90) | 0.84 |
| E | 40 | 63 (33 to 69) | 0.57 |
| fused | 67 | 63 (56 to 69) | 0.70 |
