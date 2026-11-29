# Change detectors without a vision LLM

These scripts look for changes between the spring 2023 and spring 2025 photos of a parcel. They are the alternatives
to the vision model in `../vlm.py`. All of them read the same views (`../export_views.py` without `--px`) and write
one JSON line per view. `common.py` describes the format.

| Method | Script | Idea | Finds |
|---|---|---|---|
| M | `m_record.py` | No photo. MassGIS redrew some outlines from the 2025 photo. | buildings |
| A | `a_classic.py` | Colour, NDVI and brightness differences. Pixels that are in shadow in one flight count less. Rules name the kind. | most kinds |
| B | `b_seg.py`, `b_change.py` | A U-Net learns buildings from MassGIS outlines. Buildings of both years are compared as objects, after a local shift for roof lean. | new building, addition, outbuilding, demolition, with areas |
| D | `d_pool.py` | A U-Net for open and covered pools, trained on weak labels and drawn pools. **It failed, see below.** | pool |
| E | `e_pair.py` | One U-Net sees both photos. It learns from real pairs, pasted objects and dev labels. | all kinds except demolition, dock and other (its demolition output never fired) |
| fused | `fuse.py` | A logistic model on the candidates of M, A, B and E, fitted on `dev` labels. | what its inputs find |
| C0, C | `c_deep.py` | Frozen DINOv2 features. Tested only on the drawn views. **Never run on the real photos, so it has no result.** | |

No script reads the files of the vision model. Test labels are read only by `evaluate.py test`.

## Run it

```sh
uv venv -p 3.12 ~/earthgrep-work/ml-venv/.venv
VIRTUAL_ENV=~/earthgrep-work/ml-venv/.venv uv pip install torch torchvision timm transformers \
  opencv-python-headless numpy scipy pandas geopandas pyarrow shapely scikit-learn \
  segmentation-models-pytorch safetensors

./run_models.sh                      # trains and runs M, A, B, D and E (E needs dev labels)
./run_eval.sh                        # labels/final.jsonl: fits and freezes on dev, then reports test ONCE
DEV_ONLY=1 ./run_eval.sh <labels>    # dev only
python look.py out/b.jsonl s.jpg --kind addition --mode top    # contact sheet
python time_cpu.py 20                # seconds per view on one CPU thread
```

To check the code without the photos, run `tiny.py`. It draws 12 small views. Set `MA_VIEWS` and `MA_WORK` to
temporary folders first. The drawn views test the code paths and say nothing about quality.

Weights go to `$MA_WORK/weights` (default `~/earthgrep-work/ml-work/weights`). They are not in git.

## Final results (29 Nov 2026)

With the final labels, the test half was reported once. The tables are in `results/final/`: `results_dev.md` and
`results_test.md`. They count views, so they differ a little from the property numbers in
[`../EVALUATION.md`](../EVALUATION.md). On test, fused has an AP of 61 (51 to 71) for any change and E has 43 (31 to 56).
Fused keeps 32 % of the changed views at 10 % kept and 74 % at 30 %. The section below is the earlier one and is kept
for its details.

## Results on dev (preliminary labels, 29 Nov 2026)

The full tables are in `results/prelim_dev/results_dev.md` and `.json`. CPU times are in `results/timing.json`. Test
has not been run. Dev has 362 views: 83 with a change, 209 without and 70 unclear (left out). The numbers are percent,
weighted to the random frame. In brackets: 90 % bootstrap intervals. About 15 % of the weighted views hold a change,
so a random ranking has an average precision (AP) of about 15.

| Method | AP, any change | AP building | AP pool | AP deck | Recall at 5 / 10 / 20 / 30 % kept |
|---|---|---|---|---|---|
| M | 25 (20 to 31) | 25 | - | - | 16 / 21 / 28 / 34 |
| A | 35 (28 to 46) | 24 | 1 | 5 | 15 / 30 / 40 / 49 |
| B | 26 (20 to 33) | 32 | - | - | 12 / 19 / 26 / 39 |
| D | 14 (11 to 18) | - | 2 | - | 1 / 7 / 18 / 28 |
| E | 34 (25 to 48) | 24 | 27 (8 to 52) | 9 | 15 / 32 / 49 / 52 |
| fused | **47 (39 to 57)** | **47 (33 to 64)** | 24 (4 to 48) | 9 | **23 / 34 / 46 / 55** |

