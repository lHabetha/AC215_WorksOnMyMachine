# ANN benchmark: l80, 1924 tiles, 1,633,779,135 valid cells

Machine: macOS-27.0.1-arm64-arm-64bit-Mach-O. Queries: 9 prototype, 8 seed, 20 random. Recall is per group; each k is its own search.

Exact search: p50 85139.6 ms, p95 87656.9 ms per query.

| factory | build s | index MB |
|---|---|---|
| `IVF16384_HNSW32,PQ32` | 9166.01 | 62408 |

| factory | nprobe | rerank | prototype r@100 | seed r@100 | random r@100 | p50/p95 ms k=100 | first query ms |
|---|---|---|---|---|---|---|---|
| `IVF16384_HNSW32,PQ32` | 64 | 10 | 0.983 | 1.000 | 0.992 | 550.27 / 1046.93 | 1405.6 |
| `IVF16384_HNSW32,PQ32` | 128 | 10 | 0.996 | 1.000 | 0.993 | 467.29 / 807.92 | 451.9 |
| `IVF16384_HNSW32,PQ32` | 256 | 10 | 0.998 | 1.000 | 0.993 | 836.59 / 1403.48 | 1133.4 |

Top 10 cells for the all-seed prototype (exact):

| rank | score | lat, lon | map | chip |
|---|---|---|---|---|
| 1 | 0.8958 | 35.37007, -117.88111 | [maps](https://www.google.com/maps/place/35.37007,-117.88111/@35.37007,-117.88111,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-117.88773753315544,35.36466512022583,-117.87447973412043,35.37547593103664&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 2 | 0.8956 | 34.83449, -114.49052 | [maps](https://www.google.com/maps/place/34.83449,-114.49052/@34.83449,-114.49052,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-114.49710611721267,34.8290795952397,-114.4839351406473,34.83989040605051&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 3 | 0.8953 | 36.13779, -113.8819 | [maps](https://www.google.com/maps/place/36.13779,-113.88190/@36.13779,-113.88190,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-113.88859580043984,36.13238915717738,-113.8752094746066,36.14319996798819&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 4 | 0.8951 | 35.37149, -117.88465 | [maps](https://www.google.com/maps/place/35.37149,-117.88465/@35.37149,-117.88465,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-117.89127569075922,35.366081914366816,-117.87801765899337,35.376892725177626&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 5 | 0.8949 | 36.134, -113.88976 | [maps](https://www.google.com/maps/place/36.13400,-113.88976/@36.13400,-113.88976,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-113.8964557311176,36.128594725042134,-113.88307005257691,36.139405535852944&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 6 | 0.8936 | 35.38629, -117.93061 | [maps](https://www.google.com/maps/place/35.38629,-117.93061/@35.38629,-117.93061,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-117.93724111311663,35.380884342004855,-117.92398064884442,35.391695152815664&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 7 | 0.8928 | 36.13616, -113.88984 | [maps](https://www.google.com/maps/place/36.13616,-113.88984/@36.13616,-113.88984,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-113.89653521727354,36.13075574331957,-113.88314917009939,36.14156655413038&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 8 | 0.8918 | 35.36936, -117.87934 | [maps](https://www.google.com/maps/place/35.36936,-117.87934/@35.36936,-117.87934,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-117.88596850009236,35.36395668350733,-117.87271081742315,35.37476749431814&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 9 | 0.8907 | 36.12968, -113.8896 | [maps](https://www.google.com/maps/place/36.12968,-113.88960/@36.12968,-113.88960,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-113.89629678419752,36.124272685691544,-113.88291184280621,36.135083496502354&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 10 | 0.8906 | 36.13782, -113.88101 | [maps](https://www.google.com/maps/place/36.13782,-113.88101/@36.13782,-113.88101,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-113.88770774994188,36.132410539368294,-113.87432142046072,36.143221350179104&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind.
