"""HTTP client of the search service v2 endpoints (implements earthgrep.search_v2.SearchV2). Errors become
earthgrep_agents.backends.SearchError with the status, so tools can answer status=error (501 = not built yet)."""

from typing import Any

import httpx
from pydantic import BaseModel

from earthgrep.search_v2 import (
    V2_LAYER,
    LrRequest,
    LrResponse,
    SampleRequest,
    SampleResponse,
    ScopeCreate,
    ScopeInfo,
    SearchV2Request,
    SearchV2Response,
    VectorsCellsRequest,
)
from earthgrep_agents.backends import SearchError


class HttpSearchV2:
    def __init__(self, base_url: str, token: str | None, timeout_s: float = 90.0, layer: str = V2_LAYER) -> None:
        self.layer = layer  # v2 always searches 2025: requests without a layer get this one
        self.client = httpx.AsyncClient(
            base_url=base_url.rstrip("/"), headers={"X-Internal-Token": token or ""}, timeout=timeout_s
        )

    async def _send(self, method: str, path: str, body: BaseModel | None = None) -> Any:
        payload = None
        if body is not None:
            payload = body.model_dump(mode="json", exclude_none=True)
            if "layer" in type(body).model_fields:
                payload.setdefault("layer", self.layer)
        try:
            r = await self.client.request(method, path, json=payload)
        except httpx.HTTPError as e:
            raise SearchError(f"search service unreachable: {type(e).__name__}") from e
        if r.status_code == 404 and method == "GET":
            return None
        if r.status_code != 200:
            raise SearchError(f"search service answered {r.status_code}: {r.text[:300]}", r.status_code)
        return r.json()

    async def search(self, req: SearchV2Request) -> SearchV2Response:
        return SearchV2Response.model_validate(await self._send("POST", "/v1/search", req))

    async def vector_cells(self, req: VectorsCellsRequest) -> dict[str, Any]:
        return await self._send("POST", "/v1/vectors", req)

    async def sample(self, req: SampleRequest) -> SampleResponse:
        return SampleResponse.model_validate(await self._send("POST", "/v1/sample", req))

    async def create_scope(self, req: ScopeCreate) -> ScopeInfo:
        return ScopeInfo.model_validate(await self._send("POST", "/v1/scopes", req))

    async def get_scope(self, scope_id: str) -> ScopeInfo | None:
        j = await self._send("GET", f"/v1/scopes/{scope_id}")
        return None if j is None else ScopeInfo.model_validate(j)

    async def lr(self, req: LrRequest) -> LrResponse:
        return LrResponse.model_validate(await self._send("POST", "/v1/lr", req))

    async def aclose(self) -> None:
        await self.client.aclose()
