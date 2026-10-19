# Showdown 20261015T173607Z

Report run `20261015T184403Z-bce87e84`; evaluation run `20261015T183949Z-6fd38371`; method runs M0 `20261015T174535Z-567278fb`, M1 `20261015T175820Z-5c8d0c7a`, M2 `20261015T180949Z-c5dbf2f2`, M3 `20261015T175407Z-d1e3672c`, M4 `20261015T182257Z-e555ac3c`. OSM reference features in CONUS: airport 1744, solar_farm 10479.

Medians over the queries. Recall@K against M0 (exact). Objects from each list's top 10,000 cells.

| method | config | recall@100 vs M0 | recall@1k | recall@10k | precision@50 objects | OSM recall (top 200) | ms/query K=100 | K=1k | K=10k | build/load s | RAM GB (resident) | peak RSS GB (incl. mapped tiles) |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 1.000 | 1.000 | 0.260 | 0.0043 | 1893 | 1894 | 1893 | 162 | 365 | 487 |
| M1 | y10 | 0.405 | 0.668 | 0.879 | 0.260 | 0.0041 | 971 | 1043 | 1669 | 120 | 129 | 485 |
| M1 | y100 | 0.845 | 0.973 | 1.000 | 0.260 | 0.0043 | 1049 | 1670 | 7377 | 120 | 129 | 485 |
| M2 | y10 | 1.000 | 1.000 | 1.000 | 0.260 | 0.0043 | 1251 | 1306 | 1804 | 176 | 258 | 488 |
| M2 | y100 | 1.000 | 1.000 | 1.000 | 0.260 | 0.0043 | 1312 | 1781 | 7194 | 176 | 258 | 488 |
| M3 | x0.1 | 1.000 | 0.994 | 0.978 | 0.260 | 0.0043 | 22 | 21 | 23 | 187 | 387 | 488 |
| M3 | x0.4 | 1.000 | 1.000 | 1.000 | 0.260 | 0.0043 | 87 | 88 | 89 | 187 | 387 | 488 |
| M3 | x1.5 | 1.000 | 1.000 | 1.000 | 0.260 | 0.0043 | 294 | 302 | 295 | 187 | 387 | 488 |
| M4 | n16-y10 | 0.420 | 0.682 | 0.843 | 0.260 | 0.0041 | 20 | 81 | 529 | 376 | 129 | 488 |
| M4 | n16-y100 | 0.855 | 0.914 | 0.971 | 0.260 | 0.0043 | 80 | 513 | 3669 | 376 | 129 | 488 |
| M4 | n64-y10 | 0.405 | 0.668 | 0.882 | 0.260 | 0.0041 | 29 | 89 | 549 | 376 | 129 | 488 |
| M4 | n64-y100 | 0.845 | 0.974 | 0.997 | 0.260 | 0.0043 | 89 | 550 | 3766 | 376 | 129 | 488 |
| M4 | n256-y10 | 0.405 | 0.668 | 0.879 | 0.260 | 0.0041 | 68 | 126 | 585 | 376 | 129 | 488 |
| M4 | n256-y100 | 0.845 | 0.973 | 1.000 | 0.260 | 0.0043 | 128 | 593 | 3851 | 376 | 129 | 488 |

## airport-desert_southwest

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.320 | 0.0103 | 959 | 1907 | desert_southwest: 9, other: 7 |
| M1 | y10 | 0.971 | 0.320 | 0.0103 | 964 | 1531 | desert_southwest: 9, other: 7 |
| M1 | y100 | 1.000 | 0.320 | 0.0103 | 959 | 7055 | desert_southwest: 9, other: 7 |
| M2 | y10 | 1.000 | 0.320 | 0.0103 | 959 | 1745 | desert_southwest: 9, other: 7 |
| M2 | y100 | 1.000 | 0.320 | 0.0103 | 959 | 6944 | desert_southwest: 9, other: 7 |
| M3 | x0.1 | 1.000 | 0.320 | 0.0103 | 958 | 24 | desert_southwest: 9, other: 7 |
| M3 | x0.4 | 1.000 | 0.320 | 0.0103 | 959 | 108 | desert_southwest: 9, other: 7 |
| M3 | x1.5 | 1.000 | 0.320 | 0.0103 | 959 | 400 | desert_southwest: 9, other: 7 |
| M4 | n16-y10 | 0.977 | 0.320 | 0.0103 | 962 | 418 | desert_southwest: 9, other: 7 |
| M4 | n16-y100 | 1.000 | 0.320 | 0.0103 | 958 | 3162 | desert_southwest: 9, other: 7 |
| M4 | n64-y10 | 0.971 | 0.320 | 0.0103 | 964 | 446 | desert_southwest: 9, other: 7 |
| M4 | n64-y100 | 1.000 | 0.320 | 0.0103 | 959 | 3110 | desert_southwest: 9, other: 7 |
| M4 | n256-y10 | 0.971 | 0.320 | 0.0103 | 964 | 473 | desert_southwest: 9, other: 7 |
| M4 | n256-y100 | 1.000 | 0.320 | 0.0103 | 959 | 3326 | desert_southwest: 9, other: 7 |

