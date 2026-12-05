"""ComicMaker backend — FastAPI.

Areas, one router each:

  projects  projects, the wizard's memory, episodes
  skills    the shipped originals and the user's editable copies
  derive    the views that are recomputed and never stored (preview, compile)
  stages    the stage runner — status and run
  providers the model endpoints the runner calls (this file)
"""

from __future__ import annotations

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import bible, events, favorites, history, illustration, projects, providers, skills, verify
from .derive.router import router as derive_router
from .stages.router import router as stages_router
from fastapi_mcp import FastApiMCP

app = FastAPI(title="ComicMaker", version="0.3.0")

# The Vite dev server may land on a different port (5173 in use -> 5174). Any
# localhost origin is fine for a local tool, so match the host, not one port.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173"],
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(projects.router)
app.include_router(bible.router)
app.include_router(derive_router)
app.include_router(stages_router)
app.include_router(illustration.router)
app.include_router(favorites.router)
app.include_router(verify.router)
# NOTE: the MCP mount lives at the bottom of this file, after the last
# @app.* route — see MCP_MOUNT there.


# ------------------------------------------------------------------- history
def _project_root(slug: str):
    root = projects.PROJECTS / slug
    if not (root / "project.json").is_file():
        raise HTTPException(404, f"no project {slug!r}")
    return root


@app.get("/api/projects/{slug}/history", operation_id="projects_history_list")
def list_history(slug: str, stage: str | None = None) -> list[dict]:
    return history.list_snapshots(_project_root(slug), stage)


@app.post("/api/projects/{slug}/history/{sid}/restore", operation_id="projects_history_restore")
def restore_history(slug: str, sid: str) -> dict:
    try:
        return history.restore(_project_root(slug), sid)
    except FileNotFoundError:
        raise HTTPException(404, f"no snapshot {sid}")


@app.get("/api/info", operation_id="api_info")
def info() -> dict:
    return {
        "ok": True,
        "version": app.version,
        "projects_dir": str(projects.PROJECTS),
        "skills_origin": str(skills.ORIGIN),
        "skills_edited": str(skills.EDITED),
        "preflight": skills.preflight(),
    }


@app.get("/api/health", operation_id="api_health")
def health() -> dict:
    """Is this install ready to draw a page? The UI asks before showing stages."""
    pf = skills.preflight()
    return {
        "ok": pf["ok"],
        "version": app.version,
        "preflight": pf,
    }


# --------------------------------------------------------------------- skills
@app.get("/api/skills", operation_id="skills_list")
def list_skills() -> list[dict]:
    return [a.__dict__ for a in skills.list_assets()]


@app.get("/api/skills/asset", operation_id="skills_get_asset")
def get_skill(path: str) -> dict:
    try:
        return skills.read_asset(path)
    except FileNotFoundError:
        raise HTTPException(404, f"no asset {path}")


class SkillWrite(BaseModel):
    content: str


@app.put("/api/skills/asset", operation_id="skills_put_asset")
def put_skill(path: str, body: SkillWrite) -> dict:
    try:
        return skills.edit_asset(path, body.content)
    except FileNotFoundError:
        raise HTTPException(404, f"no asset {path}")


@app.post("/api/skills/rollback", operation_id="skills_rollback")
def rollback(path: str) -> dict:
    return skills.rollback_asset(path)


@app.post("/api/skills/rollback-all", operation_id="skills_rollback_all")
def rollback_all() -> dict:
    return skills.rollback_all()


# ------------------------------------------------------------------ providers
@app.get("/api/providers", operation_id="providers_list")
def get_providers() -> dict:
    """Every slot (keys stripped) plus the model catalogue, favourites and active."""
    return {"providers": providers.public(), **providers.catalog()}


class ProviderIn(BaseModel):
    id: str
    kind: str = "openai-compatible"
    label: str | None = None
    base_url: str
    api_key: str | None = None
    models: dict | None = None
    supports_json_mode: bool | None = None


