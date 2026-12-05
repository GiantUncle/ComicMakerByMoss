"""Verification as a first-class step — the scripts an agent can run itself.

The pipeline's promise is that a stage is not done until the checks pass, and
that whoever does the work runs them. Until now only a person at a terminal
could: `tools/check_episode.py` and `tools/audit_artwork.py`. Those two are the
whole proof, so they are exposed as one endpoint. An agent driving /mcp calls
it after every stage, reads the counts, and either moves on or feeds the errors
back as a retake note — which is the same loop the UI's retake box gives you.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException

router = APIRouter(prefix="/api/verify", tags=["verify"])

REPO = Path(__file__).resolve().parents[3]


def _run(script: str, slug: str, ep: str | None) -> dict:
    cmd = [sys.executable, str(REPO / "tools" / script), slug]
    if ep:
        cmd += ["--ep", ep]
    cmd.append("--json")
    try:
        out = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True, timeout=1800)
    except subprocess.TimeoutExpired:
        return {"script": script, "ok": False, "note": "timed out after 1800s"}
    body = (out.stdout or "").strip()
    if not body:
        return {"script": script, "ok": False,
                "note": f"no output (rc={out.returncode})", "stderr": (out.stderr or "")[-400:]}
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return {"script": script, "ok": False, "note": "unreadable output", "raw": body[:400]}
    return {"script": script, "ok": True, "returncode": out.returncode, "report": data}


@router.post("", operation_id="verify_run")
def verify_run(slug: str, ep: str | None = None) -> dict:
    """Run both checks for one project/episode and return the combined result.

    The report shape is the tools' own: a list of issues with severity, so
    errors can be handed straight back to a retake as feedback.
    """
    from . import projects as _projects

    if not (_projects.PROJECTS / slug / "project.json").is_file() and not Path(slug).is_dir():
        raise HTTPException(404, f"no project {slug!r}")
    episode = _run("check_episode.py", slug, ep)
    artwork = _run("audit_artwork.py", slug, ep)

    problems: list[str] = []
    for part in (episode, artwork):
        if not part.get("ok"):
            problems.append(f"{part['script']}: {part.get('note', 'failed')}")

    def counts(report: dict) -> dict:
        issues = report.get("issues", []) if isinstance(report, dict) else []
        return {
            "errors": sum(1 for i in issues if i.get("severity") == "error"),
            "warnings": sum(1 for i in issues if i.get("severity") != "error"),
        }

    totals = {"errors": 0, "warnings": 0}
    detail: dict = {}
    for part in (episode, artwork):
        report = part.get("report") or {}
        detail[part["script"]] = {"ok": part["ok"], "counts": counts(report),
                                 "issues": report.get("issues", [])[:40]}
        if part["ok"] and isinstance(report, dict):
            totals["errors"] += report.get("error_count", counts(report)["errors"])
            totals["warnings"] += report.get("warning_count", counts(report)["warnings"])

    return {
        "slug": slug,
        "ep": ep,
        "ok": totals["errors"] == 0 and not problems,
        "error_count": totals["errors"],
        "warning_count": totals["warnings"],
        "problems": problems,
        "parts": detail,
    }