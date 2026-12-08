"""Story assessment — the AI reads the novel before the project is set up.

Page count is a dramaturgical judgement, not a mechanical default: it depends on
the number of beats, the dialogue density, time shifts and where the episode
breaks. This tool asks a model for that judgement *with its reasons*, turns the
qualitative part (density, beat count) into a page band with a fixed formula so
two sessions judge the same way, validates the result against the hard
constraints (a multiple of four, 4..32 pages, a legal panel range), stores it at
`episodes/<ep>/source/assessment.json`, and can copy the accepted values into
`project.json`. The conti (stage 5) still owns the real page split.

The calibration lives in `manga-craft/templates/story-pacing.json`:

    target  = ceil4(chars / density.chars_per_page)
    floor   = ceil4(beat_count / 2)
    ceiling = min(32, ceil4(beat_count))
    recommended = min(max(target, floor), ceiling)
"""

from __future__ import annotations

import json
import math
import re
from datetime import date
from pathlib import Path

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import history
from .projects import PROJECTS, SLUG

REPO = Path(__file__).resolve().parents[3]
PACING = REPO / ".opencode" / "skills" / "manga-craft" / "templates" / "story-pacing.json"

router = APIRouter(prefix="/api", tags=["assessment"])

ASSESSMENT = "assessment.json"

SYSTEM = """You are the story editor of a manga production pipeline. You read the
provided Korean prose and decide how many manuscript pages this episode needs,
before any page has been drawn.

The tool measures the source for you: its character count and its dialogue
share fix the density (dialogue_heavy / balanced / action_description) and the
character budget. Your job is the qualitative part:

1. Count the distinct beats. A beat is one user-visible change: a demand, a
   refusal, a reveal, a reversal, a reaction that changes the emotional state, a
   location/time cut that carries new information. A paragraph is not a beat.
2. Page the beats into a breakdown of the chosen page count, one entry per page:
   what the page does, its page_type and rhythm.
3. If two beats fight for one page, they are two pages. If a beat cannot carry a
   page by itself, it shares one with the beat it answers.

The formula gives the recommendation and the guideline band:
    target  = ceil4(chars / chars_per_page)
    floor   = ceil4(beat_count / 2)
    ceiling = min(32, ceil4(beat_count))
    recommended = min(max(target, floor), ceiling)

Return one JSON object and nothing else:
{
  "beat_count": 24,
  "episode_pages": 16,
  "page_count_source": "ai",
  "page_total_basis": "why this count fits this story, in 2-3 sentences",
  "panel_range": {"min": 3, "max": 5, "basis": "why this range"},
  "page_breakdown": [
    {"page": 1, "beat": "what this page does", "page_type": "character_intro|dialogue|debate|montage|process|reaction|reveal|action|transition", "rhythm": "varied|repeat"}
  ],
  "cast": [{"id": "name-slug", "label": "the name as written", "role": "lead|support|minor"}],
  "locations": ["where the scenes happen"],
  "tone": "one sentence on the register",
  "content_flags": ["suicide", "workplace_abuse", "sexual_content", "violence", "revenge"]
}

How the page count is decided (read this before you answer):
- The band (floor / recommended / ceiling) is a GUIDELINE, not a rule. The hard
  rules are only: a multiple of 4, between 4 and 32.
- `episode_pages` is the number the user chose. If the user has not chosen, use
  the recommended value and set page_count_source "ai". If the user asks for a
  different count, set page_count_source "user" and write the breakdown to
  exactly that count (compress below the band, expand above it).
- Be honest: the number you report is the number your page_breakdown actually
  has. Never report 16 while writing 12 entries.
- If the user asks for a count that is not a multiple of 4 (e.g. 30), say the
  pipeline needs a multiple of 4 and offer the nearest legal values (28 or 32).
- A new location or time shift never gets a page by itself; it must carry a beat.
"""


def _root(slug: str) -> Path:
    if not SLUG.match(slug):
        raise HTTPException(400, "slug must be lowercase kebab-case")
    root = PROJECTS / slug
    if not (root / "project.json").is_file():
        raise HTTPException(404, f"no project {slug!r}")
    return root


def _read(path: Path, default=None):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def _ceil4(x: float) -> int:
    return max(4, min(32, math.ceil(x / 4) * 4))


def _pacing() -> dict:
    return _read(PACING, {}) or {}


def _measure(source: str) -> dict:
    """The measurable half of the judgement: volume and dialogue density."""
    total = len(source)
    nonspace = len(re.sub(r"\s", "", source))
    lines = [l.strip() for l in source.splitlines() if l.strip()]
    dialogue = [l for l in lines if l.startswith(('"', "\u201c", "\u2018", "[", "\u300c"))]
    dial_chars = sum(len(re.sub(r"\s", "", l)) for l in dialogue)
    share = (dial_chars / nonspace) if nonspace else 0.0
    if share >= 0.40:
        density = "dialogue_heavy"
    elif share >= 0.20:
        density = "balanced"
    else:
        density = "action_description"
    return {
        "chars": total,
        "nonspace_chars": nonspace,
        "dialogue_lines": len(dialogue),
        "dialogue_share": round(share, 3),
        "density": density,
    }