## airport-humid_southeast

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.060 | 0.0063 | 1551 | 1899 | humid_southeast: 1, other: 2 |
| M1 | y10 | 0.838 | 0.060 | 0.0057 | 1618 | 1630 | humid_southeast: 1, other: 2 |
| M1 | y100 | 1.000 | 0.060 | 0.0063 | 1550 | 7184 | humid_southeast: 1, other: 2 |
| M2 | y10 | 1.000 | 0.060 | 0.0063 | 1550 | 1786 | humid_southeast: 1, other: 2 |
| M2 | y100 | 1.000 | 0.060 | 0.0063 | 1551 | 6993 | humid_southeast: 1, other: 2 |
| M3 | x0.1 | 0.935 | 0.060 | 0.0063 | 1586 | 29 | humid_southeast: 1, other: 2 |
| M3 | x0.4 | 1.000 | 0.060 | 0.0063 | 1551 | 88 | humid_southeast: 1, other: 2 |
| M3 | x1.5 | 1.000 | 0.060 | 0.0063 | 1551 | 266 | humid_southeast: 1, other: 2 |
| M4 | n16-y10 | 0.816 | 0.060 | 0.0057 | 1644 | 508 | humid_southeast: 1, other: 2 |
| M4 | n16-y100 | 0.927 | 0.060 | 0.0063 | 1584 | 3136 | humid_southeast: 1, other: 2 |
| M4 | n64-y10 | 0.840 | 0.060 | 0.0057 | 1616 | 524 | humid_southeast: 1, other: 2 |
| M4 | n64-y100 | 1.000 | 0.060 | 0.0063 | 1550 | 3368 | humid_southeast: 1, other: 2 |
| M4 | n256-y10 | 0.838 | 0.060 | 0.0057 | 1618 | 556 | humid_southeast: 1, other: 2 |
| M4 | n256-y100 | 1.000 | 0.060 | 0.0063 | 1550 | 3429 | humid_southeast: 1, other: 2 |

## airport-midwest_farmland

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.280 | 0.0109 | 2230 | 1887 | midwest_farmland: 11, other: 3 |
| M1 | y10 | 0.732 | 0.280 | 0.0109 | 2382 | 1770 | midwest_farmland: 11, other: 3 |
| M1 | y100 | 0.996 | 0.280 | 0.0109 | 2228 | 8092 | midwest_farmland: 11, other: 3 |
| M2 | y10 | 0.982 | 0.280 | 0.0109 | 2217 | 1906 | midwest_farmland: 11, other: 3 |
| M2 | y100 | 1.000 | 0.280 | 0.0109 | 2230 | 7794 | midwest_farmland: 11, other: 3 |
| M3 | x0.1 | 1.000 | 0.280 | 0.0109 | 2230 | 34 | midwest_farmland: 11, other: 3 |
| M3 | x0.4 | 1.000 | 0.280 | 0.0109 | 2230 | 108 | midwest_farmland: 11, other: 3 |
| M3 | x1.5 | 1.000 | 0.280 | 0.0109 | 2230 | 346 | midwest_farmland: 11, other: 3 |
| M4 | n16-y10 | 0.738 | 0.280 | 0.0109 | 2371 | 623 | midwest_farmland: 11, other: 3 |
| M4 | n16-y100 | 0.999 | 0.280 | 0.0109 | 2228 | 4418 | midwest_farmland: 11, other: 3 |
| M4 | n64-y10 | 0.732 | 0.280 | 0.0109 | 2382 | 639 | midwest_farmland: 11, other: 3 |
| M4 | n64-y100 | 0.996 | 0.280 | 0.0109 | 2228 | 4580 | midwest_farmland: 11, other: 3 |
| M4 | n256-y10 | 0.732 | 0.280 | 0.0109 | 2382 | 655 | midwest_farmland: 11, other: 3 |
| M4 | n256-y100 | 0.996 | 0.280 | 0.0109 | 2228 | 4252 | midwest_farmland: 11, other: 3 |

