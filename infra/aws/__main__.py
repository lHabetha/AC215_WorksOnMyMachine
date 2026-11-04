"""Earthgrep on AWS: one project, one stack (prod). Each file has one owning thread (infra/aws/README.md)."""

import importlib.util

import pulumi

import iam
import network
import storage
from common import DATA_IP, SEARCH_IP

# Files owned by the other threads join the program as soon as they exist.
for _module in ("data", "search", "app", "keys", "research", "osm", "team", "lab", "history"):
    if importlib.util.find_spec(_module):
        importlib.import_module(_module)

# The interface the other threads build on (blueprint v2). Keep the names fixed.
pulumi.export("vpc_id", network.vpc.id)
pulumi.export("subnet_id", network.subnet.id)
pulumi.export("sg_app", network.sg_app.id)
pulumi.export("sg_search", network.sg_search.id)
pulumi.export("sg_data", network.sg_data.id)
pulumi.export("data_bucket", storage.data_bucket.bucket)
pulumi.export("ops_bucket", storage.ops_bucket.bucket)
pulumi.export("profile_app", iam.profile_app.name)
pulumi.export("profile_search", iam.profile_search.name)
pulumi.export("profile_data", iam.profile_data.name)
pulumi.export("search_ip", SEARCH_IP)
pulumi.export("data_ip", DATA_IP)