- **Best at what:** fused has the highest AP for any change and for buildings. B is best for new buildings (AP 75, but
  only 8 views). E has the highest AP for pools, solar, and deck or paving. No method finds decks alone well. Most of
  these intervals overlap, so most differences between methods are not certain.
- **Prefilter:** no. Fused keeps 34 (26 to 45) percent of the changed views at 10 % kept, 55 (45 to 69) at 30 % and
  86 (76 to 96) at 70 %. A batch runner for all of Barnstable was not finished for this reason (the limit was 60 % at
  10 %). An untested draft is in git at f6de2aa.
- **Sizes:** B's area has a median error of 33 % and is too small (median ratio 0.81, 24 objects). E's error is 46 %
  (ratio 0.54). M's is 21 % (8 to 129, 16 objects). None is good enough to measure sizes alone.
- **D failed:** it gave the 12 real dev pools almost no probability. Most of them have dark covers that do not look
  like the drawn ones, and the open-water rule found seeds in only 15 views. Round 2 was not trained.

### Why these numbers are likely a little too good

- Dev is not a clean test. B's outline rule was added after looking at its results and dev scores. E was designed
  after looking at all 12 dev pools and at some dev solar panels. Precision and recall use thresholds chosen on dev.
- The networks and the fusion never score a view with a model that was trained on its label (cross-fitting). They
  do see test pictures without labels: unlabelled pairs count as "no change" in E.
- E's weights learned from the preliminary dev labels. `run_eval.sh` does not train E again on the final ones.
- The enriched part of the preliminary labels has one labeller. All labels come from Claude models, not from people.
- Training B and E reads all the MassGIS outlines, also those drawn from the 2025 photo. M uses their dates directly.
- Many kinds have few views (12 pools, 8 new buildings, 6 demolitions). Those numbers can move a lot.

### Time

The CPU time was measured on one thread of this Mac, on 12 views, while the Mac was busy. The server estimate is
seconds x 2 / 64. The factor 2 for a server vCPU is an assumption, and reading photos from storage is not included.

| | Seconds per view (1 thread) | 27,000 parcels | 161,000 parcels |
|---|---|---|---|
| A | 0.13 | 2 min | 11 min |
| B | 0.30 | 4 min | 26 min |
| D | 0.30 | 4 min | 25 min |
| E | 0.12 | 2 min | 10 min |
| fused (M, A, B, E) | 0.56 | 8 min | 47 min |

On the Mac's GPU, the networks alone take 0.042 s (B), 0.044 s (D) and 0.017 s (E) per view.

## Licences

| What | Where | Licence | Paid product |
|---|---|---|---|
| ResNet-34 `resnet34.a1_in1k` (start weights for B, and through B for D and E) | `huggingface.co/timm/resnet34.a1_in1k`, saved as `resnet34_a1.safetensors` | Apache-2.0 | allowed by the weight licence. The weights were trained on ImageNet-1k, whose own terms are for research. Legal should look at this before a paid launch. |
| DINOv2 ViT-S/14 (C, no result) | `huggingface.co/facebook/dinov2-small`, saved in `dinov2-small/` | Apache-2.0 | yes |
| segmentation_models.pytorch, PyTorch, transformers, scikit-learn, OpenCV | pip | MIT, BSD, Apache-2.0 | yes |
| MassGIS outlines and photos (training data of B, D and E) | MassGIS | public, with attribution | yes, with the attribution in CONTRACT.md |

OWLv2, Grounding DINO, SAM 2 and DINOv3 were not downloaded or measured. The connection was too slow during the run.
