# ANN benchmark: l80, 160 tiles, 123,007,522 valid cells

Machine: macOS-27.0.1-arm64-arm-64bit-Mach-O. Queries: 7 prototype, 6 seed, 100 random. Recall is per group; each k is its own search.

Exact search: p50 2464.5 ms, p95 2575.6 ms per query.

| factory | build s | index MB |
|---|---|---|
| `IVF16384_HNSW32,PQ32` | 1012.58 | 4709 |

| factory | nprobe | rerank | prototype r@100 | seed r@100 | random r@100 | prototype r@1000 | seed r@1000 | random r@1000 | p50/p95 ms k=100 | p50/p95 ms k=1000 | first query ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| `IVF16384_HNSW32,PQ32` | 32 | 0 | 0.710 | 0.823 | 0.699 | 0.865 | 0.905 | 0.779 | 9.14 / 87.54 | 2.77 / 3.22 | 7.3 |
| `IVF16384_HNSW32,PQ32` | 64 | 0 | 0.710 | 0.825 | 0.700 | 0.867 | 0.906 | 0.783 | 6.55 / 38.26 | 4.39 / 5.05 | 10.1 |
| `IVF16384_HNSW32,PQ32` | 128 | 0 | 0.710 | 0.825 | 0.700 | 0.867 | 0.906 | 0.784 | 14.72 / 81.51 | 7.35 / 8.64 | 132.5 |
| `IVF16384_HNSW32,PQ32` | 256 | 0 | 0.710 | 0.825 | 0.700 | 0.867 | 0.906 | 0.784 | 26.32 / 89.39 | 13.56 / 15.96 | 31.9 |
| `IVF16384_HNSW32,PQ32` | 32 | 10 | 1.000 | 0.997 | 0.991 | 0.995 | 0.995 | 0.981 | 3.11 / 3.57 | 6.61 / 7.57 | 6.9 |
| `IVF16384_HNSW32,PQ32` | 64 | 10 | 1.000 | 1.000 | 0.996 | 1.000 | 0.999 | 0.995 | 4.69 / 5.39 | 8.11 / 9.34 | 8.4 |
| `IVF16384_HNSW32,PQ32` | 128 | 10 | 1.000 | 1.000 | 0.997 | 1.000 | 1.000 | 0.998 | 7.7 / 9.11 | 11.3 / 12.85 | 11.3 |
| `IVF16384_HNSW32,PQ32` | 256 | 10 | 1.000 | 1.000 | 0.997 | 1.000 | 1.000 | 0.999 | 13.85 / 16.4 | 17.76 / 19.81 | 18.7 |

Top 10 cells for the all-seed prototype (exact):

| rank | score | lat, lon | map | chip |
|---|---|---|---|---|
| 1 | 0.9547 | 35.58807, -115.42689 | [maps](https://www.google.com/maps/place/35.58807,-115.42689/@35.58807,-115.42689,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.4335385355381,35.582667029477435,-115.42024473411524,35.593477840288244&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 2 | 0.9538 | 35.57517, -115.43332 | [maps](https://www.google.com/maps/place/35.57517,-115.43332/@35.57517,-115.43332,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43996942995355,35.56976854259585,-115.42667776948005,35.58057935340666&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 3 | 0.9523 | 35.5795, -115.43324 | [maps](https://www.google.com/maps/place/35.57950,-115.43324/@35.57950,-115.43324,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43988551887684,35.57409487795495,-115.42659314045052,35.58490568876576&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 4 | 0.9518 | 35.57523, -115.43774 | [maps](https://www.google.com/maps/place/35.57523,-115.43774/@35.57523,-115.43774,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.44438238159736,35.56982582815124,-115.43109071161837,35.58063663896205&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 5 | 0.9508 | 34.93532, -118.33193 | [maps](https://www.google.com/maps/place/34.93532,-118.33193/@34.93532,-118.33193,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-118.33852158374563,34.92991397873019,-118.32533443609316,34.940724789541&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 6 | 0.9496 | 35.57947, -115.43059 | [maps](https://www.google.com/maps/place/35.57947,-115.43059/@35.57947,-115.43059,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43723761158806,35.574060423653016,-115.42394523888002,35.584871234463826&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 7 | 0.9493 | 35.5759, -115.43331 | [maps](https://www.google.com/maps/place/35.57590,-115.43331/@35.57590,-115.43331,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43995544601587,35.570489598717174,-115.4266636658942,35.581300409527984&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 8 | 0.9484 | 35.58735, -115.42691 | [maps](https://www.google.com/maps/place/35.58735,-115.42691/@35.58735,-115.42691,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43355258328096,35.58194597703549,-115.42025890157764,35.5927567878463&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 9 | 0.948 | 35.59096, -115.42684 | [maps](https://www.google.com/maps/place/35.59096,-115.42684/@35.59096,-115.42684,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43348233957694,35.58555123833213,-115.42018805923347,35.59636204914294&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 10 | 0.948 | 35.57806, -115.43327 | [maps](https://www.google.com/maps/place/35.57806,-115.43327/@35.57806,-115.43327,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.43991349122265,35.5726527665336,-115.42662135213092,35.58346357734441&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind.
