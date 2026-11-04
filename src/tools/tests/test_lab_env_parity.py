"""The agent lab (infra/aws/lab/vm/deploy-lab.sh) must give its containers every setting the dev/app stacks get from
infra/aws/app/vm/deploy-stack.sh, above all the imagery ones (NAIP index, orthophoto keys, OSM), so a lab tests the
same imagery and tools as dev. A new setting in deploy-stack.sh fails here until the lab writes it too."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# Data-box and stack plumbing the lab replaces with its own Postgres/Redis, and the shared fallback Anthropic key
# (the lab runs on its owner's own key only).
NOT_IN_LAB = {"EG_STACK", "EG_DATA_HOST", "EG_DB_NAME", "EG_DB_USER", "EG_REDIS_DB", "ANTHROPIC_API_KEY_FALLBACK"}


def _names(path: Path) -> set[str]:
    return set(re.findall(r"^\s*(?:\[[^]]*\]\s*\|\|\s*)?q ([A-Z][A-Z0-9_]*) ", path.read_text(), re.M))


def test_lab_writes_every_setting_dev_gets():
    stack = _names(ROOT / "infra/aws/app/vm/deploy-stack.sh")
    lab = _names(ROOT / "infra/aws/lab/vm/deploy-lab.sh")
    assert {"EARTHGREP_TOOLS_NAIP_INDEX_PATH", "DATAFORSYNINGEN_TOKEN", "EARTHGREP_OSM_DSN"} <= stack  # parser sanity
    assert stack - NOT_IN_LAB - lab == set()


def test_lab_syncs_the_naip_index_like_dev():
    lab = (ROOT / "infra/aws/lab/vm/deploy-lab.sh").read_text()
    assert "imagery/naip-index/" in lab
    assert "aws s3 sync" in lab
