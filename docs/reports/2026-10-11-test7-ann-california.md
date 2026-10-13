# ANN benchmark: l80, 160 tiles, 123,007,522 valid cells

Machine: macOS-27.0.1-arm64-arm-64bit-Mach-O. Queries: 7 prototype, 6 seed, 100 random. Recall is per group; each k is its own search.

Exact search: p50 2375.2 ms, p95 2430.8 ms per query.

| factory | build s | index MB |
|---|---|---|
| `IVF16384_HNSW32,PQ16` | 875.39 | 2832 |
| `IVF16384_HNSW32,PQ32` | 1012.58 | 4709 |
| `IVF16384_HNSW32,SQ8` | 636.11 | 8463 |

| factory | nprobe | rerank | prototype r@100 | seed r@100 | random r@100 | prototype r@1000 | seed r@1000 | random r@1000 | p50/p95 ms k=100 | p50/p95 ms k=1000 |
|---|---|---|---|---|---|---|---|---|---|---|
| `IVF16384_HNSW32,PQ16` | 32 | 0 | 0.286 | 0.292 | 0.273 | 0.377 | 0.450 | 0.417 | 2.0 / 2.36 | 2.19 / 2.58 |
| `IVF16384_HNSW32,PQ16` | 64 | 0 | 0.289 | 0.292 | 0.273 | 0.387 | 0.450 | 0.415 | 3.68 / 4.23 | 3.62 / 4.17 |
| `IVF16384_HNSW32,PQ16` | 128 | 0 | 0.289 | 0.292 | 0.273 | 0.389 | 0.450 | 0.414 | 5.68 / 6.48 | 6.09 / 7.01 |
| `IVF16384_HNSW32,PQ16` | 256 | 0 | 0.289 | 0.292 | 0.273 | 0.390 | 0.450 | 0.414 | 10.97 / 12.57 | 11.46 / 12.89 |
| `IVF16384_HNSW32,PQ16` | 32 | 10 | 0.684 | 0.780 | 0.718 | 0.769 | 0.951 | 0.893 | 2.42 / 2.8 | 7.69 / 8.68 |
| `IVF16384_HNSW32,PQ16` | 64 | 10 | 0.719 | 0.780 | 0.716 | 0.846 | 0.950 | 0.893 | 3.81 / 4.3 | 9.2 / 10.17 |
| `IVF16384_HNSW32,PQ16` | 128 | 10 | 0.727 | 0.778 | 0.715 | 0.880 | 0.950 | 0.892 | 6.5 / 7.31 | 12.08 / 13.13 |
| `IVF16384_HNSW32,PQ16` | 256 | 10 | 0.736 | 0.778 | 0.714 | 0.895 | 0.950 | 0.892 | 11.8 / 13.32 | 17.5 / 19.61 |
| `IVF16384_HNSW32,PQ32` | 32 | 0 | 0.630 | 0.735 | 0.699 | 0.695 | 0.815 | 0.779 | 2.74 / 3.14 | 3.15 / 3.67 |
| `IVF16384_HNSW32,PQ32` | 64 | 0 | 0.663 | 0.735 | 0.700 | 0.743 | 0.815 | 0.783 | 5.0 / 5.8 | 5.48 / 6.26 |
| `IVF16384_HNSW32,PQ32` | 128 | 0 | 0.671 | 0.735 | 0.700 | 0.765 | 0.815 | 0.784 | 9.35 / 11.0 | 9.93 / 11.38 |
| `IVF16384_HNSW32,PQ32` | 256 | 0 | 0.679 | 0.735 | 0.700 | 0.774 | 0.815 | 0.784 | 18.57 / 21.04 | 18.91 / 21.54 |
| `IVF16384_HNSW32,PQ32` | 32 | 10 | 0.844 | 1.000 | 0.991 | 0.807 | 1.000 | 0.981 | 3.44 / 3.98 | 8.53 / 9.8 |
| `IVF16384_HNSW32,PQ32` | 64 | 10 | 0.940 | 1.000 | 0.996 | 0.912 | 1.000 | 0.995 | 5.72 / 6.54 | 11.09 / 12.1 |
| `IVF16384_HNSW32,PQ32` | 128 | 10 | 0.970 | 1.000 | 0.997 | 0.969 | 1.000 | 0.998 | 9.95 / 11.4 | 15.36 / 16.99 |
| `IVF16384_HNSW32,PQ32` | 256 | 10 | 0.997 | 1.000 | 0.997 | 0.996 | 1.000 | 0.999 | 19.1 / 21.48 | 24.16 / 26.73 |
| `IVF16384_HNSW32,SQ8` | 32 | 0 | 0.829 | 0.965 | 0.926 | 0.803 | 0.968 | 0.940 | 5.46 / 6.62 | 4.39 / 5.15 |
| `IVF16384_HNSW32,SQ8` | 64 | 0 | 0.917 | 0.965 | 0.930 | 0.904 | 0.968 | 0.948 | 7.78 / 9.67 | 7.11 / 8.19 |
| `IVF16384_HNSW32,SQ8` | 128 | 0 | 0.941 | 0.965 | 0.930 | 0.953 | 0.968 | 0.950 | 13.87 / 15.86 | 13.13 / 15.08 |
| `IVF16384_HNSW32,SQ8` | 256 | 0 | 0.963 | 0.965 | 0.930 | 0.971 | 0.968 | 0.950 | 24.74 / 27.89 | 24.94 / 28.65 |
| `IVF16384_HNSW32,SQ8` | 32 | 10 | 0.846 | 1.000 | 0.993 | 0.807 | 0.999 | 0.981 | 4.54 / 12.35 | 10.81 / 34.37 |
| `IVF16384_HNSW32,SQ8` | 64 | 10 | 0.941 | 1.000 | 0.999 | 0.912 | 1.000 | 0.996 | 7.32 / 8.36 | 12.76 / 15.65 |
| `IVF16384_HNSW32,SQ8` | 128 | 10 | 0.971 | 1.000 | 1.000 | 0.969 | 1.000 | 0.999 | 14.27 / 16.06 | 20.14 / 23.58 |
| `IVF16384_HNSW32,SQ8` | 256 | 10 | 1.000 | 1.000 | 1.000 | 0.996 | 1.000 | 1.000 | 26.11 / 30.65 | 32.07 / 36.24 |

