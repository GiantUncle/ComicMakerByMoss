"""Stage endpoints — status, review, run and retake."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from .. import skills
from . import runner

router = APIRouter(prefix="/api/stages", tags=["stages"])


def _stage_failure(slug: str, ep: str | None, stage: str,
                   exc: Exception) -> dict:
    """A stage failure is data, not a protocol error.

    The full issue list is one call away in issues_explain; this result points
    there instead of truncating the error into an HTTP detail string.
    """
    return {
        "ok": False,
        "stage": stage,
        "error": {
            "type": "validation_failed",
            "message": str(exc),
            "retry": False,
        },
        "issues": [{
            "level": "error", "code": "stage.failed", "where": stage,
            "page": None, "domain": "system", "message": str(exc),
        }],
        "next_action": {"tool": "issues_explain",
                        "args": {"slug": slug, "ep": ep}},
    }


# --------------------------------------------------------------- write lease
# A stage run is minutes long and touches every file of a stage. Two writers on
# the same episode — the browser and an agent driving /mcp — would silently
# overwrite each other, so a write takes a lease on (slug, episode) and the
# second caller is told who holds it. Reads never take a lease.
_LEASES: dict[tuple[str, str], asyncio.Lock] = {}
_HOLDERS: dict[tuple[str, str], str] = {}


@asynccontextmanager
async def _lease(slug: str, episode: str | None, actor: str):
    key = (slug, episode or "")
    lock = _LEASES.setdefault(key, asyncio.Lock())
    if lock.locked():
        raise HTTPException(409, {
            "detail": "busy",
            "holder": _HOLDERS.get(key, "ui"),
            "episode": key[1],
            "hint": "wait for it to finish, or read it with stages_review",
        })
    await lock.acquire()
    _HOLDERS[key] = actor
    try:
        yield
    finally:
        _HOLDERS.pop(key, None)
        lock.release()


@router.get("", operation_id="stages_status")
def list_stages(slug: str, episode: str | None = None) -> list[dict]:
    try:
        return runner.status(slug, episode)
    except runner.StageError as e:
        raise HTTPException(404, str(e))


@router.get("/contract", operation_id="stages_contract")
def stage_contract(stage: str) -> dict:
    """The rules for one stage, as text an agent can read before running it.

    A model left to "just write a conti" writes whatever it likes; the skill
    contract is what keeps the output in a form the later deterministic stages
    can build on. This returns the contract itself plus the routine around it —
    run, check, and re-run with the errors as feedback until they are gone —
    so the loop an agent follows is the same one a person follows in the UI.
    """
    st = runner.registry.BY_ID.get(stage)
    if st is None:
        raise HTTPException(404, f"unknown stage {stage!r}")
    try:
        contract = (skills.read_asset(f"{st.id}/SKILL.md").get("content") or "").strip()
    except Exception:                                     # pragma: no cover
        contract = ""
    if not contract and st.mode == "deterministic":
        contract = ("Deterministic stage. It has no model contract and no separate "
                    "skill; it is derived inside the step that writes its input.")
    craft = {}
    for name in st.craft:
        try:
            craft[name] = (skills.read_asset(f"{st.id}/{name}").get("content") or "").strip()
        except Exception:                                 # pragma: no cover
            craft[name] = ""
    return {
        "stage": stage,
        "n": st.n,
        "scope": st.scope,
        "mode": st.mode,
        "per_block": st.per_block,
        "produces": list(st.produces),
        "requires": list(st.requires),
        "gate": st.gate,
        "contract": contract,
        "craft": craft,
        "routine": [
            f"read the contract for {stage} above",
            f"run stage {stage} (stages_run), scoped with pages/cuts when only part is wrong",
            "verify with verify_run",
            "errors: re-run with the errors verbatim as the feedback note, up to a few times",
            "still failing: stop and report the errors rather than writing something unchecked",
        ],
    }


@router.get("/review", operation_id="stages_review")
def review_stage(slug: str, stage: str, episode: str | None = None, block: int = 1) -> dict:
    """The stage's current output and its validation — the screen to decide a retake."""
    if not stage or stage == "undefined":
        raise HTTPException(400, "stage is required")
    try:
        return runner.review(slug, stage, ep=episode, block=block)
    except runner.StageError as e:
        raise HTTPException(404, str(e))


class RunIn(BaseModel):
    slug: str
    stage: str
    episode: str | None = None
    block: int = 1
    dry: bool = False
    # a retake: a note, and the scope to redo
    feedback: str | None = None
    pages: list[int] | None = None
    ids: list[str] | None = None
    cuts: list[dict] | None = None     # [{"page": 2, "n": 3}, ...]
    episode_pages: int | None = None
    actor: str = "ui"                  # "ui" = the web UI; "mcp:<client>" = an agent
    # an agent driving this stage IS the model: dry=true returns the prompt,
    # then the agent writes the reply and calls again with reply=<text>. When
    # reply is present the runner uses it as the model's answer, so no external
    # LLM API is needed for agent-driven stages.
    reply: str | None = None


class RetakeIn(BaseModel):
    slug: str
    stage: str
    episode: str | None = None
    block: int = 1
    feedback: str = Field(default="", description="what to change")
    pages: list[int] | None = None      # stage 5/6/7: which pages
    ids: list[str] | None = None        # stage 3/4: which characters
    cuts: list[dict] | None = None      # stage 6/7: which panels — [{"page", "n"}]
    episode_pages: int | None = None
    actor: str = "ui"
    reply: str | None = None


