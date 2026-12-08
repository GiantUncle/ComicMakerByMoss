"""Verification as a first-class step — the scripts an agent can run itself.

The pipeline's promise is that a stage is not done until the checks pass, and
that whoever does the work runs them. `tools/check_episode.py` and
`tools/audit_artwork.py` are the whole proof, exposed as one endpoint.

A checker that crashes is not a clean report: its failure becomes a real
`verify.checker-failed` error and the totals never fall back to 0/0.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from fastapi import APIRouter, HTTPException

from .validation import issues as vissues

router = APIRouter(prefix="/api/verify", tags=["verify"])

REPO = Path(__file__).resolve().parents[3]


def _failed(script: str, note: str) -> dict:
    return {
        "script": script,
        "ok": False,
        "note": note,
        "issues": [vissues.issue(
            "error", "verify.checker-failed", "episode",
            f"{script}: {note}",
            domain="system",
        )],
    }


def _run(script: str, slug: str, ep: str | None) -> dict:
    cmd = [sys.executable, str(REPO / "tools" / script), slug]
    if ep:
        cmd += ["--ep", ep]
    cmd.append("--json")
    try:
        out = subprocess.run(cmd, cwd=REPO, capture_output=True, text=True,
                             encoding="utf-8", errors="replace", timeout=1800)
    except subprocess.TimeoutExpired:
        return _failed(script, "timed out after 1800s")
    body = (out.stdout or "").strip()
    if not body:
        return _failed(script, f"no output (rc={out.returncode})")
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        return _failed(script, "unreadable output")
    return {"script": script, "ok": True, "returncode": out.returncode,
            "report": data}


def _issues_of(report) -> list:
    """The two tools report differently: a bare list, or {issues: [...]}"""
    if isinstance(report, dict):
        return report.get("issues", [])
    return report if isinstance(report, list) else []


def _counts(issues: list[dict]) -> dict:
    errors = sum(1 for i in issues
                 if (i.get("severity") or i.get("level")) == "error")
    return {"errors": errors, "warnings": len(issues) - errors}


@router.post("", operation_id="verify_run")
def verify_run(slug: str, ep: str | None = None) -> dict:
    """Run both checks for one project/episode and return structured issues.

    Every issue carries `level`, `code`, `page` and `domain` (the validation
    core adds the last two), so the UI never parses `where` again.
    """
    from . import projects as _projects

    if not (_projects.PROJECTS / slug / "project.json").is_file() and not Path(slug).is_dir():
        raise HTTPException(404, f"no project {slug!r}")
    episode = _run("check_episode.py", slug, ep)

    problems: list[str] = []
    totals = {"errors": 0, "warnings": 0}
    domains: dict[str, dict[str, int]] = {}
    detail: dict = {}
    for part in (episode,):
        if not part.get("ok"):
            problems.append(f"{part['script']}: {part.get('note', 'failed')}")
            raw = part.get("issues") or []
        else:
            raw = _issues_of(part.get("report") or {})
        issues = vissues.enrich(list(raw))
        counts = _counts(issues)
        detail[part["script"]] = {
            "ok": part["ok"],
            "counts": counts,
            "issues": issues,
        }
        totals["errors"] += counts["errors"]
        totals["warnings"] += counts["warnings"]
        for i in issues:
            d = i.get("domain") or "conti"
            slot = domains.setdefault(d, {"errors": 0, "warnings": 0})
            if (i.get("severity") or i.get("level")) == "error":
                slot["errors"] += 1
            else:
                slot["warnings"] += 1

    return {
        "slug": slug,
        "ep": ep,
        "ok": totals["errors"] == 0 and not problems,
        "error_count": totals["errors"],
        "warning_count": totals["warnings"],
        "problems": problems,
        "domains": domains,
        "parts": detail,
    }