## airport-mountain_west

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.260 | 0.0086 | 610 | 1889 | mountain_west: 11, other: 2 |
| M1 | y10 | 0.988 | 0.260 | 0.0086 | 616 | 1487 | mountain_west: 11, other: 2 |
| M1 | y100 | 1.000 | 0.260 | 0.0086 | 610 | 7351 | mountain_west: 11, other: 2 |
| M2 | y10 | 1.000 | 0.260 | 0.0086 | 610 | 1675 | mountain_west: 11, other: 2 |
| M2 | y100 | 1.000 | 0.260 | 0.0086 | 610 | 6948 | mountain_west: 11, other: 2 |
| M3 | x0.1 | 0.985 | 0.280 | 0.0086 | 613 | 19 | mountain_west: 12, other: 2 |
| M3 | x0.4 | 0.998 | 0.260 | 0.0086 | 610 | 85 | mountain_west: 11, other: 2 |
| M3 | x1.5 | 1.000 | 0.260 | 0.0086 | 610 | 291 | mountain_west: 11, other: 2 |
| M4 | n16-y10 | 0.977 | 0.280 | 0.0086 | 622 | 365 | mountain_west: 12, other: 2 |
| M4 | n16-y100 | 0.984 | 0.280 | 0.0086 | 616 | 3346 | mountain_west: 12, other: 2 |
| M4 | n64-y10 | 0.987 | 0.260 | 0.0086 | 618 | 417 | mountain_west: 11, other: 2 |
| M4 | n64-y100 | 0.998 | 0.260 | 0.0086 | 610 | 3391 | mountain_west: 11, other: 2 |
| M4 | n256-y10 | 0.988 | 0.260 | 0.0086 | 616 | 455 | mountain_west: 11, other: 2 |
| M4 | n256-y100 | 1.000 | 0.260 | 0.0086 | 610 | 3640 | mountain_west: 11, other: 2 |

## airport-northeast

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.260 | 0.0155 | 2465 | 1889 | midwest_farmland: 5, northeast: 5, other: 3 |
| M1 | y10 | 0.623 | 0.240 | 0.0149 | 2751 | 1708 | midwest_farmland: 4, northeast: 5, other: 3 |
| M1 | y100 | 0.986 | 0.260 | 0.0155 | 2474 | 7403 | midwest_farmland: 5, northeast: 5, other: 3 |
| M2 | y10 | 0.933 | 0.260 | 0.0155 | 2511 | 1851 | midwest_farmland: 5, northeast: 5, other: 3 |
| M2 | y100 | 1.000 | 0.260 | 0.0155 | 2465 | 7396 | midwest_farmland: 5, northeast: 5, other: 3 |
| M3 | x0.1 | 0.999 | 0.260 | 0.0155 | 2465 | 31 | midwest_farmland: 5, northeast: 5, other: 3 |
| M3 | x0.4 | 1.000 | 0.260 | 0.0155 | 2465 | 114 | midwest_farmland: 5, northeast: 5, other: 3 |
| M3 | x1.5 | 1.000 | 0.260 | 0.0155 | 2465 | 401 | midwest_farmland: 5, northeast: 5, other: 3 |
| M4 | n16-y10 | 0.629 | 0.240 | 0.0149 | 2753 | 609 | midwest_farmland: 4, northeast: 5, other: 3 |
| M4 | n16-y100 | 0.990 | 0.260 | 0.0155 | 2472 | 4128 | midwest_farmland: 5, northeast: 5, other: 3 |
| M4 | n64-y10 | 0.623 | 0.240 | 0.0149 | 2751 | 588 | midwest_farmland: 4, northeast: 5, other: 3 |
| M4 | n64-y100 | 0.986 | 0.260 | 0.0155 | 2473 | 4140 | midwest_farmland: 5, northeast: 5, other: 3 |
| M4 | n256-y10 | 0.623 | 0.240 | 0.0149 | 2751 | 661 | midwest_farmland: 4, northeast: 5, other: 3 |
| M4 | n256-y100 | 0.986 | 0.260 | 0.0155 | 2474 | 4062 | midwest_farmland: 5, northeast: 5, other: 3 |

