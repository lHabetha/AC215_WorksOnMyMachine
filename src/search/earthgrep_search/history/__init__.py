"""Multi-year (change) store: the storage test (share) and, later, the build and the reader.

Plan: docs/multiyear-change-store.md. A cell whose embedding moves by more than a threshold between any older year
and the newest year keeps all nine years in the change store; every other cell is served by its newest vector.
"""
