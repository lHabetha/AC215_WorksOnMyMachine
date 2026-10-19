"""v2 pipeline: converged k-means (c10.train2) and everything downstream, the OSM 10 m vs 40 m check, the report.

    python -m c10.driver2

Order: inputs from v1 -> re-read the subset -> k = 65,536 (train, assign, layout, recall) -> OSM 10 m vs 40 m ->
k = 131,072 chain -> k = 65,536 on the 25M sub-sample chain. Same mechanics as c10.driver (resumable, uploads,
retries); results in C10_BUCKET (= the v1 prefix + /v2), the v1 results are only read.
"""

from c10.common import DATA
from c10.driver import SEEDS, Step, execute, py


def steps2() -> list[Step]:
    exact = DATA / "exact-v1" / "exact.npz"

    def chain(label: str, k: str, extra: list[str], minutes: int) -> list[Step]:
        out = DATA / f"train-{label}"
        cents = out / f"centroids-k{k}.npy"
        init = DATA / "v1" / f"train-{label}" / f"centroids-k{k}.npy"
        lay = DATA / "work" / f"layout-{label}"
        return [
            Step(f"train_{label}", minutes, py("c10.train2", "--k", k, "--init", str(init), "--out", str(out), *extra),
                 ["inputs"], local=[out / "train.json", cents],
                 fetchable={f"train-{label}/centroids-k{k}.npy": cents, f"train-{label}/train.json": out / "train.json"},
                 uploads={f"train-{label}": out}, blas=64),
            Step(f"assign_{label}", 720, py("c10.assign", "--label", label, "--centroids", str(cents)),
                 [f"train_{label}", "subset"], local=[DATA / "work" / f"assign-{label}" / "assign.json"], blas=64),
            Step(f"layout_{label}", 300, py("c10.layout", "--label", label), [f"assign_{label}"],
                 local=[lay / "layout.json"], uploads={f"layout-{label}/layout.json": lay / "layout.json"}),
            Step(f"eval_{label}", 240,
                 py("c10.evalivf", "--label", label, "--centroids", str(cents), "--exact", str(exact)),
                 [f"layout_{label}", "inputs"]),
        ]

    inputs = Step("inputs", 60, py("c10.fetchv1"), [],
                  local=[DATA / "sample" / "sample-int8.npy", DATA / "subset.json", exact])
    return [
        inputs,
        Step("subset", 240, py("c10.reingest"), ["inputs"], local=[DATA / "reingest.json"],
             uploads={"reingest.json": DATA / "reingest.json"}),
        *chain("k65536", "65536", [], 180),
        Step("osm", 240, py("c10.osmcompare", "--seeds", str(SEEDS)), ["subset"]),
        *chain("k131072", "131072", [], 240),
        *chain("k65536-sub25000000", "65536", ["--sub", str(DATA / "sample" / "sub-25000000.npy")], 120),
    ]


if __name__ == "__main__":
    execute(steps2())