## solar_farm-desert_southwest

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.794 | 0.0019 | 34 | 1892 | desert_southwest: 27 |
| M1 | y10 | 1.000 | 0.794 | 0.0019 | 34 | 1438 | desert_southwest: 27 |
| M1 | y100 | 1.000 | 0.794 | 0.0019 | 34 | 6848 | desert_southwest: 27 |
| M2 | y10 | 1.000 | 0.794 | 0.0019 | 34 | 1683 | desert_southwest: 27 |
| M2 | y100 | 1.000 | 0.794 | 0.0019 | 34 | 6900 | desert_southwest: 27 |
| M3 | x0.1 | 1.000 | 0.794 | 0.0019 | 34 | 18 | desert_southwest: 27 |
| M3 | x0.4 | 1.000 | 0.794 | 0.0019 | 34 | 80 | desert_southwest: 27 |
| M3 | x1.5 | 1.000 | 0.794 | 0.0019 | 34 | 274 | desert_southwest: 27 |
| M4 | n16-y10 | 1.000 | 0.794 | 0.0019 | 34 | 302 | desert_southwest: 27 |
| M4 | n16-y100 | 1.000 | 0.794 | 0.0019 | 34 | 2833 | desert_southwest: 27 |
| M4 | n64-y10 | 1.000 | 0.794 | 0.0019 | 34 | 320 | desert_southwest: 27 |
| M4 | n64-y100 | 1.000 | 0.794 | 0.0019 | 34 | 2879 | desert_southwest: 27 |
| M4 | n256-y10 | 1.000 | 0.794 | 0.0019 | 34 | 367 | desert_southwest: 27 |
| M4 | n256-y100 | 1.000 | 0.794 | 0.0019 | 34 | 3136 | desert_southwest: 27 |

## solar_farm-humid_southeast

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.260 | 0.0022 | 1335 | 1895 | humid_southeast: 11, other: 2 |
| M1 | y10 | 0.701 | 0.260 | 0.0024 | 1626 | 1713 | humid_southeast: 11, other: 2 |
| M1 | y100 | 0.990 | 0.260 | 0.0022 | 1343 | 8294 | humid_southeast: 11, other: 2 |
| M2 | y10 | 1.000 | 0.260 | 0.0022 | 1335 | 1821 | humid_southeast: 11, other: 2 |
| M2 | y100 | 1.000 | 0.260 | 0.0022 | 1335 | 8003 | humid_southeast: 11, other: 2 |
| M3 | x0.1 | 0.942 | 0.240 | 0.0022 | 1338 | 25 | humid_southeast: 10, other: 2 |
| M3 | x0.4 | 0.999 | 0.260 | 0.0022 | 1337 | 90 | humid_southeast: 11, other: 2 |
| M3 | x1.5 | 1.000 | 0.260 | 0.0022 | 1335 | 294 | humid_southeast: 11, other: 2 |
| M4 | n16-y10 | 0.708 | 0.260 | 0.0024 | 1573 | 557 | humid_southeast: 11, other: 2 |
| M4 | n16-y100 | 0.936 | 0.240 | 0.0022 | 1344 | 3992 | humid_southeast: 10, other: 2 |
| M4 | n64-y10 | 0.705 | 0.260 | 0.0024 | 1618 | 609 | humid_southeast: 11, other: 2 |
| M4 | n64-y100 | 0.991 | 0.260 | 0.0022 | 1342 | 4385 | humid_southeast: 11, other: 2 |
| M4 | n256-y10 | 0.701 | 0.260 | 0.0024 | 1626 | 657 | humid_southeast: 11, other: 2 |
| M4 | n256-y100 | 0.990 | 0.260 | 0.0022 | 1343 | 4449 | humid_southeast: 11, other: 2 |

