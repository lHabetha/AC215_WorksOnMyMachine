Split `dev`: 362 views, 70 unclear (left out), 83 with a change. Weighted to the 4,000-parcel random frame. Percent, with 90 % bootstrap intervals.

## Any change

| Method | Average precision | Precision | Recall | 'No change' right | Flagged | Located recall |
|---|---|---|---|---|---|---|
| M | 25 (20 to 31) | 27 (19 to 38) | 27 (19 to 36) | 87 (83 to 91) | 15 | 17 |
| A | 35 (28 to 46) | 45 (31 to 61) | 30 (21 to 41) | 89 (85 to 92) | 10 | 22 |
| B | 26 (20 to 33) | 21 (16 to 27) | 71 (60 to 82) | 92 (87 to 95) | 49 | 32 |
| D | 14 (11 to 18) | 9 (3 to 20) | 4 (1 to 7) | 85 (81 to 88) | 6 | 1 |
| E | 34 (25 to 48) | 38 (27 to 50) | 48 (37 to 61) | 91 (87 to 94) | 19 | 32 |
| fused | 47 (39 to 57) | 59 (43 to 77) | 34 (25 to 45) | 89 (86 to 93) | 9 | 35 |

## Prefilter: recall of changed views when this share of views is kept

| Method | 5 % | 10 % | 20 % | 30 % | 50 % | 70 % |
|---|---|---|---|---|---|---|
| M | 16 (11 to 22) | 21 (15 to 30) | 28 (20 to 37) | 34 (26 to 44) | 53 (48 to 59) | 72 (69 to 75) |
| A | 15 (11 to 24) | 30 (20 to 38) | 40 (29 to 50) | 49 (38 to 62) | 71 (59 to 81) | 81 (71 to 91) |
| B | 12 (8 to 19) | 19 (13 to 27) | 26 (19 to 36) | 39 (27 to 49) | 71 (56 to 79) | 80 (69 to 90) |
| D | 1 (0 to 5) | 7 (3 to 11) | 18 (14 to 21) | 28 (25 to 31) | 48 (46 to 51) | 69 (68 to 70) |
| E | 15 (8 to 25) | 32 (19 to 41) | 49 (37 to 59) | 52 (42 to 66) | 63 (52 to 74) | 78 (72 to 84) |
| fused | 23 (18 to 33) | 34 (26 to 45) | 46 (36 to 58) | 55 (45 to 69) | 72 (63 to 86) | 86 (76 to 96) |

## Per kind: precision / recall / average precision (number of positive views)

| Method | new_building | addition | outbuilding | pool | deck | solar | paving | dock | demolition | site_work | other |
|---|---|---|---|---|---|---|---|---|---|---|---|
| M | 50 / 88 / 47 (8) | not attempted (11) | 38 / 23 / 11 (19) | not attempted (12) | not attempted (26) | not attempted (19) | not attempted (25) | not attempted (1) | not attempted (6) | not attempted (1) | not attempted (6) |
| A | 100 / 12 / 13 (8) | 0 / 0 / 2 (11) | 32 / 20 / 10 (19) | - / 0 / 1 (12) | 50 / 2 / 5 (26) | 7 / 3 / 4 (19) | 50 / 9 / 9 (25) | not attempted (1) | 0 / 0 / 1 (6) | 0 / 0 / 0 (1) | 3 / 13 / 2 (6) |
| B | 100 / 75 / 75 (8) | 26 / 48 / 13 (11) | 35 / 18 / 8 (19) | not attempted (12) | not attempted (26) | not attempted (19) | not attempted (25) | not attempted (1) | 22 / 17 / 6 (6) | not attempted (1) | not attempted (6) |
| D | not attempted (8) | not attempted (11) | not attempted (19) | 3 / 15 / 2 (12) | not attempted (26) | not attempted (19) | not attempted (25) | not attempted (1) | not attempted (6) | not attempted (1) | not attempted (6) |
| E | 60 / 38 / 18 (8) | 9 / 6 / 2 (11) | 41 / 34 / 21 (19) | 80 / 30 / 27 (12) | 100 / 5 / 9 (26) | 37 / 48 / 22 (19) | 39 / 49 / 31 (25) | not attempted (1) | not attempted (6) | 0 / 0 / 0 (1) | not attempted (6) |
| fused | 58 / 88 / 66 (8) | 30 / 32 / 18 (11) | 42 / 59 / 30 (19) | 47 / 30 / 24 (12) | 13 / 7 / 9 (26) | 17 / 51 / 15 (19) | 47 / 34 / 28 (25) | not attempted (1) | 4 / 17 / 2 (6) | 0 / 0 / 0 (1) | 33 / 27 / 14 (6) |

## Average precision by group (view level)

| Method | building | pool | deck | deck or paving | solar |
|---|---|---|---|---|---|
| M | 25 (15 to 37) | not attempted | not attempted | not attempted | not attempted |
| A | 24 (12 to 40) | 1 (1 to 2) | 5 (3 to 10) | 12 (8 to 20) | 4 (2 to 7) |
| B | 32 (21 to 47) | not attempted | not attempted | not attempted | not attempted |
| D | not attempted | 2 (1 to 4) | not attempted | not attempted | not attempted |
| E | 24 (15 to 42) | 27 (8 to 52) | 9 (4 to 16) | 35 (25 to 49) | 22 (7 to 47) |
| fused | 47 (33 to 64) | 24 (4 to 48) | 9 (4 to 17) | 32 (22 to 46) | 15 (7 to 29) |

## Size of a located change (detector area against the labelled outline)

| Method | Sizes compared | Median error | Median ratio |
|---|---|---|---|
| M | 16 | 21 (8 to 129) | 1.05 |
| A | 16 | 55 (51 to 86) | 0.49 |
| B | 24 | 33 (19 to 59) | 0.81 |
| D | 1 | 92 (92 to 92) | 0.08 |
| E | 37 | 46 (32 to 58) | 0.54 |
| fused | 56 | 44 (26 to 53) | 0.74 |