@router.post("/run", operation_id="stages_run")
async def run_stage(body: RunIn) -> dict:
    # run_in_threadpool, not a plain call: the runner blocks for minutes, and
    # blocking the event loop would starve the SSE feed (P3) and every read.
    caller = _reply_caller(body.reply)
    async with _lease(body.slug, body.episode, body.actor):
        try:
            return await run_in_threadpool(
                runner.run,
                body.slug, body.stage, ep=body.episode, block=body.block,
                dry=body.dry, feedback=body.feedback, pages=body.pages,
                ids=body.ids, cuts=body.cuts, episode_pages=body.episode_pages,
                actor=body.actor, caller=caller,
            )
        except runner.StageError as e:
            return _stage_failure(body.slug, body.episode, body.stage, e)


def _reply_caller(reply: str | None):
    """When an agent drives a stage, it IS the model: dry=true returns the
    prompt, then the agent calls again with reply=<its answer>. This wraps the
    answer as the `caller` the runner expects, so providers.chat is never
    called for agent-driven stages.

    The caller returns the same reply every time: the repair loop is instant
    (no network call), so 8 attempts with the same reply cost nothing and the
    runner raises with the full error list for the agent to fix."""
    if reply is None:
        return None
    def caller(stage_id: str, system: str, user: str) -> str:
        return reply
    return caller


@router.post("/retake", operation_id="stages_retake")
async def retake_stage(body: RetakeIn) -> dict:
    """Re-run a stage, scoped. Same path as a run, with a note and a target."""
    if not (body.feedback.strip() or body.pages or body.ids or body.cuts):
        raise HTTPException(400, "a retake needs a note, pages, ids or cuts to act on")
    caller = _reply_caller(body.reply)
    async with _lease(body.slug, body.episode, body.actor):
        try:
            return await run_in_threadpool(
                runner.run,
                body.slug, body.stage, ep=body.episode, block=body.block,
                feedback=body.feedback or None, pages=body.pages, ids=body.ids,
                cuts=body.cuts, episode_pages=body.episode_pages, actor=body.actor,
                caller=caller,
            )
        except runner.StageError as e:
            return _stage_failure(body.slug, body.episode, body.stage, e)


class RetakeCutIn(BaseModel):
    slug: str
    episode: str
    page: int
    panel: int
    feedback: str = ""
    actor: str = "ui"


@router.post("/retake-cut", operation_id="stages_retake_cut")
async def retake_cut(body: RetakeCutIn) -> dict:
    """Retake one cut: rewrite that panel's conti, then rebuild sheet+prompt for that page."""
    async with _lease(body.slug, body.episode, body.actor):
        try:
            def _rebuild(page: int) -> dict:
                conti = runner.run(
                    body.slug, "manga-4-conti", ep=body.episode,
                    cuts=[{"page": page, "n": body.panel}],
                    feedback=body.feedback or None, actor=body.actor,
                )
                plan = runner.run(body.slug, "manga-6-page-plan", ep=body.episode,
                                  actor=body.actor)
                sheet = runner.run(body.slug, "manga-5-layout", ep=body.episode,
                                   pages=[page], actor=body.actor)
                # the prompt is compiled from the conti + sheet by the image
                # tool; there is no stored art/prompt stage to rebuild here
                return {"conti": conti, "plan": plan, "sheet": sheet}

            return await run_in_threadpool(_rebuild, body.page)
        except runner.StageError as e:
            return _stage_failure(body.slug, body.episode, "manga-4-conti", e)


class RetemplateIn(BaseModel):
    slug: str
    episode: str
    page: int
    layout: dict
    actor: str = "ui"


@router.post("/retemplate", operation_id="stages_retemplate")
async def retemplate(body: RetemplateIn) -> dict:
    """Swap a page's layout template and rebuild it (the conti is the source)."""
    async with _lease(body.slug, body.episode, body.actor):
        try:
            return await run_in_threadpool(
                runner.retemplate, body.slug, body.episode, body.page, body.layout,
                body.actor,
            )
        except runner.StageError as e:
            return _stage_failure(body.slug, body.episode, "manga-5-layout", e)


class PlanTemplateIn(BaseModel):
    slug: str
    episode: str
    page: int
    template_id: str
    actor: str = "ui"


@router.post("/plan-template", operation_id="stages_plan_template")
async def plan_template(body: PlanTemplateIn) -> dict:
    """Set a page's layout template in the episode plan (stage 5)."""
    async with _lease(body.slug, body.episode, body.actor):
        try:
            return await run_in_threadpool(
                runner.retemplate_plan, body.slug, body.episode, body.page,
                body.template_id, body.actor,
            )
        except runner.StageError as e:
            return _stage_failure(body.slug, body.episode,
                                  "manga-6-page-plan", e)


class OrchestrateIn(BaseModel):
    slug: str
    episode: str | None = None
    from_n: int = 1
    to_n: int = 9
    actor: str = "ui"


@router.post("/orchestrate", operation_id="stages_orchestrate")
async def orchestrate(body: OrchestrateIn) -> dict:
    """Run the whole table in order for one episode, stopping where a human must."""
    async with _lease(body.slug, body.episode, body.actor):
        try:
            return await run_in_threadpool(
                runner.orchestrate, body.slug, body.episode,
                from_n=body.from_n, to_n=body.to_n, actor=body.actor,
            )
        except runner.StageError as e:
            return _stage_failure(body.slug, body.episode, "orchestrate", e)
