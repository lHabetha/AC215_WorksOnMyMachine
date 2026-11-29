"""On the batch box: upload the model pictures as single objects (new prefix) and write short-lived links to them.

    python presign.py <dir with *.jpg and views.jsonl> <s3 prefix, e.g. research/ma-night/vlm/frame-v2> <hours>

The links are signed with the box's instance role, work for at most <hours> (and never longer than the role's own
session) and only open these pictures. <dir>/links.jsonl: {"parcel_id", "view", "a", "b", ...the row of views.jsonl}.
"""

import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import boto3
from botocore.config import Config

BUCKET = "earthgrep-data-094028239533-usw2"


def main(folder: str, prefix: str, hours: str) -> None:
    s3 = boto3.client("s3", region_name="us-west-2", endpoint_url="https://s3.us-west-2.amazonaws.com",
                      config=Config(signature_version="s3v4", max_pool_connections=64))  # fmt: skip
    have = set()
    for page in s3.get_paginator("list_objects_v2").paginate(Bucket=BUCKET, Prefix=prefix + "/"):
        have |= {o["Key"] for o in page.get("Contents", [])}
    rows = [json.loads(x) for x in open(f"{folder}/views.jsonl")]
    rows = [r for r in rows if "error" not in r]
    files = [f"{r['parcel_id']}_{r['view']}_{t}.jpg" for r in rows for t in "ab"]
    todo = [f for f in files if f"{prefix}/{f}" not in have]  # never overwrite

    def put(f: str) -> None:
        s3.upload_file(f"{folder}/{f}", BUCKET, f"{prefix}/{f}", ExtraArgs={"ContentType": "image/jpeg"})

    with ThreadPoolExecutor(64) as ex:
        list(ex.map(put, todo))
    sec = int(float(hours) * 3600)

    def link(f: str) -> str:
        return s3.generate_presigned_url("get_object", Params={"Bucket": BUCKET, "Key": f"{prefix}/{f}"}, ExpiresIn=sec)

    with open(f"{folder}/links.jsonl", "w") as out:
        for r in rows:
            n = f"{r['parcel_id']}_{r['view']}"
            out.write(json.dumps({**r, "a": link(f"{n}_a.jpg"), "b": link(f"{n}_b.jpg")}) + "\n")
    os.chmod(f"{folder}/links.jsonl", 0o600)
    print(len(files), "pictures,", len(todo), "uploaded,", len(rows), "link pairs")


if __name__ == "__main__":
    main(*sys.argv[1:4])
