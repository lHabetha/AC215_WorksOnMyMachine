"""Public API (frontend contract section 4, docs/ms2/api/openapi.yaml). Everything the browser uses is under /api/v1;
the API never waits for a search: POST /jobs queues an arq job on Redis and returns its id, the agent workers append
events, the browser polls GET /jobs/{id}?after=. Also serves the built frontend (src/frontend dist/) for MS2.

Layout: `app` (root) = /health for the compose healthcheck + the SPA; `v1` (mounted at /api/v1) = the contract."""

import asyncio
import re
import time
import uuid
from collections.abc import AsyncGenerator, Awaitable, Callable, Coroutine
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

import httpx
from arq.connections import ArqRedis
from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from redis.asyncio import ConnectionPool, Redis
from redis.exceptions import RedisError

from earthgrep import jobs as store
from earthgrep.chats import ChatStore
from earthgrep.regions import us_states
from earthgrep.runlog import get_logger
from earthgrep_api import accounts as acc
from earthgrep_api import agent_api, assessor, errors, mail, ops_status, ratelimit
from earthgrep_api import apikeys as ak
from earthgrep_api import assessor_release as arel
from earthgrep_api import assessor_reviews as arev
from earthgrep_api import chats as ch
from earthgrep_api.assessor_check import AiChecker
from earthgrep_api.assessor_llm import ClaudeAreaReader, ledger_writer
from earthgrep_api.errors import ApiError
from earthgrep_api.models import (
    ChatDetail,
    ChatList,
    ChatRename,
    ChatSummary,
    ConceptList,
    EmailVerify,
    ErrorResponse,
    Health,
    InviteAccept,
    InviteCreate,
    InviteCreated,
    InviteInfo,
    Job,
    JobCancelled,
    JobCreate,
    JobCreated,
    JobStatus,
    PasswordForgot,
    RegionList,
    Session,
    SessionCreate,
    SessionFeatures,
    SetupCreate,
    SignupCreate,
    StepDetail,
    UsagePage,
    UsageQuery,
    UserInfo,
    UserList,
    UserUpdate,
)
from earthgrep_api.session import (
    Caller,
    SessionCodec,
    client_ip,
    current_caller,
    require_admin,
    require_login,
    require_session,
)
from earthgrep_api.settings import ApiSettings

log = get_logger("api")
Enqueue = Callable[[str], Awaitable[Any]]
QUERY_LINE_CHARS = 200  # GET /usage: the screen cuts it shorter
REPLAYS_PER_HOUR = 120  # POST /jobs/{id}/replay per user: Postgres reads and image fetches, no model calls
ERR = {"model": ErrorResponse, "description": "Error"}
ClientHeader = Annotated[str, Header(alias="X-Earthgrep-Client", examples=["web/1"])]
LoggedIn = Annotated[Caller, Depends(require_session)]
SignedIn = Annotated[Caller, Depends(require_login)]  # email may be unverified: only for "send the link again"
Admin = Annotated[Caller, Depends(require_admin)]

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


