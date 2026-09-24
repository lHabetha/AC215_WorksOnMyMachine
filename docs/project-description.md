# Earthgrep — what we want to build

Earthgrep is a search engine for the physical world. You open a map, click on a solar farm, and it shows you every place in the US that looks like one. You type "greenhouses in Spain built since 2020" and get polygons, a count per region and a confidence, in seconds. You can call the same thing from an API or from an AI agent through MCP. The name says what it is: grep, but over the ground instead of over text.

## What is given

The heavy lifting was done by Google. In July 2025 DeepMind released AlphaEarth Foundations, a model trained on the whole planet, and with it the Satellite Embedding dataset. For every 10 m by 10 m pixel of land on Earth and for every year from 2017 to 2025, the dataset holds 64 numbers. Those 64 numbers are not a colour. They are computed from a dozen optical bands, radar from Sentinel-1, elevation, climate and the way all of that changed over the year, and the model looked at a wide neighbourhood around each pixel when writing them. So the vector of a pixel in the corner of a container terminal already means "flat hard surface, metal objects that move around during the year, next to cranes and water". Two places that are physically alike get vectors that point in nearly the same direction, and the dot product of two vectors is a similarity score. That one property is the foundation of everything we do.

The data is public and CC-BY. It sits in Earth Engine and, since this year, as Cloud Optimized GeoTIFFs in a public bucket (gs://alphaearth_foundations), tiled by year and UTM zone, int8, with overview pyramids. The contiguous US is about 80 billion pixels per year, 3 TB compressed. We do not copy that; we read it once to build coarser layers and range-read the 10 m data on demand.

Labels are also given, in a sense. OpenStreetMap contains millions of tagged polygons for exactly the things we want to find: power=plant with plant:source=solar, landuse=quarry, landuse=greenhouse_horticulture, aeroway=aerodrome, industrial=port. We use those as training examples and as evaluation ground truth. For the US, the EIA publishes every power generator with coordinates and commissioning date, which is exact ground truth for change queries. Sentinel-2 true-colour imagery is free for showing a human what a cell looks like.

Some open work exists already: Google has a tutorial doing vector search over one US state at 1 km tiles in BigQuery, and there is a GitHub repo (yagays/alphaearth-embeddings) that does FAISS similarity search with a small web UI for a region of Japan. Click-a-place-find-similar is therefore table stakes, not our contribution.

## What is not given

The model weights are not public, so we cannot embed new imagery. The dataset is annual by construction; "what changed since 2019" works, "what changed last week" does not. Nobody serves a pre-built index over a whole country at usable resolution. There is no library of named, evaluated concepts; every user of the dataset today starts from a notebook. There is no way to ask in words. There is no published measurement of how well the embeddings find specific things in specific regions. There is no defined change query, no verification of results, no API and no MCP. All of that is the project.

## How it works, end to end

Ingest. A batch job reads the source COGs once per year of interest and writes two derived layers to our bucket: a 300 m layer (about 89 million vectors for the US, 5.7 GB) and a 100 m layer (800 million vectors, 51 GB). The 300 m layer lives in RAM on one VM and answers every query first by brute-force dot products, which takes well under a second with BLAS. The 100 m layer refines the shortlist, and the native 10 m data is range-read from Google's bucket only when a query needs exact outlines. All derived layers are versioned with DVC.

Labels. A second batch job takes the OSM extract for the US, filters by tag with osmium, and spatially joins polygons to our cells in DuckDB, so that for every concept we have a set of positive cells. EIA generator records are joined the same way.

Concepts. A concept is a logistic regression on the 64 numbers. We train it from a few hundred OSM positives and a few thousand random negatives, sampled across the whole country so it does not overfit one region; for concepts without an OSM tag, twenty clicks on the map do the same job. Training takes a millisecond. Applying a concept to the 300 m layer is one matrix-vector product; applying it to the 100 m layer streams 51 GB and takes a minute or two as a batch job, with the scores stored as int8. Concepts are versioned objects with their training set, their per-state evaluation and their threshold.

Objects. Neighbouring cells with high scores are grouped into blobs (connected components), and each blob becomes an object with an area, a centroid and a confidence. Users see "solar farm, 210 ha, Kern County", not pixels.

Change. The difference between a cell's vectors in two years is a change signal. A change query is "high concept score in 2025, low in 2019", evaluated against EIA commissioning dates to make sure we find construction rather than a dry summer.

Language. The user types a question. A planner (an LLM) maps it to OSM tags and a region, or names known examples if no tag exists, and the seeds it chose are shown to the user. A verifier (a vision model) looks at Sentinel-2 chips of the top 200 hits and drops the ones it rejects, with a reason. The LLM never touches the 800 million cells; it only plans and checks. We measure precision with and without it.

Serving. A FastAPI service, a MapLibre frontend with scores served as vector tiles, an MCP server so Claude or any agent can call it, everything in containers, CI on GitHub Actions, Cloud Run for the API and planner, one VM for the index, GKE for the final deployment.

One query, end to end: "solar farms in Texas built since 2020" becomes power=plant plus plant:source=solar; 300 OSM polygons across the US give positives, 3000 random cells give negatives, the probe trains; it scores the 2025 300 m layer for Texas, refines at 100 m, subtracts the 2019 score; the verifier checks the top 200 chips and drops a few reservoirs; the API returns GeoJSON with a count per county, and the count is compared with EIA's list. Every step is logged, which is what the course means by "show a record of an actual run".

## Scope for the semester

Contiguous US first; Europe only if the US is running by early November. Core: ingest and layers, OSM labels, concept training and scoring, objects, similarity search, change queries, the map, the API. Then: the planner, the verifier, the MCP server, per-state evaluation, comparison of area totals against official statistics. Stretch: saved concepts that rescore themselves when Google releases the next annual layer, and unsupervised clustering of the eight-year trajectories to discover types of change.

Concepts we expect to work: solar farms, wind farms, greenhouses, quarries and open-pit mines, container ports, airfields, logistics parks, refineries, golf courses. Concepts we have to test before promising: data centres (may be indistinguishable from warehouses), single wind turbines. The tool identifies sites from about half a hectare upwards; it never counts individual objects and never sees anything fresher than the latest annual layer.

## Why it fits AC215

The trained model is small and the system around it is large, which is what the guidelines say they prefer. Expensive computation happens in batch (the first pass over 3 TB, index builds, OSM processing), inference is cheap, and there is no GPU anywhere in the serving path. The baseline is fixed (nearest neighbours on raw Sentinel-2 band statistics), the evaluation is against independent ground truth (OSM, EIA, official statistics), and the failure modes are known and measurable. Cost for the semester is roughly $300 to $700 on GCP, within the course credits and our free trials.

## What could kill it, and how we find out this week

The concept we promise may not be linearly separable in 64 numbers at a usable precision. A probe trained in one region may collapse in another (an independent paper measured 95 percent accuracy in-region and about 30 percent transferred). Annual change may reflect weather rather than construction. OSM is incomplete, which makes our measured precision look worse than it is.

The tests, each under an hour: click Topaz Solar Farm in the Earth Engine code editor and see whether the other Central Valley solar farms light up at a dot product above 0.9; train a probe on OSM solar farms in California and evaluate it on Texas; sample embeddings for 20 data centres, 20 warehouses and 20 container terminals and check whether the groups separate; open one COG from the public bucket with rasterio and time a range read; compare the 2019-to-2025 vector shift of a solar farm commissioned in 2022 against a drought-affected field. If the first three pass, the rest is engineering.
