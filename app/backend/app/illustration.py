"""The illustration tool — a project-free prompt maker (Type B).

Agent-driven: there is no external API. The agent reads the prompt via a dry
call, writes the sectioned JSON itself, and submits it. The tool validates the
sections and either returns the compiled prompt or the errors to fix.

    POST /api/illustration/generate   { brief, canvas_tier, art_style, reply }
"""

from __future__ import annotations

import json as _json

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import skills
from .stages import build, validate

router = APIRouter(prefix="/api/illustration", tags=["illustration"])

MAX_REPAIR = 3
NEGATIVE = {"fkey_clean": "clean"}


def _system() -> str:
    parts = [skills.read_asset("illustration-prompt/SKILL.md")["content"]]
    for name in ("authoring-spec.md", "templates/type-b-sections.md"):
        parts.append(skills.read_asset(f"manga-craft/{name}")["content"])
    parts.append(
        "Reply with a single JSON object and nothing else — no prose, no code "
        "fence. The tool validates it against the Type B rules and will send it "
        "back until there is no error."
    )
    return "\n\n---\n\n".join(parts)


def _negative_style(art_style: str) -> str:
    return NEGATIVE.get(art_style, "painterly")


def _parse_json(text: str) -> dict:
    text = text.strip()
    try:
        return _json.loads(text)
    except _json.JSONDecodeError:
        pass
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        try:
            return _json.loads(text[start:end + 1])
        except _json.JSONDecodeError:
            pass
    raise Exception("illustration reply is not valid JSON")


def generate(brief: str, *, canvas_tier: str = "M", art_style: str = "fkey_painterly",
             reply: str | None = None, dry: bool = False) -> dict:
    brief = (brief or "").strip()
    if not brief:
        raise HTTPException(400, "a command is required")
    try:
        width, height = build.tier_size(canvas_tier)
    except KeyError:
        raise HTTPException(400, f"unknown canvas tier {canvas_tier!r}")

    system = _system()
    user = (
        f"# Command\n{brief}\n\n"
        f"# Canvas\n{width} x {height} px (the prompt carries no boxes)\n\n"
        f"# Style adapter\n{art_style}\n\n"
        "# Task\nWrite one Type B sectioned prompt for the command above, exactly "
        "as this skill defines."
    )

    if dry:
        return {"dry": True, "system": system, "user": user}

    if not reply:
        raise HTTPException(400, "illustration needs a reply — call with dry=true first")

    draft = _parse_json(reply)
    issue_list = validate.validate_sections(draft)
    errors = validate.errors(issue_list)
    if errors:
        lines = "\n".join(f"- {e['where']}: {e['message']}" for e in errors)
        return {"ok": False, "errors": lines, "issues": issue_list,
                "canvas_tier": canvas_tier, "art_style": art_style}

    draft.setdefault("artist", "fkey" if str(art_style).startswith("fkey") else "")
    prompt = build.compile_sections(draft)
    negative = build.negative(_negative_style(art_style))
    return {
        "draft": draft,
        "prompt": prompt,
        "negative": negative,
        "issues": issue_list,
        "ok": True,
        "canvas_tier": canvas_tier,
        "art_style": art_style,
    }


class GenerateIn(BaseModel):
    brief: str
    canvas_tier: str = "M"
    art_style: str = "fkey_painterly"
    reply: str | None = None
    dry: bool = False


@router.post("/generate", operation_id="illustration_generate")
def generate_route(body: GenerateIn) -> dict:
    return generate(
        body.brief,
        canvas_tier=body.canvas_tier,
        art_style=body.art_style,
        reply=body.reply,
        dry=body.dry,
    )