Top 10 cells for the all-seed prototype (exact):

| rank | score | lat, lon | map | chip |
|---|---|---|---|---|
| 1 | 0.8874 | 35.52863, -114.24503 | [maps](https://www.google.com/maps/place/35.52863,-114.24503/@35.52863,-114.24503,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-114.25166747263064,35.52322294429567,-114.23838352668027,35.53403375510648&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 2 | 0.8849 | 34.83449, -114.49052 | [maps](https://www.google.com/maps/place/34.83449,-114.49052/@34.83449,-114.49052,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-114.49710611721267,34.8290795952397,-114.4839351406473,34.83989040605051&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 3 | 0.8819 | 35.5691, -114.12538 | [maps](https://www.google.com/maps/place/35.56910,-114.12538/@35.56910,-114.12538,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-114.13202943148379,35.563690646305346,-114.11873877937465,35.574501457116156&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 4 | 0.8813 | 36.85982, -115.01535 | [maps](https://www.google.com/maps/place/36.85982,-115.01535/@36.85982,-115.01535,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-115.0221059776598,36.85441094357765,-115.00859424699735,36.86522175438846&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 5 | 0.8811 | 35.52768, -114.71699 | [maps](https://www.google.com/maps/place/35.52768,-114.71699/@35.52768,-114.71699,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-114.72363349578725,35.522269679813505,-114.71034970764691,35.533080490624315&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 6 | 0.8796 | 35.56908, -114.1245 | [maps](https://www.google.com/maps/place/35.56908,-114.12450/@35.56908,-114.12450,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-114.13114769191955,35.56366960063424,-114.11785704330151,35.57448041144505&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 7 | 0.8772 | 35.7671, -116.4057 | [maps](https://www.google.com/maps/place/35.76710,-116.40570/@35.76710,-116.40570,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-116.41236405396032,35.7616965208134,-116.39904039519129,35.77250733162421&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 8 | 0.8758 | 35.64294, -114.04854 | [maps](https://www.google.com/maps/place/35.64294,-114.04854/@35.64294,-114.04854,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-114.05519398543117,35.63753861708974,-114.04189106092153,35.64834942790055&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 9 | 0.8758 | 35.53343, -114.23428 | [maps](https://www.google.com/maps/place/35.53343,-114.23428/@35.53343,-114.23428,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-114.24091809201357,35.52802413535722,-114.22763335112776,35.53883494616803&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |
| 10 | 0.8757 | 36.92835, -114.66062 | [maps](https://www.google.com/maps/place/36.92835,-114.66062/@36.92835,-114.66062,3000m/data=!3m1!1e3) | [chip](https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/export?bbox=-114.66738455754961,36.92293983024144,-114.65386069019931,36.93375064105225&bboxSR=4326&imageSR=4326&size=400,400&format=png&f=image) |

The AlphaEarth Foundations Satellite Embedding dataset is produced by Google and Google DeepMind.
