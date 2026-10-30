"""P52 offline policy evals: every case passes on the scripted model, and a wrong expectation is reported."""

import json
from pathlib import Path

import pytest

from earthgrep.agent_schemas import FinalKind
from earthgrep_agents.v2.evals import policy
from earthgrep_agents.v2.evals.policy import CASES, Case, Turn, run_case
from earthgrep_agents.v2.evals.rules import Expect


@pytest.mark.parametrize("case", CASES, ids=[c.name for c in CASES])
async def test_case_passes(case: Case) -> None:
    res = await run_case(case)
    assert len(res) == len(case.turns)
    assert [x.failures for x in res] == [[] for _ in res]
    assert all(x.cost_usd > 0 for x in res)  # every turn booked in the ledger


async def test_wrong_expectation_fails() -> None:
    case = Case("wrong", (Turn("solar farms in Kenya", Expect(kind=FinalKind.results), ("2019",)),), searches=3)
    (res,) = await run_case(case)
    joined = " | ".join(res.failures)
    for want in ["final kind", "lacks '2019'", "3"]:
        assert want in joined


def test_main(tmp_path: Path) -> None:
    out = tmp_path / "evals.json"
    assert policy.main(["--case", "plain_reply_no_tools", "--out", str(out)]) == 0
    assert json.loads(out.read_text())["turns"][0]["kind"] == "reply"
