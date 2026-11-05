"""The v2 rule checks (P40b/P52) against the P06 fixtures, and that each rule catches its breach."""

import copy
import json
import uuid
from pathlib import Path

import pytest

from earthgrep.agent_schemas import FinalKind, Tier
from earthgrep_agents.v2.evals.rules import Expect, check_chat, check_events, check_ledger, claimed_files

FIX = Path(__file__).parents[3] / "src" / "frontend" / "src" / "mocks" / "fixtures" / "v2"


def load(name: str) -> dict:
    return json.loads((FIX / f"{name}.json").read_text())


@pytest.mark.parametrize("name", ["golf-ma", "refined", "cant-answer", "question", "places-500"])
def test_fixtures_pass(name: str) -> None:
    assert check_events(load(name)) == []


def test_golf_expectations() -> None:
    exp = Expect(
        kind=FinalKind.results,
        tools=("set_scope", "find_examples", "search", "check", "search", "check", "show"),
        round_types=("initial", "refine"),
        polygon=False,
        shown_min=1,
        tiers=frozenset({Tier.sure_yes}),
    )
    assert check_events(load("golf-ma"), exp) == []
    bad = check_events(load("golf-ma"), Expect(kind=FinalKind.question, polygon=True, round_types=("initial",)))
    assert len(bad) == 3


def _ev(job: dict, t: str) -> list[dict]:
    return [e for e in job["events"] if e["type"] == t]


def test_breaches_are_caught() -> None:
    job = load("golf-ma")
    rnd = _ev(job, "round")[-1]["data"]
    show = _ev(job, "show")[-1]["data"]
    # a sure_no shown under the default filter
    rnd["results"][0]["tier"] = "sure_no"
    show["place_ids"][0] = rnd["results"][0]["place_id"]
    # wrong year, a check score that does not match its label, too many shown
    rnd["year"] = 2019
    _ev(job, "check_result")[0]["data"]["score"] = 0.3
    show["place_ids"] = show["place_ids"] + [str(uuid.uuid4())] * 300
    _ev(job, "final")[0]["data"]["scope_line"] = "Massachusetts"
    _ev(job, "final")[0]["data"]["changed"] = None
    bad = " | ".join(check_events(job))
    for want in [
        "shows tiers",
        "differ from its scope",
        "does not match label",
        "> 250",
        "not in round",
        "scope line",
        "changed",
    ]:
        assert want in bad


def test_spend_after_not_possible() -> None:
    job = load("golf-ma")
    scope = _ev(job, "scope")[0]
    scope["data"]["scope"]["search_possible"] = False
    assert any("after search_possible=false" in b for b in check_events(job))
    job2 = load("golf-ma")
    _ev(job2, "final")[0]["data"]["kind"] = "cant_answer"
    assert any("can't-answer turn ran a search" in b for b in check_events(job2))


def test_final_and_status() -> None:
    job = load("question")
    job["status"] = "failed"
    job["events"] = [e for e in job["events"] if e["type"] != "final"]
    bad = check_events(job)
    assert any("status" in b for b in bad)
    assert any("0 final events" in b for b in bad)
    job = load("golf-ma")
    job["events"].append({"seq": 10_000, "type": "tool_start", "at": "", "data": {"tool": "show"}})
    assert any("last event" in b for b in check_events(job))


def test_label_crossing_searches() -> None:
    job = load("golf-ma")
    _ev(job, "check_result")[-1]["data"]["search_id"] = str(uuid.uuid4())
    assert any("another search" in b for b in check_events(job))


def _detail(job: dict) -> dict:
    sid = _ev(job, "final")[0]["data"]["search_id"]
    return {
        "chat": {"id": job["conversation_id"]},
        "messages": [
            {"role": "user", "job_id": job["job_id"]},
            {"role": "agent", "job_id": job["job_id"], "kind": "results"},
        ],
        "searches": [
            {
                "search": {"id": sid, "handle": "s1", "year": 2025},
                "latest_round": {"type": "refine", "direction": [0.0] * 65},
                "results": [],
                "places": [{"id": str(uuid.uuid4()), "search_id": sid}],
                "labels": [{"search_id": sid, "place_id": str(uuid.uuid4())}],
            }
        ],
    }


def test_chat_rules() -> None:
    job = load("golf-ma")
    d = _detail(job)
    assert check_chat(d, job) == []
    d2 = copy.deepcopy(d)
    d2["messages"] = d2["messages"][:1]
    d2["searches"][0]["labels"][0]["search_id"] = str(uuid.uuid4())
    d2["searches"][0]["latest_round"]["direction"] = [0.0] * 64
    bad = " | ".join(check_chat(d2, job))
    for want in ["want a user and an agent", "label of another search", "want 65"]:
        assert want in bad
    d3 = copy.deepcopy(d)
    d3["messages"][1]["kind"] = "question"
    assert any("kind" in b for b in check_chat(d3, job))


def test_ledger_rules() -> None:
    rows = [
        {"anthropic_id": "msg_1", "user_id": "u1", "purpose": "agent", "usd": 0.03},
        {"anthropic_id": "msg_2", "user_id": "u1", "purpose": "check", "usd": 0.02},
    ]
    assert check_ledger(rows, user_id="u1", cost_usd=0.05) == []
    assert check_ledger([], user_id="u1") == ["no llm_calls rows for this message"]
    bad = check_ledger([*rows, {**rows[1], "user_id": "u2", "usd": -1}], user_id="u1", cost_usd=0.05)
    assert len(bad) == 4  # other user, duplicate id, negative usd, sum
    assert check_ledger(rows[1:], user_id="u1") == ["no llm_calls row with purpose 'agent'"]


def test_show_only_follow_up_of_an_earlier_round() -> None:
    """A show-only follow-up ("show me all of them") shows a round of an earlier message: no membership failure."""
    job = load("golf-ma")
    show = _ev(job, "show")[-1]
    job["events"] = [e for e in job["events"] if e["type"] not in ("round", "check_result")]
    show["data"]["round_id"] = str(uuid.uuid4())
    assert not any("not in round" in b for b in check_events(job))


def test_made_up_file_is_caught() -> None:
    job = load("golf-ma")
    _ev(job, "final")[0]["data"]["text"] = (
        "I wrote the PDF report on the initial findings: arizona_solar_farms_report.pdf. It has two pages."
    )
    assert any("claims a file" in b for b in check_events(job))
    assert claimed_files("I've just saved your results as an Excel spreadsheet.")
    for honest in [
        "I can't make files such as PDFs. The Export buttons (JSON, CSV) under the answer download every result.",
        "I found 31 golf courses. Scope: Massachusetts · 2025 · 40 m.",
        "I made the search stricter and checked the new places.",
    ]:
        assert claimed_files(honest) == [], honest
