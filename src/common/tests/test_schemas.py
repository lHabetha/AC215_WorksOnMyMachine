import pytest
from pydantic import ValidationError

from earthgrep.schemas import QueryPlan, SearchRequest


def test_query_plan_accepts_planner_json() -> None:
    raw = (
        '{"concept_name": "solar_farm", "osm_tags": ["power=plant", "plant:source=solar"],'
        ' "region": "Texas", "years": {"from": 2020, "to": 2025}}'
    )
    plan = QueryPlan.model_validate_json(raw)
    assert plan.years is not None
    assert (plan.years.start, plan.years.end) == (2020, 2025)


def test_query_plan_rejects_extra_fields() -> None:
    with pytest.raises(ValidationError, match="extra"):
        QueryPlan.model_validate({"concept_name": "x", "region": "Texas", "sql": "drop table"})


def test_search_request_bounds() -> None:
    with pytest.raises(ValidationError, match="seeds"):
        SearchRequest.model_validate({"seeds": []})
    with pytest.raises(ValidationError, match="year"):
        SearchRequest.model_validate({"seeds": [{"lat": 0, "lon": 0}], "year": 2016})
