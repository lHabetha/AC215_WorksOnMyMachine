"""HTTP client of the search service v2 endpoints (implements earthgrep.search_v2.SearchV2). Errors become
earthgrep_agents.backends.SearchError with the status, so tools can answer status=error (501 = not built yet)."""

import asyncio
from typing import Any

import httpx
from pydantic import BaseModel

from earthgrep.agent_schemas import LR_CLIENT_TIMEOUT_S
from earthgrep.runlog import get_logger
from earthgrep.search_v2 import (
    V2_LAYER,
    ChangeRequest,
    ChangeResponse,
    LrRequest,
    LrResponse,
    MassgisChipRequest,
    MassgisChipResponse,
    SampleRequest,
    SampleResponse,
    ScopeCreate,
    ScopeInfo,
    SearchV2Request,
    SearchV2Response,
    VectorsCellsRequest,
)
from earthgrep_agents.backends import SearchError

log = get_logger(__name__)
RETRY_AFTER_MAX_S = 60.0


def retry_after(r: httpx.Response) -> float | None:
    """Seconds to wait before one retry: a 503 that says Retry-After (at most RETRY_AFTER_MAX_S); else None."""
    if r.status_code != 503 or "retry-after" not in r.headers:
        return None
    try:
        return min(max(float(r.headers["retry-after"]), 0.0), RETRY_AFTER_MAX_S)
    except ValueError:
        return None


class HttpSearchV2:
    def __init__(
        self,
        base_url: str,
        token: str | None,
        timeout_s: float = 90.0,
        layer: str = V2_LAYER,
        lr_timeout_s: float = LR_CLIENT_TIMEOUT_S,
        change_timeout_s: float = 240.0,
    ) -> None:
        # change queries over a continent read many store rows; older-year scans and vectors read S3 / cold COGs
        self.change_timeout_s = change_timeout_s
        self.layer = layer  # v2 always searches 2025: requests without a layer get this one
        self.lr_timeout_s = lr_timeout_s  # POST /v1/lr: the box answers within LR_DEADLINE_S; then it is gone
        self.client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers={"X-Internal-Token": token or ""}, timeout=timeout_s
        )

    async def _send(self, method: str, path: str, body: BaseModel | None = None, timeout_s: float | None = None) -> Any:
        payload = None
        if body is not None:
            payload = body.model_dump(mode="json", exclude_none=True)
            if "layer" in type(body).model_fields:
                payload.setdefault("layer", self.layer)
        for attempt in range(2):
            try:
                if timeout_s is None:
                    r = await self.client.request(method, path, json=payload)
                else:
                    r = await self.client.request(method, path, json=payload, timeout=timeout_s)
            except httpx.TimeoutException as e:
                raise SearchError(f"search service did not answer {path} within {timeout_s or 'the timeout'} s") from e
            except httpx.HTTPError as e:
                raise SearchError(f"search service unreachable: {type(e).__name__}") from e
            wait = retry_after(r)
            if attempt or wait is None:
                break
            # A 503 with Retry-After is passing (the older-year cache is pinned by running queries): wait once.
            log.info("search busy, retrying", extra={"path": path, "wait_s": wait})
            await asyncio.sleep(wait)
        if r.status_code == 404 and method == "GET":
            return None
        if r.status_code != 200:
            raise SearchError(f"search service answered {r.status_code}: {r.text[:300]}", r.status_code)
        return r.json()

    def _slow(self, layer: str | None) -> float | None:
        """Older years come from S3 (layers) or cold COG blocks (vectors): allow minutes, not seconds."""
        return self.change_timeout_s if layer and layer != self.layer else None

    async def search(self, req: SearchV2Request) -> SearchV2Response:
        j = await self._send("POST", "/v1/search", req, timeout_s=self._slow(req.layer))
        return SearchV2Response.model_validate(j)

    async def vector_cells(self, req: VectorsCellsRequest) -> dict[str, Any]:
        return await self._send("POST", "/v1/vectors", req, timeout_s=self._slow(req.layer))

    async def sample(self, req: SampleRequest) -> SampleResponse:
        return SampleResponse.model_validate(await self._send("POST", "/v1/sample", req))

    async def create_scope(self, req: ScopeCreate) -> ScopeInfo:
        return ScopeInfo.model_validate(await self._send("POST", "/v1/scopes", req))

    async def get_scope(self, scope_id: str) -> ScopeInfo | None:
        j = await self._send("GET", f"/v1/scopes/{scope_id}")
        return None if j is None else ScopeInfo.model_validate(j)

    async def lr(self, req: LrRequest) -> LrResponse:
        return LrResponse.model_validate(await self._send("POST", "/v1/lr", req, timeout_s=self.lr_timeout_s))

    async def change(self, req: ChangeRequest) -> ChangeResponse:
        """POST /v1/change (the change store); can take a minute over big areas."""
        j = await self._send("POST", "/v1/change", req, timeout_s=self.change_timeout_s)
        return ChangeResponse.model_validate(j)

    async def massgis_chip(self, req: MassgisChipRequest) -> MassgisChipResponse | None:
        """POST /v1/massgis/chip: a MassGIS photo from the search box NVMe; None where the box has none (404: that
        year not copied yet, no tile there, or a box without the endpoint)."""
        try:
            j = await self._send("POST", "/v1/massgis/chip", req, timeout_s=30.0)
        except SearchError as e:
            if e.status == 404:
                return None
            raise
        return MassgisChipResponse.model_validate(j)

    async def aclose(self) -> None:
        await self.client.aclose()
