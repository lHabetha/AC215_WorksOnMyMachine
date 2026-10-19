# index

**Milestone:** MS2 brute force, MS3 ANN

kNN over one level held in RAM. A build job creates the ANN index; the service answers `/knn`. Also serves the optional exact coarse pass.

## Inputs and outputs

In: `data/layers/{year}/l{ann}/`. Out: `data/index/{year}/l{ann}/` (build); `POST /knn` → cell ids + scores (service).

## Run

```bash
uv run uvicorn earthgrep_index.app:app --reload --port 9100
# or as part of the stack: make up
uv run python -m earthgrep_index build --year 2024 --level 80
```

## Status

Service with `/health`; `/knn` returns 501. MS2: exact brute force (int8 → float32 chunks, matmul). MS3: ANN.

## Open

ANN library and tier level (D3). See `docs/decisions.md`.