## solar_farm-midwest_farmland

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.260 | 0.0016 | 1749 | 1925 | midwest_farmland: 12, other: 1 |
| M1 | y10 | 0.921 | 0.260 | 0.0016 | 1814 | 1714 | midwest_farmland: 12, other: 1 |
| M1 | y100 | 1.000 | 0.260 | 0.0016 | 1749 | 9133 | midwest_farmland: 12, other: 1 |
| M2 | y10 | 1.000 | 0.260 | 0.0016 | 1749 | 1902 | midwest_farmland: 12, other: 1 |
| M2 | y100 | 1.000 | 0.260 | 0.0016 | 1749 | 9024 | midwest_farmland: 12, other: 1 |
| M3 | x0.1 | 0.970 | 0.260 | 0.0016 | 1760 | 13 | midwest_farmland: 12, other: 1 |
| M3 | x0.4 | 0.998 | 0.260 | 0.0016 | 1748 | 79 | midwest_farmland: 12, other: 1 |
| M3 | x1.5 | 1.000 | 0.260 | 0.0016 | 1749 | 296 | midwest_farmland: 12, other: 1 |
| M4 | n16-y10 | 0.914 | 0.260 | 0.0016 | 1820 | 586 | midwest_farmland: 12, other: 1 |
| M4 | n16-y100 | 0.959 | 0.260 | 0.0016 | 1777 | 5393 | midwest_farmland: 12, other: 1 |
| M4 | n64-y10 | 0.924 | 0.260 | 0.0016 | 1808 | 588 | midwest_farmland: 12, other: 1 |
| M4 | n64-y100 | 0.998 | 0.260 | 0.0016 | 1748 | 5204 | midwest_farmland: 12, other: 1 |
| M4 | n256-y10 | 0.921 | 0.260 | 0.0016 | 1814 | 646 | midwest_farmland: 12, other: 1 |
| M4 | n256-y100 | 1.000 | 0.260 | 0.0016 | 1749 | 5278 | midwest_farmland: 12, other: 1 |

## solar_farm-mountain_west

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.060 | 0.0007 | 262 | 1906 | other: 3 |
| M1 | y10 | 0.681 | 0.060 | 0.0010 | 329 | 1439 | other: 3 |
| M1 | y100 | 0.987 | 0.060 | 0.0010 | 261 | 6205 | other: 3 |
| M2 | y10 | 1.000 | 0.060 | 0.0007 | 262 | 1566 | other: 3 |
| M2 | y100 | 1.000 | 0.060 | 0.0007 | 262 | 5865 | other: 3 |
| M3 | x0.1 | 0.914 | 0.060 | 0.0010 | 275 | 22 | other: 3 |
| M3 | x0.4 | 1.000 | 0.060 | 0.0007 | 262 | 98 | other: 3 |
| M3 | x1.5 | 1.000 | 0.060 | 0.0007 | 262 | 373 | other: 3 |
| M4 | n16-y10 | 0.664 | 0.040 | 0.0010 | 320 | 280 | other: 2 |
| M4 | n16-y100 | 0.913 | 0.060 | 0.0010 | 275 | 2293 | other: 3 |
| M4 | n64-y10 | 0.686 | 0.040 | 0.0010 | 324 | 326 | other: 2 |
| M4 | n64-y100 | 0.990 | 0.060 | 0.0007 | 264 | 2533 | other: 3 |
| M4 | n256-y10 | 0.681 | 0.060 | 0.0010 | 329 | 377 | other: 3 |
| M4 | n256-y100 | 0.987 | 0.060 | 0.0010 | 261 | 2648 | other: 3 |

## solar_farm-northeast

| method | config | recall@10k vs M0 | precision@50 | OSM recall | objects | ms (K=10k) | hits by region (top 50) |
|---|---|---|---|---|---|---|---|
| M0 | exact | 1.000 | 0.100 | 0.0016 | 1528 | 1891 | northeast: 5 |
| M1 | y10 | 0.947 | 0.100 | 0.0016 | 1540 | 1738 | northeast: 5 |
| M1 | y100 | 1.000 | 0.100 | 0.0016 | 1528 | 8535 | northeast: 5 |
| M2 | y10 | 1.000 | 0.100 | 0.0016 | 1528 | 1827 | northeast: 5 |
| M2 | y100 | 1.000 | 0.100 | 0.0016 | 1528 | 8393 | northeast: 5 |
| M3 | x0.1 | 0.936 | 0.100 | 0.0015 | 1542 | 15 | northeast: 5 |
| M3 | x0.4 | 0.998 | 0.100 | 0.0016 | 1526 | 71 | northeast: 5 |
| M3 | x1.5 | 1.000 | 0.100 | 0.0016 | 1528 | 272 | northeast: 5 |
| M4 | n16-y10 | 0.869 | 0.100 | 0.0015 | 1589 | 550 | northeast: 5 |
| M4 | n16-y100 | 0.899 | 0.100 | 0.0015 | 1575 | 4347 | northeast: 5 |
| M4 | n64-y10 | 0.944 | 0.100 | 0.0016 | 1542 | 574 | northeast: 5 |
| M4 | n64-y100 | 0.996 | 0.100 | 0.0016 | 1524 | 4630 | northeast: 5 |
| M4 | n256-y10 | 0.947 | 0.100 | 0.0016 | 1540 | 614 | northeast: 5 |
| M4 | n256-y100 | 1.000 | 0.100 | 0.0016 | 1528 | 4727 | northeast: 5 |