def user_info(u: acc.User) -> UserInfo:
    keys = ("id", "email", "name", "role", "status", "created_at", "last_login_at", "email_verified")
    return UserInfo.model_validate({k: getattr(u, k) for k in keys})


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
    accounts: acc.AccountStore | None = None,
    chats: ChatStore | None = None,
    mailer: mail.Mailer | None = None,
    api_keys: ak.ApiKeyStore | None = None,
    ops_source: ops_status.OpsSource | None = None,
    assessor_release: arel.AssessorRelease | None = None,
    assessor_reviews: arev.ReviewStore | None = None,
    assessor_claude: ClaudeAreaReader | None = None,
    assessor_checker: AiChecker | None = None,
) -> FastAPI:
    """`redis`, `enqueue`, `http`, `accounts`, `chats` and `mailer` are injectable for tests; by default they come from
    the settings (accounts and chats: Postgres at DATABASE_URL; without one nobody can log in, chats stay in memory)."""
    settings = settings or ApiSettings()
    mailer = mailer or mail.SesMailer(settings)
    mailing: set[asyncio.Task[None]] = set()  # running sends: the loop keeps only weak references to tasks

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
        pg = None
        if accounts is None and settings.database_url:
            pg = acc.PgAccounts(settings.database_url)
            await pg.open()  # the pool connects lazily after the first connection: a DB outage fails logins only
            set_accounts(pg)
            if api_keys is None:
                v1.state.api_keys = ak.PgApiKeys(pg.pool)
        own_chats = chats is None
        v1.state.chats = chats or await ch.open_store(settings.database_url)
        if assessor_reviews is None and pg is not None:
            v1.state.assessor_reviews = arev.PgReviews(pg.pool)
        if assessor_claude is None and pg is not None:
            asvc.claude.book = ledger_writer(pg.pool, settings.assessor_model)
        if assessor_checker is None and pg is not None:
            asvc.checker.book = ledger_writer(pg.pool, settings.assessor_check_model)
        asvc.release.start()  # background thread: the API serves at once, /assessor answers 503 until it is ready
        yield
        asvc.release.stop()
        close = getattr(v1.state.chats, "close", None) if own_chats else None
        if close is not None:
            await close()
        if pg is not None:
            await pg.close()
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
        a.state.accounts, a.state.users = None, None
    v1.state.chats = chats
    v1.state.api_keys = api_keys if api_keys is not None else (ak.MemoryApiKeys() if accounts is not None else None)

    def set_accounts(store: acc.AccountStore) -> None:
        cache = acc.UserCache(store)
        for a in (app, v1):
            a.state.accounts, a.state.users = store, cache

    if accounts is not None:
        set_accounts(accounts)

    def chats_() -> ChatStore:
        if v1.state.chats is None:
            raise ApiError(503, "chats_unavailable", "Chats are not available right now. Try again later.")
        return v1.state.chats

    def store_() -> acc.AccountStore:
        if v1.state.accounts is None:
            raise ApiError(503, "accounts_unavailable", "Accounts are not available right now. Try again later.")
        return v1.state.accounts

    async def rate_limit(key: str, limit: int, window_s: int) -> None:
        try:
            wait = await ratelimit.hit(r, key, limit, window_s)
        except RedisError, OSError, RuntimeError:
            wait = None  # fail open: Redis down must not lock everyone out (argon2 still slows guessing)
            log.warning("rate limit unavailable (redis)", extra={"key": key.split(":")[1]})
        if wait is not None:
            raise ApiError(429, "rate_limited", f"Too many attempts. Wait {wait} s.", retry_after_s=wait)

    async def login_rate_limit(request: Request) -> None:
        s = v1.state.settings
        await rate_limit(f"rl:login:{client_ip(request)}", s.login_attempts, s.login_window_s)

    async def logged_in(user: acc.User) -> Response:
        """204 with a fresh session cookie for `user`."""
        await store_().touch_login(user.id)
        v1.state.users.put(user)
        resp = Response(status_code=204)
        v1.state.sessions.issue(resp, user)
        return resp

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
        except RedisError, OSError, RuntimeError:  # RuntimeError: uvloop on a closed socket (jobs.connection_options)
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
    features = SessionFeatures(
        harness=settings.agent_harness,
        show_cost=settings.show_cost,
        process_detail=settings.process_detail,
        thinking_display=settings.thinking_display,
        polygons=settings.polygons,
        lr=settings.lr,
        assessor=bool(settings.assessor_dir or settings.assessor_s3),
    )

    @v1.get("/session", operation_id="getSession", openapi_extra={"security": []})
    async def get_session(request: Request) -> Session:
        c = await current_caller(request)
        if c is not None:
            return Session(authenticated=True, expires_at=c.expires_at, user=user_info(c.user), features=features)
        st = v1.state.accounts
        setup = bool(settings.app_password_hash) and st is not None and await st.count_users() == 0
        return Session(authenticated=False, setup_required=setup)

    login_responses: dict[int | str, dict[str, Any]] = {
        204: {
            "description": "Logged in; sets the eg_session cookie",
            "headers": {"Set-Cookie": {"schema": {"type": "string"}}},
        },
        401: ERR,
        422: ERR,
        429: ERR,
    }

    @v1.post(
        "/session",
        operation_id="createSession",
        status_code=204,
        openapi_extra={"security": []},
        responses=login_responses,
    )
    async def create_session(body: SessionCreate, request: Request, x_earthgrep_client: ClientHeader) -> Response:
        await login_rate_limit(request)
        user = await store_().by_email(body.email) if body.email else None
        # argon2 verification costs ~50 ms of CPU: keep it off the event loop. Unknown emails cost the same time.
        ok = await asyncio.to_thread(acc.verify_password, body.password, user.password_hash if user else None)
        if user is None or not ok:
            raise ApiError(401, "invalid_password", "That email or password is not right.")
        if user.status != "active":
            raise ApiError(403, "forbidden", "This account is disabled. Ask an admin.")
        return await logged_in(user)

    @v1.post(
        "/session/setup",
        operation_id="setupFirstAdmin",
        status_code=204,
        openapi_extra={"security": []},
        responses={**login_responses, 409: ERR},
    )
    async def setup(body: SetupCreate, request: Request, x_earthgrep_client: ClientHeader) -> Response:
        """Create the first admin while there are no accounts, unlocked by the old shared password."""
        await login_rate_limit(request)
        if not await asyncio.to_thread(acc.verify_password, body.setup_password, settings.app_password_hash):
            raise ApiError(401, "invalid_password", "That setup password is not right.")
        pw = await asyncio.to_thread(acc.hash_password, body.password)
        user = await store_().create_user(
            email=body.email, name=body.name.strip(), password_hash=pw, role="admin", only_if_empty=True
        )
        if user is None:
            raise ApiError(409, "conflict", "Earthgrep already has accounts. Log in instead.")
        log.info("first admin created", extra={"user_id": user.id})
        return await logged_in(user)

    @v1.post(
        "/session/signup",
        operation_id="signup",
        status_code=204,
        openapi_extra={"security": []},
        responses={**login_responses, 403: ERR, 409: ERR},
    )
    async def signup(body: SignupCreate, request: Request, x_earthgrep_client: ClientHeader) -> Response:
        """Make an account with an email and a password and log in. The account gets a verify link by mail and can't
        use the app until it is opened (403 email_unverified), unless EARTHGREP_EMAIL_VERIFICATION=false."""
        s = v1.state.settings
        if not s.signup_open:
            raise ApiError(403, "forbidden", "Accounts are by invitation right now.")
        await rate_limit(f"rl:signup:{client_ip(request)}", s.signups_per_ip_hour, 3600)
        st = store_()
        if settings.app_password_hash and await st.count_users() == 0:  # the first account must be the admin
            raise ApiError(409, "conflict", "Earthgrep has no admin yet. Use the setup form.")
        pw = await asyncio.to_thread(acc.hash_password, body.password)
        name = acc.normalize_email(body.email).split("@")[0][:100]
        try:
            user = await st.create_user(
                email=body.email, name=name, password_hash=pw, role="member", verified=not s.email_verification
            )
        except acc.EmailTaken as e:
            raise ApiError(409, "conflict", "This email has an account already. Log in instead.") from e
        assert user is not None
        log.info("signup", extra={"user_id": user.id, "verified": user.email_verified})
        if not user.email_verified:
            in_background(mail_verify(user))
        return await logged_in(user)

    def in_background(work: Coroutine[Any, Any, None]) -> None:
        """Run a mail send after the answer went out (the loop keeps only weak references to tasks)."""
        task = asyncio.create_task(work)
        mailing.add(task)
        task.add_done_callback(mailing.discard)

    def verify_limit_key(user: acc.User) -> str:
        return f"rl:verify:{user.id}"

    async def mail_verify(user: acc.User, counted: bool = False) -> None:
        """Mail the verify link. counted: the caller already counted it against verify_mails_per_hour."""
        try:
            s = v1.state.settings
            if not counted:
                await ratelimit.hit(r, verify_limit_key(user), s.verify_mails_per_hour, 3600)
            link = f"{s.public_url.rstrip('/')}/verify/{v1.state.sessions.verify_token(user)}"
            await mailer.send_verify(user.email, link)
            log.info("verify link mailed", extra={"user_id": user.id})
        except Exception as e:  # nobody is waiting for this any more: the log is the only place it can show
            log.error("verify mail failed", extra={"user_id": user.id, "error": repr(e)})

    @v1.post(
        "/session/verify",
        operation_id="verifyEmail",
        status_code=204,
        openapi_extra={"security": []},
        responses={204: {"description": "The email is verified"}, 404: ERR, 422: ERR, 429: ERR},
    )
    async def verify_email(body: EmailVerify, request: Request, x_earthgrep_client: ClientHeader) -> Response:
        """Open a mailed verify link: the account's email counts as verified. Needs no session, and opening the link
        again does no harm. Does not log in (the link works for 7 days and may sit in a shared inbox)."""
        await login_rate_limit(request)
        st = store_()
        got = v1.state.sessions.read_verify_token(body.token)
        user = await st.by_id(got[0]) if got else None
        if got is None or user is None or user.email != got[1]:
            raise ApiError(404, "not_found", "This link is not valid any more. Sign in to get a new one.")
        if not user.email_verified:
            user = await st.update_user(user.id, email_verified=True)
            assert user is not None
            log.info("email verified", extra={"user_id": user.id})
        v1.state.users.put(user)
        return Response(status_code=204)

    @v1.post(
        "/session/verify/resend",
        operation_id="resendVerifyEmail",
        status_code=204,
        responses={
            204: {"description": "A new verify link is on its way (none if already verified)"},
            401: ERR,
            429: ERR,
        },
    )
    async def resend_verify_email(caller: SignedIn, x_earthgrep_client: ClientHeader) -> Response:
        """Mail the caller a new verify link (rate limited per account)."""
        if caller.user.email_verified:
            return Response(status_code=204)
        await rate_limit(verify_limit_key(caller.user), v1.state.settings.verify_mails_per_hour, 3600)
        in_background(mail_verify(caller.user, counted=True))
        return Response(status_code=204)

    async def mail_reset(email: str) -> None:
        """Runs after POST /session/forgot answered, so its time says nothing about the email having an account."""
        try:
            s = v1.state.settings
            key = f"rl:forgot:{acc.token_hash(acc.normalize_email(email))}"
            if await ratelimit.hit(r, key, s.resets_per_email_hour, 3600) is not None:
                return
            st = store_()
            for attempt in (1, 2):  # once more on a fresh connection if a pooled one turned out dead
                try:
                    user = await st.by_email(email)
                    break
                except (TimeoutError, OSError, *acc.DB_CONNECTION_ERRORS) as e:
                    if attempt == 2:
                        raise
                    log.warning("reset mail: database retry", extra={"error": repr(e)})
            if user is None or user.status != "active":
                return
            token, th = acc.new_token()
            expires = datetime.now(UTC) + acc.RESET_TTL
            invite = acc.Invite(kind="reset", email=user.email, role=user.role, user_id=user.id, expires_at=expires)
            await st.create_invite(th, invite, created_by=None)
            await mailer.send_reset(user.email, f"{s.public_url.rstrip('/')}/invite/{token}")
            log.info("reset link mailed", extra={"user_id": user.id})
        except Exception as e:  # nobody is waiting for this any more: the log is the only place it can show
            log.error("reset mail failed", extra={"error": repr(e)})

    @v1.post(
        "/session/forgot",
        operation_id="forgotPassword",
        status_code=204,
        openapi_extra={"security": []},
        responses={204: {"description": "If the email has an account, a reset link is on its way"}, 422: ERR, 429: ERR},
    )
    async def forgot(body: PasswordForgot, request: Request, x_earthgrep_client: ClientHeader) -> Response:
        """Mail a reset link, valid 2 hours. Same answer whether or not the email has an account."""
        await rate_limit(f"rl:forgot:ip:{client_ip(request)}", v1.state.settings.resets_per_ip_hour, 3600)
        in_background(mail_reset(body.email))
        return Response(status_code=204)

    @v1.delete(
        "/session", operation_id="deleteSession", status_code=204, responses={204: {"description": "Logged out"}}
    )
    async def delete_session(x_earthgrep_client: ClientHeader) -> Response:
        resp = Response(status_code=204)
        v1.state.sessions.clear(resp)
        return resp

    # ---- invites (link = origin + path; an admin sends it) ------------------------------------------------------
    @v1.post("/invites", operation_id="createInvite", status_code=201, responses={401: ERR, 403: ERR, 422: ERR})
    async def create_invite(body: InviteCreate, caller: Admin, x_earthgrep_client: ClientHeader) -> InviteCreated:
        """An invite for a new email, or a password reset link when the email already has an account."""
        st = store_()
        existing = await st.by_email(body.email)
        token, th = acc.new_token()
        invite = acc.Invite(
            kind="reset" if existing else "invite",
            email=acc.normalize_email(body.email),
            role=existing.role if existing else body.role,
            user_id=existing.id if existing else None,
            expires_at=datetime.now(UTC) + acc.INVITE_TTL,
        )
        await st.create_invite(th, invite, created_by=caller.user_id)
        log.info("invite created", extra={"kind": invite.kind, "by": caller.user_id})
        info = {"kind": invite.kind, "email": invite.email, "expires_at": invite.expires_at}
        return InviteCreated.model_validate(info | {"path": f"/invite/{token}"})

    async def usable_invite(token: str) -> acc.Invite:
        inv = await store_().get_invite(acc.token_hash(token))
        if inv is None or not inv.usable():
            raise ApiError(404, "not_found", "This link is not valid any more. Ask for a new one.")
        return inv

    @v1.get("/invites/{token}", operation_id="getInvite", openapi_extra={"security": []}, responses={404: ERR})
    async def get_invite(token: str) -> InviteInfo:
        inv = await usable_invite(token)
        return InviteInfo.model_validate({"kind": inv.kind, "email": inv.email, "expires_at": inv.expires_at})

    @v1.post(
        "/invites/{token}/accept",
        operation_id="acceptInvite",
        status_code=204,
        openapi_extra={"security": []},
        responses={**login_responses, 404: ERR, 409: ERR},
    )
    async def accept_invite(
        token: str, body: InviteAccept, request: Request, x_earthgrep_client: ClientHeader
    ) -> Response:
        """Set the password from an invite (creates the account) or a reset link, and log in."""
        await login_rate_limit(request)
        st = store_()
        inv = await usable_invite(token)
        if inv.kind == "invite" and not (body.name or "").strip():
            raise ApiError(422, "validation_error", "Please enter your name.", details={"fields": []})
        if inv.kind == "invite" and await st.by_email(inv.email):
            raise ApiError(409, "conflict", "This email has an account already. Log in instead.")
        pw = await asyncio.to_thread(acc.hash_password, body.password)
        if not await st.claim_invite(acc.token_hash(token)):
            raise ApiError(404, "not_found", "This link is not valid any more. Ask for a new one.")
        if inv.kind == "invite":
            try:
                user = await st.create_user(
                    email=inv.email, name=(body.name or "").strip(), password_hash=pw, role=inv.role
                )
            except acc.EmailTaken as e:
                raise ApiError(409, "conflict", "This email has an account already. Log in instead.") from e
        else:
            # The link reached the person (mailed, or sent by an admin): that proves the email too.
            user = await st.update_user(inv.user_id or "", password_hash=pw, email_verified=True)
        if user is None or user.status != "active":
            raise ApiError(403, "forbidden", "This account is disabled. Ask an admin.")
        log.info("invite used", extra={"kind": inv.kind, "user_id": user.id})
        return await logged_in(user)

    # ---- users (admin) ------------------------------------------------------------------------------------------
    @v1.get("/users", operation_id="listUsers", responses={401: ERR, 403: ERR})
    async def list_users(_: Admin) -> UserList:
        return UserList(users=[user_info(u) for u in await store_().list_users()])

    @v1.patch("/users/{user_id}", operation_id="updateUser", responses={401: ERR, 403: ERR, 404: ERR, 409: ERR})
    async def update_user(user_id: str, body: UserUpdate, caller: Admin, x_earthgrep_client: ClientHeader) -> UserInfo:
        if user_id == caller.user_id and (body.status == "disabled" or body.role == "member"):
            raise ApiError(409, "conflict", "You can't disable or demote yourself. Ask another admin.")
        user = await store_().update_user(
            user_id, role=body.role, status=body.status, email_verified=body.email_verified
        )
        if user is None:
            raise ApiError(404, "not_found", "No such user.")
        v1.state.users.put(user)
        log.info(
            "user updated",
            extra={
                "user_id": user_id,
                "by": caller.user_id,
                "role": body.role,
                "status": body.status,
                "email_verified": body.email_verified,
            },
        )
        return user_info(user)

    # ---- reference data -----------------------------------------------------------------------------------------
    @v1.get("/concepts", operation_id="listConcepts", responses={401: ERR})
    async def concepts(_: LoggedIn) -> ConceptList:
        # No fixed concepts: the agent searches for anything. `example_prompts` (additive) feeds the prompt chips.
        return ConceptList.model_validate({"layer": settings.layer, "concepts": [], "example_prompts": EXAMPLE_PROMPTS})

    @v1.get("/regions", operation_id="listRegions", responses={401: ERR})
    async def regions(_: LoggedIn) -> RegionList:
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
            409: ERR,
            422: ERR,
            429: ERR,
            503: ERR,
        },
    )
    async def create_job(body: JobCreate, caller: LoggedIn, x_earthgrep_client: ClientHeader) -> JobCreated:
        s = v1.state.settings
        sid, uid = caller.session_id, caller.user_id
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
        wait = await ratelimit.hit(r, f"rl:jobs:u:{uid}", s.jobs_per_user_hour, 3600)
        if wait is not None:
            raise ApiError(
                429, "rate_limited", f"That is a lot of questions. Try again in {wait} s.", retry_after_s=wait
            )
        day_key, day_window = ratelimit.day_key_and_window()
        wait = await ratelimit.hit(r, day_key, s.jobs_per_day, day_window)
        if wait is not None:
            await ratelimit.undo(r, f"rl:jobs:u:{uid}")
            raise ApiError(
                429, "rate_limited", "Earthgrep has reached today's limit. Try again tomorrow.", retry_after_s=wait
            )

        job_id = uuid.uuid4().hex
        if not await r.set(store.idem_key(sid, cmid), job_id, nx=True, ex=store.JOB_TTL_S):
            # lost a race with the same client_msg_id: hand back the winner
            await ratelimit.undo(r, f"rl:jobs:u:{uid}")
            await ratelimit.undo(r, day_key)
            other = await r.get(store.idem_key(sid, cmid))
            meta = await store.get_meta(r, other.decode()) if other else None
            if meta is None:
                raise ApiError(500, "internal", "Please send the message again.")
            return JSONResponse(JobCreated.model_validate(_created(meta)).model_dump(mode="json"), 200)  # ty: ignore[invalid-return-type]
        options = body.options.model_dump(mode="json") if body.options else {}
        try:
            chat = await ch.start_turn(
                chats_(), uid, body.conversation_id, body.client_msg_id, job_id, body.text,
                body.options.search_id if body.options else None, body.agent,
            )  # fmt: skip
        except ApiError:
            await r.delete(store.idem_key(sid, cmid))
            await ratelimit.undo(r, f"rl:jobs:u:{uid}")
            await ratelimit.undo(r, day_key)
            raise
        meta = await store.create_job(
            r,
            job_id=job_id,
            session_id=sid,
            user_id=uid,
            conversation_id=str(body.conversation_id),
            client_msg_id=cmid,
            text=body.text,
            options=options,
            agent=chat.agent.value,
        )
        await do_enqueue(job_id)
        log.info("job queued", extra={"job_id": job_id, "chars": len(body.text)})
        return JobCreated.model_validate(_created(meta))

    @v1.get("/jobs/{job_id}", operation_id="getJob", responses={401: ERR, 404: ERR})
    async def get_job(job_id: str, caller: LoggedIn, after: Annotated[int, Query(ge=0)] = 0) -> Job:
        job = await store.get_job(r, job_id, after)
        if job is None:  # Redis keeps a job 24 h; after that its chat messages tell what it did
            job = await ch.job_from_history(chats_(), job_id, caller.user_id)
            if job is not None:
                job["events"] = [e for e in job["events"] if e["seq"] > after]
        elif job.get("user_id") != caller.user_id:  # the user's jobs, from any of their logins
            job = None
        elif job["status"] in store.TERMINAL:
            agent = await chats_().message_for_job(job_id)
            job["cost_usd"] = agent.cost_usd if agent else None
        if job is None:
            raise ApiError(404, "not_found", "This job does not exist or has expired.")
        for k in ("session_id", "user_id", "options", "cancel_requested", "agent"):
            job.pop(k, None)
        return Job.model_validate(job)

    @v1.get(
        "/chips/{chip_id}",
        operation_id="getChip",
        response_class=Response,
        responses={
            200: {
                "description": "The chip as a JPEG image (PNG for chips made before 29 Oct 2026)",
                "content": {
                    "image/jpeg": {"schema": {"type": "string", "format": "binary"}},
                    "image/png": {"schema": {"type": "string", "format": "binary"}},
                },
            },
            401: ERR,
            404: ERR,
        },
    )
    async def get_chip(chip_id: str, _: LoggedIn) -> Response:
        png = await store.get_chip(r, chip_id)  # chips the harness stored itself (fake tools)
        if png is None:
            from earthgrep_tools import get_chip_png

            png = await get_chip_png(chip_id)  # chips earthgrep_tools cached in Redis (24 h, any worker)
        if png is None:
            raise ApiError(404, "not_found", "This image has expired.")
        kind = "image/jpeg" if png[:3] == b"\xff\xd8\xff" else "image/png"
        return Response(png, media_type=kind, headers={"Cache-Control": "private, max-age=86400"})

    # ---- v2 chats, cancel, steps (contract P05; built in P12 / P13) ---------------------------------------------
    v2_err: dict[int | str, dict[str, Any]] = {401: ERR, 404: ERR, 501: ERR}

    async def own_chat(chat_id: uuid.UUID, caller: Caller) -> Any:
        chat = await chats_().get_chat(chat_id, caller.user_id)
        if chat is None:
            raise ch.not_found()
        return chat

    @v1.get("/chats", operation_id="listChats", responses=v2_err)
    async def list_chats(
        caller: LoggedIn,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        before: Annotated[datetime | None, Query()] = None,
    ) -> ChatList:
        """The caller's chats, newest first (deleted ones left out)."""
        cs = await chats_().list_chats(caller.user_id, limit=limit, before=before)
        return ChatList(chats=[ch.summary(c) for c in cs], next_before=cs[-1].updated_at if len(cs) == limit else None)

    @v1.get("/usage", operation_id="getUsage", responses={401: ERR})
    async def usage(
        caller: LoggedIn,
        limit: Annotated[int, Query(ge=1, le=200)] = 100,
        before: datetime | None = None,
    ) -> UsagePage:
        """What the caller's queries cost, newest first, with their total and the last 7 days."""
        u = await chats_().usage(caller.user_id, limit=limit, before=before)
        one_line = [" ".join(q.text.split())[:QUERY_LINE_CHARS] if q.text else None for q in u.rows]
        queries = [UsageQuery(query=t, created_at=q.at, cost_usd=q.usd) for t, q in zip(one_line, u.rows, strict=True)]
        more = u.rows[-1].at if len(u.rows) == limit else None
        return UsagePage(total_usd=u.total_usd, last_7_days_usd=u.last_7_days_usd, queries=queries, next_before=more)

    @v1.get("/chats/{chat_id}", operation_id="getChat", responses=v2_err)
    async def get_chat(chat_id: uuid.UUID, caller: LoggedIn) -> ChatDetail:
        """Messages, searches and each search's latest round, results and labels. Other users' chats: 404."""
        return await ch.chat_detail(chats_(), await own_chat(chat_id, caller))

    @v1.patch("/chats/{chat_id}", operation_id="renameChat", responses={**v2_err, 422: ERR})
    async def rename_chat(
        chat_id: uuid.UUID, body: ChatRename, caller: LoggedIn, x_earthgrep_client: ClientHeader
    ) -> ChatSummary:
        chat = await chats_().rename_chat(chat_id, caller.user_id, body.title.strip() or body.title)
        if chat is None:
            raise ch.not_found()
        return ch.summary(chat)

    @v1.delete(
        "/chats/{chat_id}",
        operation_id="deleteChat",
        status_code=204,
        responses={204: {"description": "Deleted (hidden at once, purged after 30 days); a running job is cancelled"}}
        | v2_err,
    )
    async def delete_chat(chat_id: uuid.UUID, caller: LoggedIn, x_earthgrep_client: ClientHeader) -> Response:
        await own_chat(chat_id, caller)
        running = await ch.open_jobs(chats_(), chat_id)
        if not await chats_().delete_chat(chat_id, caller.user_id):
            raise ch.not_found()
        for job_id in running:
            await store.request_cancel(r, job_id)
        log.info("chat deleted", extra={"chat_id": str(chat_id), "cancelled_jobs": running})
        return Response(status_code=204)

    @v1.post("/jobs/{job_id}/cancel", operation_id="cancelJob", status_code=202, responses={**v2_err, 409: ERR})
    async def cancel_job(job_id: str, caller: LoggedIn, x_earthgrep_client: ClientHeader) -> JobCancelled:
        """Stop: the agent finishes its current step (a running check finishes), then ends with kind cancelled."""
        meta = await store.get_meta(r, job_id)
        if meta is not None and meta.get("user_id") == caller.user_id:
            if await store.request_cancel(r, job_id):
                await ch.cancel_orphaned(v1.state.chats, r, job_id)  # its worker is gone: end it here, not never
                log.info("cancel requested", extra={"job_id": job_id})
                return JobCancelled(job_id=job_id, status=JobStatus.cancelled)
            meta = await store.get_meta(r, job_id)  # it ended meanwhile: say how
            if meta is not None:
                return JobCancelled(job_id=job_id, status=JobStatus(meta["status"]))
        old = await ch.job_from_history(chats_(), job_id, caller.user_id) if meta is None else None
        if old is None:
            raise ApiError(404, "not_found", "This job does not exist or has expired.")
        return JobCancelled(job_id=job_id, status=JobStatus(old["status"]))

    @v1.post(
        "/jobs/{job_id}/replay",
        operation_id="replayJob",
        status_code=202,
        responses={202: {"model": JobCreated, "description": "Replay job queued (or the one already made)"}}
        | {401: ERR, 404: ERR, 429: ERR},
    )
    async def replay_job(job_id: str, caller: LoggedIn, x_earthgrep_client: ClientHeader) -> JobCreated:
        """Show results again: a job that sends an old message's results (round, show, labels, fresh images) as
        events again, from the saved chat, without the model. Poll it like any job; one replay per job for 24 h."""
        agent = await chats_().message_for_job(job_id)
        if agent is None or await chats_().get_chat(agent.chat_id, caller.user_id) is None:
            raise ApiError(404, "not_found", "This job does not exist or was deleted.")
        key = f"replay:{job_id}"
        old = await r.get(key)
        meta = await store.get_meta(r, old.decode()) if old else None
        if meta is not None and meta.get("user_id") == caller.user_id and meta["status"] != "failed":
            return JobCreated.model_validate(_created(meta))
        wait = await ratelimit.hit(r, f"rl:replay:u:{caller.user_id}", REPLAYS_PER_HOUR, 3600)
        if wait is not None:
            raise ApiError(429, "rate_limited", f"Too many reloads. Try again in {wait} s.", retry_after_s=wait)
        new_id = uuid.uuid4().hex
        meta = await store.create_job(
            r, job_id=new_id, session_id=caller.session_id, user_id=caller.user_id,
            conversation_id=str(agent.chat_id), client_msg_id=str(uuid.uuid4()), text="",
            options={"replay_of": job_id},
        )  # fmt: skip
        await r.set(key, new_id, ex=store.JOB_TTL_S)
        await do_enqueue(new_id)
        log.info("replay queued", extra={"job_id": new_id, "of_job": job_id})
        return JobCreated.model_validate(_created(meta))

    @v1.get("/steps/{step_id}", operation_id="getStep", responses=v2_err)
    async def get_step(step_id: uuid.UUID, caller: LoggedIn) -> StepDetail:
        """The full input and output of one process step (tool_start / tool_end events carry its step_id)."""
        step = await chats_().get_step(step_id)
        if step is None or step.user_id != caller.user_id:
            raise ApiError(404, "not_found", "This step does not exist.")
        return StepDetail(step=step)

    file_headers = {"X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
                    "Cache-Control": "private, no-store"}  # fmt: skip
    binary = {"schema": {"type": "string", "format": "binary"}}

    @v1.get(
        "/chats/{chat_id}/files/{file_id}",
        operation_id="getChatFile",
        response_class=Response,
        responses={
            200: {
                "description": "The file, as an attachment (Content-Disposition carries its name)",
                "content": {"application/pdf": binary, "text/csv": binary, "application/geo+json": binary},
            },
            401: ERR,
            404: ERR,
        },
    )
    async def get_chat_file(chat_id: uuid.UUID, file_id: uuid.UUID, caller: LoggedIn) -> Response:
        """A file the agent wrote in this chat (make_file: PDF report, CSV, GeoJSON); `file` events carry its url.
        Always an attachment, never sniffed, sandboxed. Other users' or deleted chats: 404."""
        found = await chats_().get_file(file_id, caller.user_id)
        if found is None or found[0].chat_id != chat_id:
            raise ch.not_found("This file")
        f, content = found
        name = re.sub(r"[^A-Za-z0-9._-]", "_", f.name)[:120] or "earthgrep"
        headers = file_headers | {"Content-Disposition": f'attachment; filename="{name}"'}
        return Response(content, media_type=f.media_type, headers=headers)

    def api_keys_() -> ak.ApiKeyStore:
        if v1.state.api_keys is None:
            raise ApiError(503, "accounts_unavailable", "Accounts are not available right now. Try again later.")
        return v1.state.api_keys

    agent_api.install(v1, settings=settings, redis=r, enqueue=do_enqueue, keys=api_keys_, chats=chats_)
    ops_status.install(v1, settings=settings, current_caller=current_caller, source=ops_source)

    # assessor mode (docs/assessor/CONTRACT.md): reviews in Postgres when there is one (set in lifespan), else memory
    v1.state.assessor_reviews = assessor_reviews or arev.MemoryReviews()
    release = assessor_release or arel.from_settings(
        settings.assessor_dir, settings.assessor_s3, settings.assessor_s3_region, settings.assessor_cache_dir,
        settings.assessor_photo_cache_mb,
    )  # fmt: skip
    claude = assessor_claude or ClaudeAreaReader(settings.assessor_model, settings.assessor_llm_timeout_s)
    checker = assessor_checker or AiChecker(settings.assessor_check_model, settings.assessor_check_timeout_s)
    asvc = assessor.install(
        v1, release=release, reviews=lambda: v1.state.assessor_reviews, claude=claude, checker=checker
    )
    v1.state.assessor = asvc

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