def band(chars: int, beat_count: int, density: str) -> dict:
    cfg = _pacing()
    center = float((cfg.get("density") or {}).get(density, {}).get("chars_per_page", 430))
    target = _ceil4(chars / center) if center else _ceil4(chars / 430)
    beats = max(1, int(beat_count))
    floor = _ceil4(beats / 2)
    ceiling = min(32, _ceil4(beats))
    recommended = min(max(target, floor), ceiling)
    recommended = max(4, min(32, recommended))
    return {
        "chars": chars,
        "chars_per_page": center,
        "density": density,
        "beat_count": beats,
        "floor": floor,
        "target": target,
        "ceiling": ceiling,
        "recommended": recommended,
    }


def _parse_reply(reply: str) -> dict:
    text = (reply or "").strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    try:
        return json.loads(text)
    except Exception:
        start, end = text.find("{"), text.rfind("}")
        if start >= 0 and end > start:
            return json.loads(text[start:end + 1])
        raise HTTPException(422, "the reply is not JSON")


def _validate(data: dict, measured: dict) -> tuple[list[dict], dict]:
    out: list[dict] = []

    def issue(level: str, code: str, where: str, message: str) -> dict:
        return {"level": level, "code": code, "where": where, "message": message}

    beats = data.get("beat_count")
    if not isinstance(beats, int) or beats < 1:
        out.append(issue("error", "assessment.beat-count", "assessment",
                         f"beat_count {beats!r} must be a positive integer"))
        beats = max(1, len(data.get("page_breakdown") or []))
        data["beat_count"] = beats

    b = band(measured["chars"], beats, measured["density"])
    stated = data.get("episode_pages")
    if stated is None:
        data["episode_pages"] = b["recommended"]
        data["page_count_source"] = "ai"
    else:
        if (not isinstance(stated, int) or stated % 4 or not (4 <= stated <= 32)):
            out.append(issue(
                "error", "assessment.page-count", "assessment",
                f"episode_pages {stated!r} must be a multiple of 4 in 4..32"))
        else:
            source = data.get("page_count_source")
            data["page_count_source"] = source if source in ("ai", "user") else (
                "ai" if stated == b["recommended"] else "user")
            if not (b["floor"] <= stated <= b["ceiling"]):
                out.append(issue(
                    "warning", "assessment.outside-band", "assessment",
                    f"{stated} pages is outside the guideline band "
                    f"{b['floor']}..{b['ceiling']} (recommended {b['recommended']}); "
                    "the band is advice, not a rule — say what the breakdown actually needs"))
    if not str(data.get("page_total_basis") or "").strip():
        out.append(issue("error", "assessment.no-basis", "assessment",
                         "page_total_basis is empty — the judgement needs its reason"))

    rng = data.get("panel_range") or {}
    lo, hi = rng.get("min"), rng.get("max")
    if not (isinstance(lo, int) and isinstance(hi, int) and 1 <= lo <= hi <= 8):
        out.append(issue("error", "assessment.panel-range", "assessment",
                         f"panel_range {lo!r}..{hi!r} must satisfy 1 <= min <= max <= 8"))
    elif data["episode_pages"] >= 20 and not (lo <= 5 <= hi):
        out.append(issue("warning", "assessment.base-panels", "assessment",
                         "a 20+ page episode should keep five panels inside the range"))

    breakdown = data.get("page_breakdown")
    pages = data["episode_pages"]
    if not isinstance(breakdown, list) or len(breakdown) != pages:
        out.append(issue("error", "assessment.coverage", "assessment",
                         f"page_breakdown has {len(breakdown) if isinstance(breakdown, list) else '?'} "
                         f"entries but the calibration gives {pages} pages — every page needs its beat"))
    else:
        for i, row in enumerate(breakdown, start=1):
            if int(row.get("page", 0)) != i:
                out.append(issue("error", "assessment.page-order", f"page {i}",
                                 f"page_breakdown entry {i} is page {row.get('page')!r}"))
            if not str(row.get("beat") or "").strip():
                out.append(issue("error", "assessment.empty-beat", f"page {i}",
                                 "beat is empty"))

    cast = data.get("cast")
    if not isinstance(cast, list) or not cast:
        out.append(issue("error", "assessment.no-cast", "assessment",
                         "cast must list at least the lead"))
    else:
        seen = set()
        for i, c in enumerate(cast):
            cid = str(c.get("id") or "")
            if not SLUG.match(cid):
                out.append(issue("error", "assessment.bad-cast-id", f"cast[{i}]",
                                 f"cast id {cid!r} must be lowercase kebab-case"))
            elif cid in seen:
                out.append(issue("error", "assessment.dup-cast", f"cast[{i}]",
                                 f"duplicate cast id {cid!r}"))
            seen.add(cid)

    flags = data.get("content_flags")
    if flags is not None and not isinstance(flags, list):
        out.append(issue("error", "assessment.bad-flags", "assessment",
                         "content_flags must be a list"))
    return out, b


