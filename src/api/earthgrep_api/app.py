"""Public API (frontend contract section 4, docs/ms2/api/openapi.yaml). Everything the browser uses is under /api/v1;
the API never waits for a search: POST /jobs queues an arq job on Redis and returns its id, the agent workers append
events, the browser polls GET /jobs/{id}?after=. Also serves the built frontend (src/frontend dist/) for MS2.

Layout: `app` (root) = /health for the compose healthcheck + the SPA; `v1` (mounted at /api/v1) = the contract."""

import asyncio
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Any

import httpx
from arq.connections import ArqRedis
from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from redis.asyncio import ConnectionPool, Redis
from redis.exceptions import RedisError

from earthgrep import jobs as store
from earthgrep.regions import us_states
from earthgrep.runlog import get_logger
from earthgrep_api import errors, ratelimit
from earthgrep_api.errors import ApiError
from earthgrep_api.models import (
    ConceptList,
    ErrorResponse,
    Health,
    Job,
    JobCreate,
    JobCreated,
    RegionList,
    Session,
    SessionCreate,
)
from earthgrep_api.session import SessionCodec, client_ip, password_ok, require_session
from earthgrep_api.settings import ApiSettings

log = get_logger("api")
Enqueue = Callable[[str], Awaitable[Any]]
ERR = {"model": ErrorResponse, "description": "Error"}
ClientHeader = Annotated[str, Header(alias="X-Earthgrep-Client", examples=["web/1"])]
SessionId = Annotated[str, Depends(require_session)]

# MS2: the agent finds its own examples, so there is no fixed concept list (frontend contract 1 predates the agent).
EXAMPLE_PROMPTS = [
    "golf courses in Massachusetts",
    "solar farms in Arizona",
    "container ports on the Gulf Coast",
    "quarries in Pennsylvania",
    "airports in Colorado",
    "vineyards in Oregon",
]


class SearchProbe:
    """Search health, cached a few seconds (every POST /jobs and GET /health asks)."""

    def __init__(self, settings: ApiSettings, client: httpx.AsyncClient) -> None:
        self.url = f"{settings.search_url.rstrip('/')}/health"
        self.headers = {"X-Internal-Token": settings.search_internal_token or ""}
        self.client = client
        self._at, self._value = 0.0, {"search": "down", "layer": None, "build_id": None}

    async def get(self) -> dict[str, Any]:
        if time.monotonic() - self._at < 5:
            return self._value
        try:
            r = await self.client.get(self.url, headers=self.headers, timeout=2.0)
            j = r.json() if r.headers.get("content-type", "").startswith("application/json") else {}
            # search service: always 200, status ok|loading|error (+ loaded); the gate alone: 503 / search=loading
            loading = j.get("search") == "loading" or j.get("status") == "loading" or j.get("loaded") is False
            ok = r.status_code == 200 and j.get("status") not in ("error", "down")
            state = "loading" if (loading and j.get("status") != "error") else ("up" if ok else "down")
            self._value = {"search": state, "layer": j.get("layer"), "build_id": j.get("build_id")}
        except httpx.HTTPError, ValueError:
            self._value = {"search": "down", "layer": None, "build_id": None}
        self._at = time.monotonic()
        return self._value


def redis_from_url(url: str) -> ArqRedis:
    """One lazy client for the job store, rate limits and the arq queue (bytes mode, as arq needs)."""
    return ArqRedis(
        connection_pool=ConnectionPool.from_url(url, **store.connection_options()), default_queue_name=store.QUEUE_NAME
    )


