"""Export the API's generated OpenAPI spec and compare it with the contract (frontend contract 6.3).

    python -m earthgrep_api.openapi_check OUT.json [--contract docs/ms2/api/openapi.yaml]

Writes FastAPI's spec for /api/v1 to OUT.json, rewritten into the contract's notation (pydantic writes a nullable
field as `anyOf: [X, {type: null}]`, the contract as `type: [X, "null"]` or `oneOf` with null; same meaning, but
oasdiff reads the two as different). Then fails if any path, method or component schema of the contract is missing
from the API.
scripts/check_openapi.sh runs this and then `oasdiff breaking` (contract = base, API = revision)."""

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import yaml

_CARRY = ("description", "default", "title", "examples")


def _normalize(node: Any) -> Any:
    if isinstance(node, list):
        return [_normalize(x) for x in node]
    if not isinstance(node, dict):
        return node
    node = {k: _normalize(v) for k, v in node.items()}
    alts = node.get("anyOf")
    if isinstance(alts, list):
        rest = {k: v for k, v in node.items() if k != "anyOf"}
        non_null = [a for a in alts if a != {"type": "null"}]
        if len(non_null) == 1 and len(alts) == 2:
            other = non_null[0]
            if isinstance(other.get("type"), str) and "$ref" not in other:
                return {**other, "type": [other["type"], "null"], **{k: rest[k] for k in _CARRY if k in rest}}
            return {**rest, "oneOf": [other, {"type": "null"}]}
        return node  # unions of object shapes (Event.data): the contract writes anyOf since 1.1.0, as pydantic does
    return node


def generated_spec() -> dict[str, Any]:
    from earthgrep_api.app import create_app
    from earthgrep_api.settings import ApiSettings

    spec = create_app(ApiSettings(_env_file=None)).state.v1.openapi()
    return _normalize(spec)


def missing(contract: dict[str, Any], spec: dict[str, Any]) -> list[str]:
    out = []
    for path, ops in contract.get("paths", {}).items():
        for method in ops:
            if method not in spec.get("paths", {}).get(path, {}):
                out.append(f"{method.upper()} {path}")
    have = spec.get("components", {}).get("schemas", {})
    out += [f"schema {n}" for n in contract.get("components", {}).get("schemas", {}) if n not in have]
    return out


def main() -> None:
    ap = argparse.ArgumentParser(prog="python -m earthgrep_api.openapi_check")
    ap.add_argument("out", type=Path)
    ap.add_argument("--contract", type=Path, default=Path("docs/ms2/api/openapi.yaml"))
    args = ap.parse_args()
    spec = generated_spec()
    args.out.write_text(json.dumps(spec, indent=1) + "\n")
    gaps = missing(yaml.safe_load(args.contract.read_text()), spec)
    if gaps:
        print("the API lacks what the contract has:\n  " + "\n  ".join(gaps), file=sys.stderr)
        sys.exit(1)
    print(f"{args.out}: every contract path and schema is present")


if __name__ == "__main__":
    main()
