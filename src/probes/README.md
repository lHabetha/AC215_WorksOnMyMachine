# probes

**Status: research code (feasibility tests 9–13), not used in MS2.** The MS2 agent averages seed vectors instead of training probes; probes retrained on the agent's image checks are on the roadmap after MS2.

**Milestone:** MS3

A concept probe is a small model on per-cell features plus a decision threshold, stored as `data/concepts/{concept}/{version}/probe.json` (`earthgrep.concepts.Probe`) and applied with numpy only.
- **Features** (`earthgrep.features`, D17): `l80` (the cell's 64 AEF numbers), `l320` (the surrounding coarse cell), `n3` (3×3 neighbourhood mean), `l40sd` (texture of the four 40 m children).
- **Models:** a one-hidden-layer MLP (default; best in feasibility test 11) or logistic, on standardised features. Results vary by up to ±0.1 P@100 between seeds (`--seed`), so compare configurations over several seeds, and use a seed ensemble (`ensemble --probes ...`: mean of the logits, threshold re-chosen on the validation states; best in test 11).

## How a probe is trained (`docs/decisions.md` D16)

1. **Labels.** Registry footprints (solar_farm ← USPVDB, from `labels`). States are split into train / validation / test; the defaults are test TX, NC, CO and validation GA, NM.
2. **Positives.** Cells inside footprints of sites operating before the layer year, eroded by half a cell; at most 50 cells per site.
3. **Random negatives.** Uniform valid cells in training states, at least 500 m from any registry footprint.
4. **Round 1.** Fit; C is chosen by cross-validation grouped by state (average precision).
5. **Hard negatives.** The round-1 model's highest-scoring cells outside the exclusion zone, at most 100 per tile.
6. **Round 2.** Refit with the hard negatives added.
7. **Threshold.** On the validation states, with the object-level evaluation protocol: the lowest peak score (logit, D18) at which object precision is still ≥ 0.8; stored as an unrounded probability.

## Run

```bash
uv run python -m earthgrep_labels registry --name uspvdb      # once
uv run python -m earthgrep_probes train --concept solar_farm [--features l80 l320 n3] [--model mlp|logistic] [--seed N]
uv run python -m earthgrep_eval registry --concept solar_farm --probe solar_farm --states TX NC CO
```

## Open

- W&B run logging and a Vertex AI pipeline (MS3 requirements).
- Concepts without a registry (positives from OSM via `labels seeds`).
- Unregistered real panels can be drawn as negatives (label noise); OSM solar tags could exclude them.
