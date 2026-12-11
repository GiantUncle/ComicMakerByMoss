"""ComicMaker backend — FastAPI.

Areas, one router each:

  projects  projects, the wizard's memory, episodes
  skills    the shipped originals and the user's editable copies
  derive    the views that are recomputed and never stored (preview, compile)
  stages    the stage runner — status and run
  providers the model endpoints the runner calls (this file)
"""

from __future__ import annotations

import threading

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import bible, events, favorites, guide, history, illustration, pages, patterns, projects, skills, verify
from . import assessment
from .derive.router import router as derive_router
from .stages.router import router as stages_router
from fastapi_mcp import FastApiMCP

app = FastAPI(title="ComicMaker", version="0.3.0")

# an agent (or a script) writes the project straight to disk; the live feed
# must still see it, so a background thread watches the project files
threading.Thread(
    target=events.watch_projects, args=(projects.PROJECTS,), daemon=True, name="project-watch"
).start()

# The Vite dev server may land on a different port (5173 in use -> 5174). Any
# localhost origin is fine for a local tool, so match the host, not one port.
app.add_middleware(
    CORSMiddleware,
    # a local tool: any browser origin may call it (Vite may land on another
    # port, and the user may open the app from a LAN address).
    allow_origins=["*"],
    allow_origin_regex=r"https?://.*",
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(projects.router)
app.include_router(assessment.router)
app.include_router(pages.router)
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


# -------------------------------------------------------------------- guide
@app.get("/api/guide", operation_id="mcp_guide")
def mcp_guide() -> dict:
    """How to drive this pipeline through MCP - read this first.

    Every need of an agent has a tool here: to know something, read it with a
    tool; to change something, run the tool that owns it. Opening project
    files on disk is never the way - if a tool for a need is missing, the tool
    surface is what gets fixed, not worked around.
    """
    return guide.GUIDE


@app.get("/api/patterns", operation_id="patterns_list")
def patterns_list(panel_count: int | None = None, orientation: str | None = None,
                  page_type: str | None = None, reading: str = "rtl") -> dict:
    """The cut pattern pool: reference layout arrangements + staging patterns.

    Layout patterns come from the shipped reference catalog (panel count,
    orientation, dominant cut, reading order) - search them before choosing
    or changing a template. Staging patterns are distilled entity
    arrangements inside one cut (narration-first insert, two-shot balloon,
    closeup beside-head, top-down stack, SFX-with-source): starting points
    to adapt, judged by the validator like everything else. Inventing a
    layout id is still forbidden; patterns only name what already exists.
    """
    return patterns.pattern_pool(panel_count, orientation, page_type, reading)


# --------------------------------------------------------------------- skills

@app.get("/api/skills", operation_id="skills_list")
def list_skills() -> list[dict]:
    return [
        {"path": a.path, "kind": a.kind, "edited": a.edited, "bytes": a.bytes}
        for a in skills.list_assets()
    ]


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
        "read artifacts, restore history. "
        "Protocol: all project work (read/search/simulate/write) via MCP tools "
        "only - read mcp_guide session_protocol + fixing_errors first, quote "
        "only fresh verify_run counts, simulate candidates before applying, "
        "zero errors is the target."
    ),
    describe_all_responses=True,
    describe_full_response_schema=False,
    exclude_operations=["api_health", "api_info"],
)
mcp_server.mount_http(mount_path=MCP_MOUNT)
