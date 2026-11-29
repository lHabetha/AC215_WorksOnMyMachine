# Change detectors without a vision LLM

These scripts look for changes between the spring 2023 and spring 2025 photos of a parcel. They are the alternatives
to the vision model in `../vlm.py`. All of them read the same views (`../export_views.py` without `--px`) and write
one JSON line per view. `common.py` describes the format.

| Method | Script | Idea | Finds |
|---|---|---|---|
| M | `m_record.py` | No photo. MassGIS redrew some outlines from the 2025 photo. | buildings |
| A | `a_classic.py` | Colour, NDVI and brightness differences. Pixels that are in shadow in one flight count less. Rules name the kind. | most kinds |
| B | `b_seg.py`, `b_change.py` | A U-Net learns buildings from MassGIS outlines. Buildings of both years are compared as objects, after a local shift for roof lean. | new building, addition, outbuilding, demolition, with areas |
| C0, C | `c_deep.py` | Frozen DINOv2 features, compared with a search over neighbouring patches. C0 has no training. C has a small head trained on synthetic changes (`synth.py`). | C0: any change. C: most kinds |
| D | `d_pool.py` | A U-Net for open and covered pools, trained on weak labels and drawn pools, run on both years. | pool |
| *-cal, fused, fused+M | `fuse.py` | A logistic model on the candidates, fitted on `dev` labels. | what its inputs find |

No script reads the files of the vision model. Test labels are read only by `evaluate.py test`.

## Run it

```sh
uv venv -p 3.12 ~/earthgrep-work/ml-venv/.venv
VIRTUAL_ENV=~/earthgrep-work/ml-venv/.venv uv pip install torch torchvision timm transformers \
  opencv-python-headless numpy scipy pandas geopandas pyarrow shapely scikit-learn \
  segmentation-models-pytorch safetensors

./run_models.sh                      # trains and runs every method (no labels needed)
./run_eval.sh [labels.jsonl]         # fits on dev, freezes the thresholds, then reports test once
DEV_ONLY=1 ./run_eval.sh             # the same without touching test
python look.py out/b.jsonl s.jpg --kind addition --mode top    # contact sheet
python time_cpu.py 20                # seconds per view on one CPU thread
```

To check the code without the photos, run `tiny.py`. It draws 12 small views. Set `MA_VIEWS` and `MA_WORK` to
temporary folders first. The drawn views test the code paths and say nothing about quality.

Weights go to `$MA_WORK/weights` (default `~/earthgrep-work/ml-work/weights`). They are not in git.

## Licences

| What | Where | Licence | Paid product |
|---|---|---|---|
| ResNet-34 `resnet34.a1_in1k` (start weights for B and D) | `huggingface.co/timm/resnet34.a1_in1k`, saved as `resnet34_a1.safetensors` | Apache-2.0 | allowed by the weight licence. The weights were trained on ImageNet-1k, whose own terms are for research. Legal should look at this before a paid launch. |
| DINOv2 ViT-S/14 (C) | `huggingface.co/facebook/dinov2-small`, saved in `dinov2-small/` | Apache-2.0 | yes |
| segmentation_models.pytorch, PyTorch, transformers, scikit-learn, OpenCV | pip | MIT, BSD, Apache-2.0 | yes |
| MassGIS outlines and photos (training data of B and D) | MassGIS | public, with attribution | yes, with the attribution in CONTRACT.md |

OWLv2, Grounding DINO, SAM 2 and DINOv3 were not downloaded or measured. The connection was too slow during the run.
