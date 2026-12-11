"""Verification as a first-class step — the scripts an agent can run itself.

The pipeline's promise is that a stage is not done until the checks pass, and
that whoever does the work runs them. `tools/check_episode.py` and
`tools/audit_artwork.py` are the whole proof, exposed as one endpoint.

A checker that crashes is not a clean report: its failure becomes a real
`verify.checker-failed` error and the totals never fall back to 0/0.

`/explain` is the guidance surface: every issue is paired with the value that
broke the rule and the MCP calls that repair it. `/rules` is the catalogue.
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


def _collect(slug: str, ep: str | None) -> dict:
    episode = _run("check_episode.py", slug, ep)
    problems: list[str] = []
    totals = {"errors": 0, "warnings": 0}
    domains: dict[str, dict[str, int]] = {}
    detail: dict = {}
    every: list[dict] = []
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
        every.extend(issues)
        for i in issues:
            d = i.get("domain") or "conti"
            slot = domains.setdefault(d, {"errors": 0, "warnings": 0})
            if (i.get("severity") or i.get("level")) == "error":
                slot["errors"] += 1
            else:
                slot["warnings"] += 1
    return {"problems": problems, "totals": totals, "domains": domains,
            "detail": detail, "issues": every}


def _explain(slug: str, ep: str | None, issues: list[dict]) -> dict:
    if not ep:
        return {"groups": [], "next": None, "explained": [],
                "missing_rules": []}
    try:
        from .validation import explain
        return explain.explain_issues(slug, ep, issues)
    except Exception as exc:  # never turn a guidance failure into a crash
        return {"groups": [], "next": None, "explained": [],
                "missing_rules": [], "note": f"explain failed: {exc}"}


@router.post("", operation_id="verify_run")
def verify_run(slug: str, ep: str | None = None) -> dict:
    """Run both checks for one project/episode and return structured issues.

    Every issue carries `level`, `code`, `page` and `domain`. Errors also
    carry `why` (the observed value vs the required one), `fix_short` and
    `rule_ref`; the full explanation is `issues_explain`.

    Protocol: read mcp_guide session_protocol + fixing_errors first; all
    project work via MCP only; quote counts only from this fresh call;
    'no registered error' is not 'no visual problem'.
    """
    from . import projects as _projects

    if not (_projects.PROJECTS / slug / "project.json").is_file() and not Path(slug).is_dir():
        raise HTTPException(404, f"no project {slug!r}")
    got = _collect(slug, ep)
    explanation = _explain(slug, ep, got["issues"])
    by_key = {e["key"]: e for e in explanation.get("explained") or []}
    for issue in got["issues"]:
        key = f"{issue.get('code')}@{issue.get('where')}"
        e = by_key.get(key)
        if not e:
            continue
        issue["why"] = e.get("why")
        issue["status"] = e.get("status")
        issue["explanation_key"] = key
        fixes = e.get("fix") or []
        issue["fix_short"] = (fixes[0].get("edit") or fixes[0].get("when")
                              or fixes[0].get("tool")) if fixes else None

    return {
        "slug": slug,
        "ep": ep,
        "ok": got["totals"]["errors"] == 0 and not got["problems"],
        "error_count": got["totals"]["errors"],
        "warning_count": got["totals"]["warnings"],
        "problems": got["problems"],
        "domains": got["domains"],
        "groups": explanation.get("groups") or [],
        "next": explanation.get("next"),
        "missing_rules": explanation.get("missing_rules") or [],
        "parts": got["detail"],
    }


@router.post("/explain", operation_id="issues_explain")
def issues_explain(slug: str, ep: str, codes: str | None = None,
                   pages: str | None = None) -> dict:
    """Why each issue exists and the MCP calls that repair it.

    `codes` and `pages` are comma-separated filters. Returns every issue -
    the list is never truncated; use the filters to narrow it.

    Protocol: carrier moves go through pages_place_candidates -> pages_try_move
    -> pages_put -> verify_run; never apply a candidate blindly, never declare
    unsatisfiable before trying coupled variables (see mcp_guide fixing_errors).
    """
    from . import projects as _projects

    if not (_projects.PROJECTS / slug / "project.json").is_file() and not Path(slug).is_dir():
        raise HTTPException(404, f"no project {slug!r}")
    got = _collect(slug, ep)
    issues = got["issues"]
    if codes:
        keep = {c.strip() for c in codes.split(",") if c.strip()}
        issues = [i for i in issues if str(i.get("code")) in keep]
    if pages:
        keep = {int(p) for p in pages.split(",") if p.strip().isdigit()}
        issues = [i for i in issues if i.get("page") in keep]
    result = _explain(slug, ep, issues)
    result["problems"] = got["problems"]
    result["groups"] = result.get("groups") or []
    return result


@router.get("/rules", operation_id="rules_list")
def rules_list() -> dict:
    """The validation-rule catalogue: every code and the fix workflow."""
    from .validation import explain
    return explain.rules_index()


@router.get("/rules/{code}", operation_id="rule_get")
def rule_get(code: str) -> dict:
    """One rule: invariant, evidence, fix path, never-list."""
    from .validation import rules
    return rules.rule_for(code)


@router.get("/workflow", operation_id="issue_workflow")
def issue_workflow() -> dict:
    """The fixed loop: verify -> explain -> fix -> rerun -> verify."""
    from .validation import explain
    return {"workflow": explain.WORKFLOW}
