"""Agent worker settings (docs/ms2/agent-contracts.md, "Agent worker"). Budget names are the contract's, unprefixed."""

import socket
from pathlib import Path
from typing import Literal

from pydantic import Field

from earthgrep.agent_schemas import LR_CLIENT_TIMEOUT_S, MESSAGE_BUDGET_USD, MESSAGE_WALL_S, WRAP_UP_S
from earthgrep.config import Settings


class AgentSettings(Settings):
    agent_model: str = Field("claude-sonnet-5-5", validation_alias="AGENT_MODEL")
    # Checked with the Models API on 20 Oct 2026: claude-haiku-5-5 is listed (created 7 Oct 2026). If the API ever
    # answers 404 for it, the harness falls back to vision_fallback_model for the rest of the job.
    vision_model: str = Field("claude-haiku-5-5", validation_alias="VISION_MODEL")
    vision_fallback_model: str = "claude-haiku-4-5"
    agent_effort: Literal["low", "medium", "high"] = Field("medium", validation_alias="AGENT_EFFORT")
    # Server-side refusal fallback ("default" routes by refusal category); "off" sends no fallback parameter.
    agent_fallbacks: Literal["default", "off"] = Field("default", validation_alias="AGENT_FALLBACKS")

    # Budgets per job, enforced in code (harness.Budget)
    max_steps: int = Field(40, ge=3, validation_alias="AGENT_MAX_STEPS")  # orchestrator Messages API calls
    max_images: int = Field(300, ge=0, validation_alias="AGENT_MAX_IMAGES")  # chips sent to any model
    max_usd: float = Field(1.0, gt=0, validation_alias="AGENT_MAX_USD")
    timeout_s: float = Field(420, gt=30, validation_alias="AGENT_TIMEOUT_S")
    result_cap: int = Field(100, ge=1, le=100, validation_alias="RESULT_CAP")

    inflight_limit: int = Field(40, ge=1, validation_alias="CLAUDE_INFLIGHT_LIMIT")  # Redis claude:inflight, all VMs
    worker_jobs: int = Field(4, ge=1, validation_alias="AGENT_WORKER_JOBS")  # jobs in parallel per worker process
    # chips fetched at once per job. 16 since JPEG chips (29 Oct 2026, docs/imagery.md "Speed of image checks"): with
    # 16 Haiku calls and 32 NAIP read threads, 500 checks take ~57 s on an App VM (100 s at 8 with PNG chips).
    # With EARTHGREP_IMAGERY_BACKEND=pc_tiler use 4.
    vision_concurrency: int = Field(16, ge=1, validation_alias="AGENT_VISION_CONCURRENCY")
    # vision model calls at once per job, separate from the chip limit: a chip slot is freed as soon as its image is
    # read, so chips keep flowing while Haiku answers (100 result checks + 20-40 seed checks per job since 20 Oct).
    vision_llm_concurrency: int = Field(16, ge=1, validation_alias="AGENT_VISION_LLM_CONCURRENCY")
    web_max_uses: int = Field(4, ge=0)  # per orchestrator request, for web_search and web_fetch each
    chip_px: int = Field(512, ge=128, le=1024)
    # v2 check: chips wider than chip_wide_m are fetched at chip_px_wide, so a 2 km NAIP chip shows 1.95 m pixels
    # instead of 3.9 m; a coarse source (Sentinel-2) is shrunk back to chip_px before Haiku (no detail to gain).
    chip_px_wide: int = Field(1024, ge=128, le=1024, validation_alias="AGENT_CHIP_PX_WIDE")
    chip_wide_m: float = Field(1000.0, gt=0, validation_alias="AGENT_CHIP_WIDE_M")
    worker_name: str = Field(default_factory=socket.gethostname, validation_alias="EG_VM_NAME")  # in query_runs
    # Deploys: on SIGTERM the worker takes no new job and waits up to drain_s for running ones (arq
    # job_completion_wait); compose's stop_grace_period for `agents` must be longer (infra/compose/aws-app.yml).
    drain_s: int = Field(300, ge=0, validation_alias="AGENT_DRAIN_S")
    store: str | None = None  # EARTHGREP_STORE: gs://earthgrep-dev-layers on the VMs -> traces go to <store>/traces/
    trace_dir: Path = Path("data/traces")
    # EARTHGREP_LEDGER_SPOOL_DIR: llm_calls rows that could not be inserted wait here (JSON lines) for the cron
    ledger_spool_dir: Path = Path("data/ledger-spool")  # EARTHGREP_TRACE_DIR: where traces go without a gs:// store
    fakes: bool = False  # EARTHGREP_FAKES=1: scripted LLM + fake tools + fake search (make up, e2e test)

    # ---- search agent v2 (contract P08, docs/agent/CONTRACTS.md). Only where AGENT_HARNESS=v2 (dev stack) ----
    agent_harness: Literal["ms2", "v2"] = Field("ms2", validation_alias="AGENT_HARNESS")
    # Streamed thinking: the API returns a readable summary only with display "summarized" ("omitted" = empty).
    thinking_display: Literal["summarized", "omitted"] = Field("summarized", validation_alias="AGENT_THINKING_DISPLAY")
    process_detail: Literal["full", "summary"] = Field("full", validation_alias="AGENT_PROCESS_DETAIL")  # tool output
    show_cost: bool = Field(True, validation_alias="AGENT_SHOW_COST")  # cost per message in the app
    message_wall_s: float = Field(MESSAGE_WALL_S, gt=0, validation_alias="AGENT_MESSAGE_WALL_S")  # G7 stop
    wrap_up_s: float = Field(WRAP_UP_S, gt=0, validation_alias="AGENT_WRAP_UP_S")  # G7 wrap up
    message_budget_usd: float = Field(MESSAGE_BUDGET_USD, gt=0, validation_alias="AGENT_MESSAGE_BUDGET_USD")
    web_search_max_uses: int = Field(50, ge=0, validation_alias="AGENT_WEB_SEARCH_MAX_USES")  # high: never binds
    haiku_concurrency: int = Field(16, ge=1, validation_alias="AGENT_HAIKU_CONCURRENCY")  # check calls at once
    # check: a feature spanning fewer effective pixels than this caps the label at +-0.5 (v2.checker.cap_label, E3)
    check_coarse_px: float = Field(5.0, gt=0, validation_alias="AGENT_CHECK_COARSE_PX")
    # check: an example from OSM / Wikidata / a geocoded web place that Haiku calls unsure on a coarse image
    # (Sentinel-2) counts as likely_yes (+0.5), so it can seed the search (v2.tools.checking.lenient, Linus 30 Oct)
    check_lenient_examples: bool = Field(True, validation_alias="AGENT_CHECK_LENIENT_EXAMPLES")
    # check: Haiku unsure on an image it calls censored (pixelated site): one more look at twice the width (E1, 10 Nov)
    check_censored_retry: bool = Field(True, validation_alias="AGENT_CHECK_CENSORED_RETRY")
    # find_examples(osm): ask for 3x the candidates and keep the ones nearest the card's typical size (E2, 10 Nov).
    # Off: the bisect showed it costs precision on solar, data centres and quarries (D38); the random sample's spread
    # of sizes is a feature. Opt-in for a lab that wants to try it on military-like concepts.
    examples_sized: bool = Field(False, validation_alias="AGENT_EXAMPLES_SIZED")
    lr_enabled: bool = Field(True, validation_alias="AGENT_LR")  # search(type="refine"); off = "not available"
    # change rounds: rank by the score change ("change") or by the score in the year the place must be the thing
    # ("thing"; POST /v1/change rank). "auto": gained by thing, lost by change. E5 (evals/change_rank.py, 10 Nov 2026,
    # Anthony's chat, top 20 per round, Haiku yes): gained rounds 31/60 by change vs 37/60 by thing (solar on farmland
    # 15 vs 20); the lost round 11 vs 11, but its top 10 8 vs 5. The two lists shared no place in any round.
    change_rank: Literal["auto", "change", "thing"] = Field("auto", validation_alias="AGENT_CHANGE_RANK")
    # POST /v1/lr: the search box answers within LR_DEADLINE_S (40 s); this is the agent's HTTP timeout for it
    lr_timeout_s: float = Field(LR_CLIENT_TIMEOUT_S, gt=0, validation_alias="AGENT_LR_TIMEOUT_S")
    polygon_enabled: bool = Field(False, validation_alias="AGENT_POLYGONS")  # set_polygon; off = "not supported yet"
    # look: images the agent may see itself per message (within max_images), LOOK_PER_CALL per call (v2/tools/look.py)
    look_max_images: int = Field(20, ge=0, validation_alias="AGENT_LOOK_MAX_IMAGES")