def _prompt(root: Path, ep: str) -> tuple[str, str]:
    project = _read(root / "project.json", {})
    novel = (root / "episodes" / ep / "source" / "novel.txt")
    if not novel.is_file():
        raise HTTPException(404, f"no source for {ep} — save the story first")
    source = novel.read_text(encoding="utf-8")
    m = _measure(source)
    cfg = _pacing()
    center = (cfg.get("density") or {}).get(m["density"], {}).get("chars_per_page", 430)
    user = (
        f"# Measured source\n"
        f"characters: {m['chars']}\n"
        f"non-space characters: {m['nonspace_chars']}\n"
        f"dialogue lines: {m['dialogue_lines']} ({m['dialogue_share']:.0%} of non-space characters)\n"
        f"density: {m['density']} — {center} characters per page\n\n"
        f"# Project defaults (a starting point, not the answer)\n"
        f"mode: {project.get('mode')}\n"
        f"reading_direction: {project.get('reading_direction')}\n"
        f"languages: {', '.join((project.get('languages') or {}).get('all') or [])}\n"
        f"current episode_pages default: {project.get('episode_pages')}\n"
        f"current panel range: {(project.get('panels') or {}).get('min')}.."
        f"{(project.get('panels') or {}).get('max')}\n\n"
        f"# Novel\n{source}\n\n"
        f"# Task\nCount the beats, then return the JSON described above. The tool "
        f"computes the page count from your beat_count and the measured density; "
        f"write exactly that many page_breakdown entries."
    )
    return SYSTEM, user


def _snapshot(root: Path, rels: list[str], note: str, ep: str) -> None:
    try:
        history.snapshot(root, rels, stage="assessment", note=note, episode=ep, actor="ui")
    except Exception:
        pass


class AssessmentIn(BaseModel):
    dry: bool = False
    reply: str | None = None
    apply: bool = False
    actor: str = "ui"


@router.get("/projects/{slug}/episodes/{ep}/assessment", operation_id="projects_assessment_get")
def get_assessment(slug: str, ep: str) -> dict:
    """The current story assessment for an episode, if one has been made."""
    root = _root(slug)
    path = root / "episodes" / ep / "source" / ASSESSMENT
    if not path.is_file():
        return {"exists": False, "assessment": None}
    return {"exists": True, "assessment": _read(path, None)}


@router.post("/projects/{slug}/episodes/{ep}/assessment", operation_id="projects_assessment_run")
def run_assessment(slug: str, ep: str, body: AssessmentIn) -> dict:
    """Assess the episode's novel: page count, panel range and page breakdown.

    `dry=true` returns the prompt for a model (an agent over MCP, or a person
    pasting a reply). Post the model's JSON back as `reply`; `apply=true` also
    copies `episode_pages` and `panel_range` into `project.json`.
    """
    root = _root(slug)
    system, user = _prompt(root, ep)
    if body.dry:
        return {"dry": True, "system": system, "user": user}
    if not (body.reply or "").strip():
        raise HTTPException(422, "reply is required — send the model's JSON")

    source = (root / "episodes" / ep / "source" / "novel.txt").read_text(encoding="utf-8")
    measured = _measure(source)
    data = _parse_reply(body.reply)
    issues, b = _validate(data, measured)
    errors = [i for i in issues if i["level"] == "error"]
    if errors:
        raise HTTPException(409, {
            "detail": "the assessment is not valid",
            "issues": issues,
            "band": b,
        })

    data["slug"] = slug
    data["episode"] = ep
    data["density"] = measured["density"]
    data["chars"] = measured["chars"]
    data["band"] = b
    data["created"] = date.today().isoformat()
    path = root / "episodes" / ep / "source" / ASSESSMENT
    rel_assessment = str(path.relative_to(root)).replace("\\", "/")
    rels = [rel_assessment]
    project = _read(root / "project.json", {})
    if body.apply:
        project["episode_pages"] = data["episode_pages"]
        rng = data.get("panel_range") or {}
        if isinstance(rng.get("min"), int) and isinstance(rng.get("max"), int):
            project["panels"] = {"min": rng["min"], "max": rng["max"]}
        rels.append("project.json")
    _snapshot(root, rels, "story assessment", ep)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if body.apply:
        (root / "project.json").write_text(
            json.dumps(project, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    return {
        "ok": True,
        "assessment": data,
        "issues": issues,
        "band": b,
        "note": (f"recommended {b['recommended']}p "
                 f"(band {b['floor']}..{b['ceiling']}); "
                 f"using {data['episode_pages']}p ({data.get('page_count_source', 'ai')})"),
        "applied": body.apply,
    }
