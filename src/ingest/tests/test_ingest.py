from pathlib import Path

import numpy as np
import pytest

from earthgrep.layers import TileMeta, is_complete, list_tiles, write_tile
from earthgrep_ingest import run
from earthgrep_ingest.__main__ import parse_args

JOBS = [run.TileJob("t0", "10N", "u0"), run.TileJob("t1", "11N", "u1"), run.TileJob("bad", "11N", "u2")]


def _fake_ingest_tile(job: run.TileJob, year: int, level_m: int, layer_dir: Path) -> TileMeta:
    if job.tile_id == "bad":
        raise OSError("simulated read failure")
    tf = (float(level_m), 0.0, 600_160.0, 0.0, float(level_m), 3_920_000.0)
    meta = TileMeta(job.tile_id, year, level_m, 32610, job.zone, tf, 2, 2, 4, job.url)
    write_tile(layer_dir, meta, np.zeros((2, 2, 64), np.int8))
    return meta


def test_ingest_counts_failures_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setattr(run, "ingest_tile", _fake_ingest_tile)
    layer_dir_for = lambda year, lv: tmp_path / str(year) / f"l{lv}"  # noqa: E731
    stats = run.ingest(JOBS, 2024, [320, 80], layer_dir_for, workers=2)
    assert stats == {"tiles": 3, "todo": 6, "done": 4, "failed": 2, "skipped": 0}
    assert is_complete(tmp_path / "2024/l80", "10N", "t0")
    assert not is_complete(tmp_path / "2024/l80", "11N", "bad")
    again = run.ingest(JOBS, 2024, [320, 80], layer_dir_for, workers=2)
    assert again["todo"] == 2  # only the failed tile is retried
    assert again["skipped"] == 4
    assert [t.tile_id for t in list_tiles(tmp_path / "2024/l320")] == ["t0", "t1"]


def test_cli_defaults_and_choices():
    args = parse_args([])
    assert args.region == "conus"
    assert args.levels == [320, 80]
    with pytest.raises(SystemExit):
        parse_args(["--region", "atlantis"])
    with pytest.raises(SystemExit):
        parse_args(["--region", "topaz", "--bbox", "0", "0", "1", "1"])


@pytest.mark.network
def test_ingest_one_real_tile_at_l320(tmp_path):
    from earthgrep.config import Settings
    from earthgrep.regions import REGIONS

    jobs = run.select_tiles(Settings(_env_file=None).cache_dir, 2024, REGIONS["topaz"])
    meta = run.ingest_tile(jobs[0], 2024, 320, tmp_path)
    assert (meta.height, meta.width) == (256, 256)
    assert meta.epsg in (32610, 32611)
    assert len(meta.cell_ids()) == 256 * 256


def _failing_reader(fail_times: int):
    calls = []

    def read(url: str, level_m: int):
        calls.append(url)
        if len(calls) <= fail_times:
            raise run.RasterioIOError(f"simulated HTTP 503 #{len(calls)}")
        return "layer"

    return read, calls


def test_read_retry_logs_and_gives_up(monkeypatch, capsys):
    read, calls = _failing_reader(fail_times=99)
    monkeypatch.setattr(run, "read_level", read)
    sleeps = []
    monkeypatch.setattr(run.time, "sleep", sleeps.append)
    with pytest.raises(run.RasterioIOError, match="#4"):
        run.read_level_retrying("u", 40, tries=4)
    assert len(calls) == 4
    assert sleeps == [5, 10, 15]
    retries = [line for line in capsys.readouterr().err.splitlines() if '"read retry"' in line]
    assert len(retries) == 3


def test_read_retry_recovers(monkeypatch):
    read, calls = _failing_reader(fail_times=2)
    monkeypatch.setattr(run, "read_level", read)
    monkeypatch.setattr(run.time, "sleep", lambda s: None)
    assert run.read_level_retrying("u", 40, tries=4) == "layer"
    assert len(calls) == 3


def test_cli_conus_land_and_source():
    args = parse_args(["--region", "conus-land", "--source", "gcs", "--levels", "40", "320"])
    assert (args.region, args.source, args.levels) == ("conus-land", "gcs", [40, 320])
    assert parse_args([]).source == "sourcecoop"
    with pytest.raises(SystemExit):
        parse_args(["--source", "ftp"])
