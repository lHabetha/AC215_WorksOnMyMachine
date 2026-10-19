"""The study pipeline (10 m vs 20 m vs 40 m, converged index): steps in priority order, resumable (c10.driver).

    python -m c10.studydriver

Order: inputs -> the subset at 10 / 20 / 40 m -> seeds and query vectors -> exact passes (40, 20, 10 m) -> E1 + E2
-> E3 (10 m k = 65,536; 40 m k = 16,384) -> E4 (k = 131,072) -> E3 with it -> E5 -> E6 -> E7. Results in
C10_BUCKET (the cluster10m prefix + /study); earlier v1/v2 results are only read.
"""

from c10.common import DATA
from c10.driver import Step, execute, py


def steps() -> list[Step]:
    r = DATA / "results"

    def fetch(*rels: str) -> dict:
        return {rel: DATA / rel for rel in rels}

    seeds_files = ("seeds/queries.json", "seeds/groups.json", "seeds/q-l10.npy", "seeds/q-l20.npy", "seeds/q-l40.npy",
                   "osm/objects.parquet")
    out = [
        Step("inputs", 30, py("c10.studyinputs"), [], local=[DATA / "subset.json", DATA / "osm" / "classes.parquet"]),
        Step("l10", 120, py("c10.reingest"), ["inputs"], local=[DATA / "reingest.json"]),
        Step("l20", 120, py("c10.studylayers", "--level", "20"), ["inputs"], local=[DATA / "layer-l20.json"]),
        Step("l40", 60, py("c10.studylayers", "--level", "40"), ["inputs"], local=[DATA / "layer-l40.json"]),
        Step("seeds", 120, py("c10.studyseeds"), ["l10", "l20", "l40"], local=[DATA / f for f in seeds_files],
             fetchable=fetch(*seeds_files)),
    ]
    for lv, mins in ((40, 60), (20, 120), (10, 300)):
        files = (f"exact/l{lv}.npz", f"exact/l{lv}.json")
        out.append(Step(f"exact_l{lv}", mins, py("c10.studyexact", "--level", str(lv), "--workers", "64"), ["seeds", f"l{lv}"],
                        local=[DATA / f for f in files], fetchable=fetch(*files)))
    for lv, mins in ((40, 30), (20, 60), (10, 180)):
        files = (f"exact/l{lv}-test.npz", f"exact/l{lv}-test.json")
        out.append(Step(f"exact_l{lv}_test", mins, py("c10.studyexact", "--level", str(lv), "--workers", "64",
                                                      "--test-only"), ["seeds", f"l{lv}"],
                        local=[DATA / f for f in files], fetchable=fetch(*files)))
    ev = ("results/e1.csv", "results/e2.csv", "results/e1-found.json")
    tests = ["exact_l10_test", "exact_l20_test", "exact_l40_test"]
    out += [
        Step("eval", 240, py("c10.studyeval"), ["exact_l10", "exact_l20", "exact_l40", *tests], local=[DATA / f for f in ev],
             fetchable=fetch(*ev)),
        Step("e3_k65536", 240, py("c10.studye3", "--index", "k65536"), ["exact_l10", "exact_l10_test"], local=[r / "e3-k65536.csv"],
             fetchable=fetch("results/e3-k65536.csv")),
        Step("e3_l40k16384", 120, py("c10.studye3", "--index", "l40k16384"), ["exact_l40", "exact_l40_test"],
             local=[r / "e3-l40k16384.csv"], fetchable=fetch("results/e3-l40k16384.csv"), blas=64),
        Step("e4", 720, py("c10.studyidx", "--label", "k131072"), ["l10"],
             local=[r / "index-k131072.json", DATA / "idx" / "k131072" / "eval.json"],
             fetchable=fetch("results/index-k131072.json")),
        Step("e3_k131072", 240, py("c10.studye3", "--index", "k131072"), ["exact_l10", "exact_l10_test", "e4"],
             local=[r / "e3-k131072.csv"], fetchable=fetch("results/e3-k131072.csv")),
        Step("e5", 60, py("c10.studye5"), [], local=[r / "e5.json"], fetchable=fetch("results/e5.json")),
        Step("e6", 180, py("c10.studye6"), ["exact_l10", "exact_l40"], local=[r / "e6.csv"],
             fetchable=fetch("results/e6.csv", "results/e6-examples.json")),
        Step("e7", 600, py("c10.studyidx", "--label", "k65536-sub25000000"), ["l10"],
             local=[r / "index-k65536-sub25000000.json"], fetchable=fetch("results/index-k65536-sub25000000.json")),
    ]
    return out


if __name__ == "__main__":
    execute(steps())