def create_app(
    settings: ApiSettings | None = None,
    redis: Redis | None = None,
    enqueue: Enqueue | None = None,
    http: httpx.AsyncClient | None = None,
) -> FastAPI:
    """`redis`, `enqueue` and `http` are injectable for tests; by default they come from the settings."""
    settings = settings or ApiSettings()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncGenerator[None]:
        own_http = http is None
        client = http or httpx.AsyncClient()
        v1.state.probe = SearchProbe(settings, client)
        if settings.database_url:
            try:
                from earthgrep.db import migrate

                applied = await asyncio.wait_for(migrate(settings.database_url), 30)
                log.info("migrations", extra={"applied": applied})
            except Exception as e:  # the API still serves; the worker's query_runs insert will fail loudly
                log.error("migrations failed", extra={"error": repr(e)})
        yield
        if own_http:
            await client.aclose()

    app = FastAPI(title="Earthgrep", version=settings.version, lifespan=lifespan, docs_url=None, redoc_url=None)
    v1 = FastAPI(
        title="Earthgrep API",
        version="1.0.0-ms2",
        description="Contract between the Earthgrep frontend and the API (MS2). Additive changes only within v1. "
        "Clients must ignore unknown fields, event types and enum values.",
        servers=[{"url": "/api/v1"}],
    )
    errors.install(v1)
    errors.install(app)
    r: Redis = redis if redis is not None else redis_from_url(settings.redis_url)
    for a in (app, v1):
        a.state.settings, a.state.redis = settings, r
        a.state.sessions = SessionCodec(settings)

    async def _enqueue(job_id: str) -> Any:
        assert isinstance(r, ArqRedis)
        return await r.enqueue_job("run_job", job_id, _job_id=job_id, _queue_name=store.QUEUE_NAME)

    do_enqueue = enqueue or _enqueue

    # ---- health (no cookie) -------------------------------------------------------------------------------------
    @v1.get("/health", operation_id="getHealth", openapi_extra={"security": []})
    async def health() -> Health:
        s = await v1.state.probe.get()
        try:
            await r.ping()
            redis_ok = True
        except RedisError, OSError:
            redis_ok = False
        status = "down" if not redis_ok else ("ok" if s["search"] == "up" else "degraded")
        return Health(
            status=status,
            search=s["search"],
            layer=s["layer"] or settings.layer,
            build_id=s["build_id"],
            version=settings.version,
        )

    # ---- session ------------------------------------------------------------------------------------------------
    @v1.get("/session", operation_id="getSession", openapi_extra={"security": []})
    async def get_session(request: Request) -> Session:
        s = v1.state.sessions.read(request)
        return Session(authenticated=s is not None, expires_at=s[1] if s else None)

    @v1.post(
        "/session",
        operation_id="createSession",
        status_code=204,
        openapi_extra={"security": []},
        responses={
            204: {
                "description": "Logged in; sets the eg_session cookie",
                "headers": {"Set-Cookie": {"schema": {"type": "string"}}},
            },
            401: ERR,
            422: ERR,
            429: ERR,
        },
    )
    async def create_session(body: SessionCreate, request: Request, x_earthgrep_client: ClientHeader) -> Response:
        s = v1.state.settings
        try:
            wait = await ratelimit.hit(r, f"rl:login:{client_ip(request)}", s.login_attempts, s.login_window_s)
        except RedisError, OSError:
            wait = None  # fail open: Redis down must not lock everyone out (argon2 still slows guessing)
            log.warning("login rate limit unavailable (redis)")
        if wait is not None:
            raise ApiError(429, "rate_limited", f"Too many attempts. Wait {wait} s.", retry_after_s=wait)
        # argon2 verification costs ~50 ms of CPU: keep it off the event loop
        if not await asyncio.to_thread(password_ok, body.password, s.app_password_hash):
            raise ApiError(401, "invalid_password", "That password is not right.")
        resp = Response(status_code=204)
        v1.state.sessions.issue(resp)
        return resp

    @v1.delete(
        "/session", operation_id="deleteSession", status_code=204, responses={204: {"description": "Logged out"}}
    )
    async def delete_session(x_earthgrep_client: ClientHeader) -> Response:
        resp = Response(status_code=204)
        v1.state.sessions.clear(resp)
        return resp

    # ---- reference data -----------------------------------------------------------------------------------------
    @v1.get("/concepts", operation_id="listConcepts", responses={401: ERR})
    async def concepts(_: SessionId) -> ConceptList:
        # No fixed concepts: the agent searches for anything. `example_prompts` (additive) feeds the prompt chips.
        return ConceptList.model_validate({"layer": settings.layer, "concepts": [], "example_prompts": EXAMPLE_PROMPTS})

    @v1.get("/regions", operation_id="listRegions", responses={401: ERR})
    async def regions(_: SessionId) -> RegionList:
        return RegionList.model_validate({"regions": list(us_states())})

    # ---- jobs ---------------------------------------------------------------------------------------------------
    def _created(meta: dict[str, Any]) -> dict[str, Any]:
        keys = ("job_id", "status", "conversation_id", "client_msg_id", "created_at")
        return {k: meta[k] for k in keys}

    @v1.post(
        "/jobs",
        operation_id="createJob",
        status_code=202,
        responses={
            202: {"model": JobCreated, "description": "Job queued"},
            200: {
                "model": JobCreated,
                "description": "Duplicate client_msg_id from the same session; the existing job",
            },
            401: ERR,
            422: ERR,
            429: ERR,
            503: ERR,
        },
    )
    async def create_job(body: JobCreate, sid: SessionId, x_earthgrep_client: ClientHeader) -> JobCreated:
        s = v1.state.settings
        cmid = str(body.client_msg_id)
        existing = await r.get(store.idem_key(sid, cmid))
        if existing:
            meta = await store.get_meta(r, existing.decode())
            if meta is not None:
                return JSONResponse(JobCreated.model_validate(_created(meta)).model_dump(mode="json"), 200)  # ty: ignore[invalid-return-type]
        if s.require_search and (await v1.state.probe.get())["search"] != "up":
            raise ApiError(
                503, "search_unavailable", "Search is starting up, try again in a few minutes.", retry_after_s=60
            )
        wait = await ratelimit.hit(r, f"rl:jobs:s:{sid}", s.jobs_per_session_hour, 3600)
        if wait is not None:
            raise ApiError(
                429, "rate_limited", f"That is a lot of questions. Try again in {wait} s.", retry_after_s=wait
            )
        day_key, day_window = ratelimit.day_key_and_window()
        wait = await ratelimit.hit(r, day_key, s.jobs_per_day, day_window)
        if wait is not None:
            await ratelimit.undo(r, f"rl:jobs:s:{sid}")
            raise ApiError(
                429, "rate_limited", "Earthgrep has reached today's limit. Try again tomorrow.", retry_after_s=wait
            )

        job_id = uuid.uuid4().hex
        if not await r.set(store.idem_key(sid, cmid), job_id, nx=True, ex=store.JOB_TTL_S):
            # lost a race with the same client_msg_id: hand back the winner
            await ratelimit.undo(r, f"rl:jobs:s:{sid}")
            await ratelimit.undo(r, day_key)
            other = await r.get(store.idem_key(sid, cmid))
            meta = await store.get_meta(r, other.decode()) if other else None
            if meta is None:
                raise ApiError(500, "internal", "Please send the message again.")
            return JSONResponse(JobCreated.model_validate(_created(meta)).model_dump(mode="json"), 200)  # ty: ignore[invalid-return-type]
        options = body.options.model_dump() if body.options else {}
        meta = await store.create_job(
            r,
            job_id=job_id,
            session_id=sid,
            conversation_id=str(body.conversation_id),
            client_msg_id=cmid,
            text=body.text,
            options=options,
        )
        await do_enqueue(job_id)
        log.info("job queued", extra={"job_id": job_id, "chars": len(body.text)})
        return JobCreated.model_validate(_created(meta))

    @v1.get("/jobs/{job_id}", operation_id="getJob", responses={401: ERR, 404: ERR})
    async def get_job(job_id: str, sid: SessionId, after: Annotated[int, Query(ge=0)] = 0) -> Job:
        job = await store.get_job(r, job_id, after)
        if job is None or job.get("session_id") != sid:
            raise ApiError(404, "not_found", "This job does not exist or has expired.")
        for k in ("session_id", "options"):
            job.pop(k, None)
        return Job.model_validate(job)

    @v1.get(
        "/chips/{chip_id}",
        operation_id="getChip",
        response_class=Response,
        responses={
            200: {
                "description": "The chip as a PNG image",
                "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}},
            },
            401: ERR,
            404: ERR,
        },
    )
    async def get_chip(chip_id: str, _: SessionId) -> Response:
        png = await store.get_chip(r, chip_id)  # chips the harness stored itself (fake tools)
        if png is None:
            from earthgrep_tools import get_chip_png

            png = await get_chip_png(chip_id)  # chips earthgrep_tools cached in Redis (24 h, any worker)
        if png is None:
            raise ApiError(404, "not_found", "This image has expired.")
        return Response(png, media_type="image/png", headers={"Cache-Control": "private, max-age=86400"})

    @v1.api_route("/{path:path}", methods=["GET", "POST", "DELETE", "PUT", "PATCH"], include_in_schema=False)
    async def unknown(path: str) -> Response:
        raise ApiError(404, "not_found", f"No such endpoint: /api/v1/{path}")

    app.mount("/api/v1", v1)

    # ---- root: compose healthcheck + the frontend -----------------------------------------------------------------
    @app.get("/health", include_in_schema=False)
    async def root_health() -> dict[str, str]:
        return {"status": "ok", "component": "api", "version": settings.version}

    dist = settings.frontend_dist
    placeholder = (Path(__file__).parent / "placeholder.html").read_text()

    @app.get("/{path:path}", include_in_schema=False)
    async def spa(path: str) -> Response:
        if path.startswith("api/"):
            return errors.error_response(404, "not_found", f"No such endpoint: /{path}")
        index = dist / "index.html"
        if not index.is_file():
            return HTMLResponse(placeholder)
        f = (dist / path).resolve()
        if path and f.is_file() and f.is_relative_to(dist.resolve()):
            return FileResponse(f)
        return FileResponse(index, headers={"Cache-Control": "no-cache"})  # client-side routes

    app.state.v1 = v1
    return app


app = create_app()
