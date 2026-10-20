# probes

**Status: stub, not used in MS2.** The MS2 agent averages seed vectors instead of training probes. Real probe code is in open PR #9 (Anthony); probes retrained on the agent's image checks are on the roadmap after MS2.

**Milestone:** MS3

Logistic-regression concept probes on the 64-d vectors (CONTEXT §5.5): train, evaluate, version.

## Inputs and outputs

In: layers + labels. Out: `data/concepts/{concept}/{version}/probe.json` with weights, threshold, metrics, data manifest.

## Run

```bash
uv run python -m earthgrep_probes train --concept solar_farm
docker compose run --rm probes train --concept solar_farm   # if in compose, else: docker build -f src/probes/Dockerfile -t earthgrep-probes .
```

## Status

CLI skeleton. W&B logging and a Vertex AI pipeline are MS3 requirements.

## Open

Hard-negative sampling per concept. See `docs/decisions.md`.
