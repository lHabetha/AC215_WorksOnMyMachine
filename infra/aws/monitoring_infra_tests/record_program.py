"""Offline Pulumi resource recording; subprocess isolation avoids SDK global state leaks."""

import asyncio
import json
import runpy
import sys
from pathlib import Path
from typing import Any

import pulumi
from pulumi.runtime import MockCallArgs, MockResourceArgs, Mocks, set_all_config, set_mocks


class Recorder(Mocks):
    def __init__(self) -> None:
        self.resources: list[dict[str, Any]] = []
        self.calls: list[str] = []

    def new_resource(self, args: MockResourceArgs) -> tuple[str, dict[str, Any]]:
        self.resources.append({"type": args.typ, "name": args.name, "inputs": args.inputs})
        result = dict(args.inputs)
        result.setdefault("name", args.name)
        result.setdefault("bucket", args.name)
        result.setdefault("arn", f"arn:aws:mock:us-west-2:094028239533:{args.name}")
        return args.name + "-id", result

    def call(self, args: MockCallArgs) -> dict[str, Any]:
        self.calls.append(args.token)
        if args.token == "aws:index/getCallerIdentity:getCallerIdentity":
            return {"accountId": "094028239533", "arn": "arn:aws:iam::094028239533:user/test", "userId": "test"}
        if args.token == "aws:index/getRegion:getRegion":
            return {"region": "us-west-2", "name": "us-west-2", "description": "Oregon"}
        if args.token == "aws:ec2/getSecurityGroup:getSecurityGroup":
            name = next(f["values"][0] for f in args.args["filters"] if f["name"] == "group-name")
            return {"id": f"sg-{name}", "name": name, "vpcId": "vpc-mock"}
        raise AssertionError(f"Unexpected live-data invoke: {args.token}")


def main() -> None:
    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    recorder = Recorder()
    set_mocks(recorder, project="earthgrep-monitoring", stack="test", preview=False)
    set_all_config(
        {
            f"earthgrep-monitoring:{k}": json.dumps(v) if not isinstance(v, str) else v
            for k, v in json.loads(sys.argv[1]).items()
        }
    )
    protected: list[str] = []

    def record_options(args: pulumi.ResourceTransformationArgs) -> None:
        if args.opts.protect:
            protected.append(args.name)

    def program() -> None:
        pulumi.runtime.register_stack_transformation(record_options)
        path = Path(__file__).resolve().parents[1] / "monitoring/stack/__main__.py"
        runpy.run_path(str(path))

    try:
        pulumi.runtime.test(program)()
        loop.close()
    except ValueError as exc:
        print(json.dumps({"error": str(exc), "resources": recorder.resources, "calls": recorder.calls}))
        return
    print(json.dumps({"resources": recorder.resources, "calls": recorder.calls, "protected": protected}))


if __name__ == "__main__":
    main()