@app.put("/api/providers", operation_id="providers_put")
def put_provider(body: ProviderIn) -> dict:
    return providers.upsert(body.model_dump(exclude_none=True))


class ProviderTest(BaseModel):
    stage: str | None = None
    provider_id: str | None = None
    model: str | None = None


@app.post("/api/providers/test", operation_id="providers_test")
def test_provider(body: ProviderTest) -> dict:
    """One tiny round trip, so a bad key or url is found here, not mid-pipeline."""
    try:
        reply = providers.chat(
            [{"role": "user", "content": "Reply with the single word: ready"}],
            stage=body.stage,
            provider_id=body.provider_id,
            model=body.model,
            temperature=0,
        )
        return {"ok": True, "reply": reply.strip()[:120]}
    except providers.ProviderError as e:
        return {"ok": False, "error": str(e)}


class RefreshIn(BaseModel):
    provider_id: str | None = None


@app.post("/api/providers/models", operation_id="providers_refresh_models")
def refresh_models(body: RefreshIn | None = None) -> dict:
    """Re-read the model list from a provider (or from every configured one)."""
    providers.refresh(body.provider_id if body else None)
    return {"providers": providers.public(), **providers.catalog()}


@app.get("/api/models", operation_id="models_list")
def get_models(provider: str | None = None) -> dict:
    return providers.catalog(provider)


class ModelFavorite(BaseModel):
    provider: str
    model: str
    on: bool | None = None


@app.post("/api/models/favorite", operation_id="models_favorite")
def model_favorite(body: ModelFavorite) -> dict:
    providers.toggle_favorite(body.provider, body.model, body.on)
    return providers.catalog()


class ModelSelect(BaseModel):
    provider: str
    model: str


@app.post("/api/models/select", operation_id="models_select")
def model_select(body: ModelSelect) -> dict:
    providers.select_model(body.provider, body.model)
    return providers.catalog()


# ------------------------------------------------------------------- live feed
@app.get("/api/projects/{slug}/events", operation_id="projects_events")
def project_events(slug: str):
    """Every change to this project, as it happens: stage start/end and writes.

    One stream per open browser tab. An agent driving /mcp and a person clicking
    in the UI land here identically, which is what lets you watch the agent work
    without a refresh.
    """
    root = projects.PROJECTS / slug
    if not (root / "project.json").is_file():
        raise HTTPException(404, f"no project {slug!r}")
    return StreamingResponse(
        events.stream(slug),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            # stops a proxy from buffering the stream into useless chunks
            "X-Accel-Buffering": "no",
        },
    )


# ---------------------------------------------------------------------- MCP
# Every route above is also an MCP tool, served from this same process at /mcp
# (Streamable HTTP). The web UI keeps its own REST surface; an agent — OpenCode,
# Claude Code, anything that speaks MCP — drives the same files through here.
#
# This block must stay at the bottom of the file: the tool list is built from the
# routes that exist when FastApiMCP is constructed, so a route declared after it
# silently misses the MCP surface (that already happened once — the whole
# providers/models/skills area was invisible). fastapi-mcp talks to the app over
# ASGI, so a tool call costs no extra HTTP hop.
#
# Version pins matter: fastapi-mcp 0.4.x runs on the official mcp SDK 1.x. With
# mcp 2.x installed the mount imports but every call fails, so mcp is pinned in
# requirements.txt.
MCP_MOUNT = "/mcp"
mcp_server = FastApiMCP(
    app,
    name="ComicMaker",
    description=(
        "ComicMaker - turn an approved novel source into MOSS-Image manga "
        "manuscript prompts. Read state, run a stage, retake, compile previews, "
        "read artifacts, restore history."
    ),
    describe_all_responses=True,
    describe_full_response_schema=False,
    exclude_operations=["api_health", "api_info"],
)
mcp_server.mount_http(mount_path=MCP_MOUNT)
