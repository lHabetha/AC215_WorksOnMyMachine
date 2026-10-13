# ANN benchmark: l80, 1924 tiles, 1,633,779,135 valid cells

Machine: macOS-27.0.1-arm64-arm-64bit-Mach-O. Queries: 9 prototype, 8 seed, 20 random. Recall is per group; each k is its own search.

Exact search: p50 89237.0 ms, p95 91902.1 ms per query.

| factory | build s | index MB |
|---|---|---|
| `IVF16384_HNSW32,PQ32` | 9166.01 | 62408 |

| factory | nprobe | rerank | prototype r@100 | seed r@100 | random r@100 | p50/p95 ms k=100 | first query ms |
|---|---|---|---|---|---|---|---|
| `IVF16384_HNSW32,PQ32` | 64 | 10 | 0.989 | 0.998 | 0.992 | 367.15 / 621.49 | 471.8 |
| `IVF16384_HNSW32,PQ32` | 128 | 10 | 0.989 | 0.998 | 0.993 | 274.56 / 618.33 | 218.1 |
| `IVF16384_HNSW32,PQ32` | 256 | 10 | 0.989 | 0.998 | 0.993 | 543.94 / 980.54 | 429.7 |

Top 10 cells for the all-seed prototype (exact):

| rank | score | lat, lon | map | chip |
|---|---|---|---|---|
| 1 | 0.9619 | 35.5795, -115.43324 | [maps](https://www.google.com/maps/place/35.57950,-115.43324/@35.57950,-115.43324,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43988551887684,35.57409487795495,-115.42659314045052,35.58490568876576&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 2 | 0.9611 | 35.58807, -115.42689 | [maps](https://www.google.com/maps/place/35.58807,-115.42689/@35.58807,-115.42689,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.4335385355381,35.582667029477435,-115.42024473411524,35.593477840288244&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 3 | 0.9596 | 35.57523, -115.43774 | [maps](https://www.google.com/maps/place/35.57523,-115.43774/@35.57523,-115.43774,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.44438238159736,35.56982582815124,-115.43109071161837,35.58063663896205&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 4 | 0.9593 | 35.57517, -115.43332 | [maps](https://www.google.com/maps/place/35.57517,-115.43332/@35.57517,-115.43332,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43996942995355,35.56976854259585,-115.42667776948005,35.58057935340666&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 5 | 0.9586 | 35.58386, -115.4358 | [maps](https://www.google.com/maps/place/35.58386,-115.43580/@35.58386,-115.43580,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.44244964400083,35.578455611649304,-115.4291565417581,35.58926642246011&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 6 | 0.9585 | 35.57737, -115.43593 | [maps](https://www.google.com/maps/place/35.57737,-115.43593/@35.57737,-115.43593,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.44257531728059,35.57196610412296,-115.4292832921422,35.58277691493377&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 7 | 0.9584 | 35.5759, -115.43331 | [maps](https://www.google.com/maps/place/35.57590,-115.43331/@35.57590,-115.43331,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43995544601587,35.570489598717174,-115.4266636658942,35.581300409527984&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 8 | 0.9571 | 35.57956, -115.43765 | [maps](https://www.google.com/maps/place/35.57956,-115.43765/@35.57956,-115.43765,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.44429870765502,35.57415217259728,-115.43100631971966,35.58496298340809&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 9 | 0.9562 | 35.57743, -115.44034 | [maps](https://www.google.com/maps/place/35.57743,-115.44034/@35.57743,-115.44034,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.44698839494309,35.5720232973331,-115.4336963603135,35.582834108143906&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 10 | 0.9561 | 35.57806, -115.43327 | [maps](https://www.google.com/maps/place/35.57806,-115.43327/@35.57806,-115.43327,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43991349122265,35.5726527665336,-115.42662135213092,35.58346357734441&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind.
