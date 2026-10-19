"""Vector-search benchmark at 40 m (PLAN.md).

The CLIs parallelise with their own thread pools (numpy releases the GIL in matmul, ufuncs and copies), so BLAS is
pinned to one thread per call; set before numpy loads, which is why it lives in the package __init__.
"""

import os

for _var in ("OPENBLAS_NUM_THREADS", "OMP_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(_var, "1")
