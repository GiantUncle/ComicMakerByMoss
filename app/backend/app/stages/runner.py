"""The stage runner — one invocation runs one stage, and a retake re-runs part.

Each model stage is a loop, not a single call:

    build prompt  ->  ask  ->  validate  ->  (errors?) hand them back  ->  repeat
                                          ->  clean  ->  write  ->  gate

A stage is not done until `validate.py` finds no error. That is the point: the
model does not get to stop with overlapping panels or a leaked `ref_id`.

`feedback`, `pages` and `ids` turn a run into a **retake** — the same path, but
scoped: rewrite only these pages, only these characters, with the user's note.

    model stages     1 source · 3 bible · 5 plan · 6 conti
    deterministic    4 refsheets · 7 sheets · 8 prompts   (no model; the tools decide)
    present          2 project                           (the wizard already wrote it)
"""

from __future__ import annotations

import json
import re
import time as _time
from pathlib import Path
from typing import Any, Callable

from .. import events, history, pageshape, projects, skills, units
from ..validation import layout as vlayout
from ..validation import composition as vcomposition
from ..validation.lettering import over_heads as lettering_over_heads
from . import build, registry, validate
from .registry import Stage

Caller = Callable[[str, str, str], str]      # (stage_id, system, user) -> reply text

SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
MAX_REPAIR = 8

SHEET_FRAMING = (
    "A character reference sheet: one figure, front and three-quarter bust, "
    "plain flat neutral background, even light, nothing cropped."
)


class StageError(RuntimeError):
    """A stage cannot run, or the model's reply fails the stage's checks."""



def _parse_json(text: str) -> Any:
    """Extract a JSON object from a reply that may have prose around it."""
    text = text.strip()
    # try direct parse
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        pass
    # try to find the outermost { } or [ ]
    for opener, closer in [("{", "}"), ("[", "]")]:
        start = text.find(opener)
        end = text.rfind(closer)
        if start >= 0 and end > start:
            try:
                return json.loads(text[start:end + 1])
            except json.JSONDecodeError:
                continue
    raise StageError("the model's reply is not valid JSON")


# ------------------------------------------------------------------- fs utils
def _root(slug: str) -> Path:
    root = projects.PROJECTS / slug
    if not (root / "project.json").is_file():
        raise StageError(f"no project {slug!r}")
    return root


_MISSING = object()


def _read_json(path: Path, default: Any = _MISSING) -> Any:
    if not path.is_file():
        if default is _MISSING:
            raise StageError(f"missing {path.name}")
        return default
    return json.loads(path.read_text(encoding="utf-8"))


def _write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.is_file() else ""


def _write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


def _rel(root: Path, path: Path) -> str:
    return path.relative_to(root).as_posix()


def _source_text(root: Path, ep: str) -> str:
    """An episode's source text — the manga novel, or a comic's brief."""
    src = root / "episodes" / ep / "source"
    return _read_text(src / "novel.txt") or _read_text(src / "brief.md")


def _stage_files(root: Path, stage: Stage, ep: str | None) -> list[str]:
    """The stage's own files that already exist — what a run would overwrite."""
    out: list[str] = []
    for pattern in stage.produces:
        for path in registry.matches(root, registry.render(pattern, ep)):
            out.append(_rel(root, path))
    if stage.gate:
        gate = root / registry.render(stage.gate, ep)
        if gate.is_file():
            out.append(_rel(root, gate))
    return sorted(set(out))


def block_pages(page_total: int, block: int) -> list[int]:
    if block < 1:
        raise StageError("block starts at 1")
    first = (block - 1) * 4 + 1
    return [n for n in range(first, first + 4) if n <= page_total]


def block_of(page: int) -> int:
    return (page - 1) // 4 + 1


# ------------------------------------------------------------------- prompt
def _skill_doc(stage_id: str) -> str:
    return skills.read_asset(f"{stage_id}/SKILL.md")["content"]


def _craft_doc(name: str) -> str:
    return skills.read_asset(f"manga-craft/{name}")["content"]


def _system_prompt(stage: Stage) -> str:
    parts = [_skill_doc(stage.id)]
    for name in stage.craft:
        parts.append(_craft_doc(name))
    parts.append(
        "Reply with a single JSON object and nothing else — no prose, no code "
        "fence. Follow the stage document above; it is the contract. The build "
        "validates your JSON against the schema and the manga grammar, and will "
        "send it back until there is no error."
    )
    return "\n\n---\n\n".join(parts)


def _project_brief(project: dict, episode: dict | None) -> str:
    lines = [
        f"mode: {project.get('mode')}",
        f"reading_direction: {project.get('reading_direction')}",
        f"writing_direction: {project.get('writing_direction', 'horizontal')}",
        f"canvas_tier: {project.get('canvas', {}).get('tier')}",
        f"art_style: {project.get('art_style')}",
        f"panel_range: {project.get('panels', {}).get('min')}..{project.get('panels', {}).get('max')}",
        f"detail_panels: {project.get('detail_panels', False)}",
        f"story_focus: {project.get('story_focus', 'balanced')}",
        f"languages: {', '.join(project.get('languages', {}).get('all', []))}",
    ]
    if episode:
        lines.append(f"episode: {episode.get('id')} — {episode.get('title')}")
        lines.append(f"cast: {', '.join(episode.get('cast', [])) or '(not yet fixed)'}")
    return "\n".join(lines)


def _valid_templates(project: dict) -> list[str]:
    """Every layout id a project may use — both libraries, minus detailed cuts
    when the project has not opted in."""
    ids = [t["id"] for t in build.library()["templates"]]
    ids += [m["id"] for m in build.moss_layout_summary(project.get("detail_panels", False))]
    return ids


def _default_template(project: dict, panels: int, used: set[str] | None = None) -> str:
    """A layout with this many panels that no other page has taken."""
    taken = used or set()
    for m in pickable(project):
        if m["panels"] == panels and m["id"] not in taken:
            return m["id"]
    for m in pickable(project):
        if m["panels"] == panels:
            return m["id"]
    return "DAN3"


def _unrepeat_layouts(project: dict, pages: list[dict]) -> None:
    """One layout per page. A layout is never used twice in an episode."""
    used: set[str] = set()
    for page in pages:
        tpl = page.get("template_suggestion")
        if not tpl:
            continue
        if tpl in used:
            page["template_suggestion"] = _default_template(
                project, page["panel_target"], used
            )
        used.add(page["template_suggestion"])


def pickable(project: dict) -> list[dict]:
    detail = project.get("detail_panels", False)
    return [m for m in build.pickable_layouts(detail)]


def _used_layouts(prev: dict | None, pages: list[int]) -> set[str]:
    """Layouts already named on pages of the episode that are not being redone.

    The plan stage runs a block at a time, so `prev` holds the pages already
    written; `pages` are the ones being written now. A layout named on a kept
    page is removed from the menu — the episode must not repeat a drawing.
    """
    if not prev:
        return set()
    doing = {int(p) for p in (pages or [])}
    out: set[str] = set()
    for p in prev.get("pages", []):
        # nothing being redone means the whole episode is replanned: the new
        # plan chooses every layout itself, so nothing is held back
        if doing and int(p.get("page", 0)) in doing:
            continue
        tpl = p.get("template_suggestion")
        if isinstance(tpl, str) and tpl:
            out.add(tpl)
    return out


def _split_of(plan: dict, pages: list[int]) -> str:
    """The pages this block works on must all want the same kind of page.

    One block is four pages of one story movement, so the split is the block's.
    If the plan gives mixed splits the stronger (`single`) wins for the menu, and
    each page's own split is still what the validator judges it by.
    """
    wanted = {
        p.get("split") or "even"
        for p in plan.get("pages", [])
        if int(p.get("page", 0)) in set(pages)
    }
    if not wanted:
        return "even"
    if "single" in wanted:
        return "single"
    return wanted.pop()


def _layout_menu(
    project: dict,
    split: str | None = None,
    exclude: set[str] | None = None,
) -> str:
    """Pickable layouts for this page's split, with the facts that decided it.

    The split comes first — an even order, or a page carrying one subject — and
    only layouts whose own shape agrees are offered. Each entry carries what was
    measured: the panel count, whether one panel leads, and how it divides each
    row. `exclude` drops layouts already used elsewhere in the episode, so the
    same drawing does not repeat page after page.
    """
    detail = project.get("detail_panels", False)
    rows = build.pickable_layouts(detail)
    skip = exclude or set()

    def goes(m: dict) -> bool:
        if m["id"] in skip:
            return False
        kind = pageshape.page_type(pageshape.load(m["id"]) or {"panels": []})
        if split == "even":
            return kind == "even"
        if split == "single":
            return kind == "single"
        return True

    kept = [m for m in rows if goes(m)]
    out = []
    for m in kept:
        shapes = pageshape.shapes(pageshape.load(m["id"]) or {"panels": []})
        d = shapes["dominance"]
        split_desc = ", ".join(shapes["row_shapes"])
        leads = d["ratio"] >= 2.0 or d["share"] >= 0.50
        lead = f", 한 컷이 {d['share']:.0%}" if leads else ", 균등"
        out.append(f"{m['id']} (컷 {m['panels']} · {split_desc}{lead})")
    if not out:
        return "(이 split에 맞는 레이아웃이 없습니다)"
    label = "순서·절차 — 균등한 컷을 순서대로" if split == "even" else "강조 — 한 컷이 이끄는 페이지"
    return f"{label} [{len(out)}개]: " + "; ".join(out)


FOCUS_BRIEF = (
    "# Page split: default to a single emphasized beat (rarely a sequence)\n"
    "Most pages are `single`: ONE subject/moment/turn carries the page (a reveal, arrival, reaction, decision, key emotion, impact, place, or character shot). One dominant panel holds that beat; other panels are smaller follow-ups/reactions. This is the DEFAULT for normal story beats, including most conversations (anchor the page on the line/reaction/turn that matters most).\n"
    "\n"
    "Use `even` ONLY for a true sequence/procedure with near-equal weight across panels: an internal thought unfolding step by step, 고민/갈등이 단계적으로 이어지는 장면, 지루한 반복(청소/작업/훈련 등)이나 시간 경과를 순서대로 보여주는 장면, or a mechanical step-by-step process. Do NOT use `even` for ordinary dialogue, reactions, reveals, entrances, confrontations, or any page that has a clear key moment.\n"
    "\n"
    "`split` is `single` or `even`. `focus` names the one subject on a `single` page: `person`, `place`, or `moment`. On an `even` page set `focus` to null (no single dominant subject). If unsure, choose `single` and pick the most important moment/person/place as focus.\n"
    "\n"
    "Read the page's story_job: ask \"what is the ONE thing the reader must feel/understand here?\" If there is a clear answer, it is `single`. Only if the job is genuinely about showing steps/repetition/process in order, make it `even`.\n"
)


def _default_split(story_job: str) -> str:
    """Default to `single` (emphasis). Use `even` only for clear sequence/procedure."""
    job = (story_job or "").lower()
    sequence = any(
        w in job
        for w in (
            "sequence", "step by step", "step-by-step", "process", "procedure",
            "routine", "repeated", "repetition", "repeat", "cleaning", "chores",
            "training montage", "montage", "work through", "working through",
            "time passes", "over time", "gradually", "one by one", "in order",
            "thought process", "inner thoughts", "internal monologue", "deliberat",
            "ponder", "mull", "고민", "생각의 흐름", "반복", "청소", "작업", "순서대로", "절차", "과정", "단계적으로",
        )
    )
    return "even" if sequence else "single"


def _panel_mix_hint(project: dict, pages: int) -> str:
    """The episode's cut-count distribution, derived from the layout policy.

    5 panels is the base (60%), 4 and 6 are secondary, 2 and 3 are impact
    beats. The project's own range trims the policy and the shares are
    renormalised, so the hint names the page counts this episode should aim
    for — never a single default for every page.
    """
    try:
        policy = json.loads(build._res(
            "manga-craft/templates/panel-layout-policy.json").read_text(encoding="utf-8"))
        mix = (policy.get("recommended") or {}).get("panelMix") or {}
    except Exception:
        mix = {}
    lo = int((project.get("panels") or {}).get("min") or 1)
    hi = int((project.get("panels") or {}).get("max") or 9)
    want = {int(k): float(v) for k, v in mix.items()
            if lo <= int(k) <= hi and float(v) > 0}
    total = sum(want.values())
    if not total:
        return ""
    parts = [f"{c} cuts ≈ {pages * w / total:.1f} pages ({w / total:.0%})"
             for c, w in sorted(want.items(), reverse=True)]
    return ("- Episode cut-count mix (layout policy, renormalised to "
            f"{lo}..{hi}): " + ", ".join(parts)
            + ". The count comes from each page's information; the base count "
              "is not a default to repeat on every page.")


def _focus_brief(project: dict) -> str:
    """The page's dominant-panel strategy — offered as a strategy, not a rule."""
    focus = project.get("story_focus", "balanced")
    lead = {
        "character": "the protagonist — a beauty / character shot carries the page",
        "narrative": "the story — the decisive, shocking or turning moment carries the page",
        "balanced": "whichever single moment matters most on this page",
    }.get(focus, "whichever single moment matters most on this page")
    return (
        "# Story focus (a strategy to apply, not a rule)\n"
        f"Spend the page's dominant panel on {lead}. **One dominant panel per page.** "
        "A huge focus must stand alone — do not surround it with competing large "
        "panels; if a page wants two focuses, make both medium. Choose a layout whose "
        "largest panel ([big %]) sits where this page's focus belongs. Keep a "
        "beauty-shot panel clean of lettering; narration carries time and place "
        "while the art carries the emotion. Apply this per page as the story asks; "
        "it is a choice, not a fixed rule."
    )


def _ask(stage: Stage, system: str, user: str, caller, json_mode: bool = True) -> Any:
    if caller is None:
        raise StageError(
            f"{stage.id} needs a model reply — no external API. "
            "Call stages_run with dry=true to get the prompt, "
            "write the answer, then call again with reply=<text>."
        )
    reply = caller(stage.id, system, user)
    return _parse_json(reply) if json_mode else reply


def _repair_message(base: str, issues: list[dict], feedback: str | None) -> str:
    lines = [base, ""]
    if feedback:
        lines += ["# The user reviewed the last result and asks", feedback.strip(), ""]
    lines.append("# Fix every one of these and return the full corrected JSON")
    for e in validate.errors(issues):
        lines.append(f"- {e['where']}: {e['message']}")
    return "\n".join(lines)



def _error_count(issues: list[dict]) -> int:
    """Errors, counted the way validate.py counts them — 'level', not 'severity'."""
    return sum(1 for i in issues if i.get("level") == "error")


def _more_errors(issues: list[dict], limit: int = 6) -> str:
    """Every error, so a retake can act on all of them at once instead of
    discovering them one call at a time. An issue's `where` already says which
    page a problem is on, so that is what is quoted."""
    errs = [i for i in issues if i.get("level") == "error"]
    # the first error is already printed by _first_error; repeat it and the
    # message reads like the same problem twice
    rest = errs[1:]
    if not rest:
        return ""
    shown = "; and" if len(rest) == 1 else "; also"
    tail = "".join(f" [{i.get('where', '')}] {i.get('message', '')}" for i in rest[:limit])
    more = "" if len(rest) <= limit else f" (+{len(rest) - limit} more)"
    return shown + tail + more

def _ask_until_valid(stage: Stage, system: str, base_user: str, caller, check, feedback):
    """Ask, validate, hand the errors back, repeat. Returns (data, issues)."""
    user = _repair_message(base_user, [], feedback) if feedback else base_user
    data: Any = None
    issues: list[dict] = []
    attempts = 0
    for _ in range(MAX_REPAIR):
        attempts += 1
        data = _ask(stage, system, user, caller)
        issues = check(data)
        if not validate.errors(issues):
            return data, issues, attempts
        user = _repair_message(base_user, issues, feedback)
    return data, issues, attempts


# ============================================================ stage 1 source
def _run_source(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    eproot = root / "episodes" / ep
    episode = _read_json(eproot / "episode.json")
    gate = eproot / "source" / "APPROVED"
    if gate.is_file() and not feedback:
        return {"note": "source gate already stamped", "files": [], "issues": []}

    road = episode.get("source_origin", "provided")
    novel = eproot / "source" / "novel.txt"
    if road == "provided":
        if not novel.is_file() or not novel.read_text(encoding="utf-8").strip():
            raise StageError("스토리가 없습니다. 위저드 2단계에서 붙여넣으세요.")
        _write_text(gate, f"provided · {_today()}\n")
        return {"note": "pasted story kept verbatim", "files": [_rel(root, novel), _rel(root, gate)], "issues": []}

    brief = _read_text(eproot / "source" / "brief.md")
    if not brief.strip():
        raise StageError("전제/장르/개요가 없습니다. 위저드에서 입력하세요.")

    project = _read_json(root / "project.json")
    system = _system_prompt(stage)
    user = (
        f"# Project\n{_project_brief(project, episode)}\n\n"
        f"# Road\n{road}\n\n"
        f"# Brief\n{brief}\n\n"
        "Write the episode's prose now. Plain prose only: no title line, no JSON, "
        "no commentary. Keep scene breaks. Aim for a length that reads as one episode."
    )
    if feedback:
        user += f"\n\n# The user asks\n{feedback.strip()}"
    if dry:
        return {"dry": True, "system": system, "user": user}

    text = str(_ask(stage, system, user, caller, json_mode=False)).strip()
    if len(text) < 200:
        raise StageError("the authored story is too short to be usable")
    _write_text(novel, text + "\n")
    _write_text(gate, f"{road} · {_today()}\n")
    return {"note": f"authored from {road}", "files": [_rel(root, novel), _rel(root, gate)], "issues": []}


# ============================================================= stage 3 bible
def _merge_pool(existing: dict, incoming: dict, ep: str, replace_ids: set[str] | None) -> tuple[dict, list[str]]:
    pool = {
        "characters": list(existing.get("characters", [])),
        "objects": list(existing.get("objects", [])),
    }
    index = {c["id"]: (bucket, i) for bucket in ("characters", "objects")
             for i, c in enumerate(pool[bucket])}
    changed: list[str] = []
    for bucket in ("characters", "objects"):
        for card in incoming.get(bucket, []):
            cid = str(card.get("id", "")).strip()
            if not SLUG.match(cid):
                raise StageError(f"character id {cid!r} is not a kebab-case slug")
            if replace_ids is not None and cid not in replace_ids:
                continue
            card.setdefault("reference", {"sheet": None, "approved": False})
            if cid in index:
                b, i = index[cid]
                card["first_seen_episode"] = pool[b][i].get("first_seen_episode", ep)
                pool[b][i] = card
                changed.append(cid)
            else:
                card["first_seen_episode"] = ep
                pool[bucket].append(card)
                index[cid] = (bucket, len(pool[bucket]) - 1)
                changed.append(cid)
    return pool, changed


def _bible_check(project: dict, cast_hint: list[str]):
    def check(data: dict) -> list[dict]:
        pool = {"characters": data.get("characters", []), "objects": data.get("objects", [])}
        cast = data.get("cast") or cast_hint
        return validate.validate_bible(pool, cast)
    return check


def _run_bible(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    project = _read_json(root / "project.json")
    episode = _read_json(root / "episodes" / ep / "episode.json")
    source = _source_text(root, ep)
    existing = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})

    replace_ids = set(ids) if ids else None
    scope = (
        f"Rewrite only these characters, keeping their ids: {', '.join(sorted(replace_ids))}. "
        "Return those cards again with the fix; do not resend the others."
        if replace_ids else
        "List every character who speaks or matters in this episode, plus recurring props. "
        "Existing ids keep their card; only add what is new."
    )

    system = _system_prompt(stage)
    base = (
        f"# Project\n{_project_brief(project, episode)}\n\n"
        f"# Existing pool\n{json.dumps(existing, ensure_ascii=False, indent=2)}\n\n"
        f"# Source\n{source}\n\n"
        "# Task\n" + scope + "\nReturn exactly:\n"
        '{"characters": [<card>...], "objects": [<card>...], "cast": ["<id>", ...]}\n'
        "A card is: {id (name slug), name {ko,en,ja}, role {ko,en,ja}, age_phrase, "
        "anchors [2-4 appearance terms], signature (exactly one), body, default_outfit, "
        "descriptor (appearance only, one paragraph, no art style or camera or lighting), "
        "identifier_label, consistency_risk}. `cast` is the ids appearing in THIS episode."
    )
    if dry:
        return {"dry": True, "system": system, "user": base}

    data, issues, tries = _ask_until_valid(
        stage, system, base, caller, _bible_check(project, episode.get("cast", [])), feedback
    )
    if validate.errors(issues):
        raise StageError(
        "the cast still fails validation after "
        f"{tries} attempts ({_error_count(issues)} errors): "
        + _first_error(issues) + _more_errors(issues)
    )

    pool: dict = {
        "characters": list(existing.get("characters", [])),
        "objects": list(existing.get("objects", [])),
    }
    incoming_chars = [c for c in data.get("characters", [])
                      if replace_ids is None or c.get("id") in replace_ids]
    incoming_objs = [o for o in data.get("objects", [])
                     if replace_ids is None or o.get("id") in replace_ids]
    total = len(incoming_chars) + len(incoming_objs)
    done = 0
    pool_path = root / "bible" / "characters.json"
    for bucket, cards in (("characters", incoming_chars), ("objects", incoming_objs)):
        for card in cards:
            pool, _ = _merge_pool(pool, {bucket: [card]}, ep, None)
            _write_json(pool_path, pool)
            done += 1
            label = (card.get("name") or {}).get("ko") or card.get("id", "")
            events.emit(root.name, "stage.progress", stage=stage.id, episode=ep,
                        block=block, index=done, total=total, label=label)
    if total == 0:
        _write_json(pool_path, pool)

    pool_ids = {c["id"] for c in pool["characters"]} | {c["id"] for c in pool["objects"]}
    cast = [c for c in data.get("cast", episode.get("cast", []))
            if isinstance(c, str) and c in pool_ids]
    episode["cast"] = cast
    _write_json(root / "episodes" / ep / "episode.json", episode)

    _write_text(root / "bible" / "APPROVED", f"episode {ep} · {_today()}\n")
    return {
        "note": f"{len(pool['characters'])} characters · changed "
                f"{', '.join(c.get('id', '') for c in incoming_chars + incoming_objs) or '—'}",
        "files": [_rel(root, pool_path), _rel(root, root / "bible" / "APPROVED")],
        "issues": issues,
    }


# ========================================================= stage 4 refsheets
def _run_refsheets(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    bible = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})
    wizard = _read_json(root / "wizard.json", {})
    branch = (wizard.get("answers") or {}).get("sheet_source", "prompt_only")
    only = set(ids) if ids else None
    files: list[str] = []

    if branch == "prompt_only":
        cards = [c for c in list(bible.get("characters", [])) + list(bible.get("objects", []))
                 if (only is None or c["id"] in only) and str(c.get("descriptor", "")).strip()]
        total = len(cards)
        done = 0
        for card in cards:
            descriptor = str(card.get("descriptor", "")).strip()
            folder = root / "bible" / "characters" / card["id"]
            sheet = folder / "sheet.prompt.txt"
            if not sheet.is_file() or feedback or only is not None:
                _write_text(sheet, f"{SHEET_FRAMING}\n{descriptor}\n")
                files.append(_rel(root, sheet))
            card.setdefault("reference", {})["sheet"] = "sheet.prompt.txt"
            card["reference"].setdefault("approved", False)
            done += 1
            label = (card.get("name") or {}).get("ko") or card["id"]
            events.emit(root.name, "stage.progress", stage=stage.id, episode=ep,
                        block=block, index=done, total=total, label=label)
        _write_json(root / "bible" / "characters.json", bible)

    gate = root / "bible" / "SHEETS_APPROVED"
    _write_text(gate, f"{branch} · {_today()}\n")
    files.append(_rel(root, gate))
    return {"note": f"branch: {branch}", "files": files, "issues": []}


# ====================================================== stage 6 page plan (derived)
def _run_page_plan(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    """Derive the page plan from the contis — never author it.

    The conti decides the cuts, the focus and the shapes; this stage only
    reads them back into one summary and refuses a conti that is missing a
    field the summary needs. It cannot pick a layout or a panel count.
    """
    project = _read_json(root / "project.json")
    pages_dir = root / "episodes" / ep / "pages"
    contis: dict[int, dict] = {}
    for p in sorted(pages_dir.glob("page-*.conti.json")):
        try:
            c = _read_json(p)
        except Exception:
            continue
        n = int(c.get("page", 0))
        if n:
            contis[n] = c
    if not contis:
        raise StageError("no contis — run stage 5 (콘티) first")

    out_pages: list[dict] = []
    for n in sorted(contis):
        c = contis[n]
        panels = c.get("panels") or []
        out_pages.append({
            "page": n,
            "block": block_of(n),
            "page_function": c.get("page_function") or c.get("page_type") or "",
            "page_type": c.get("page_type"),
            "story_job": c.get("story_job", ""),
            "source_span": c.get("source_span"),
            "reader_state": c.get("reader_state"),
            "page_turn_hook": c.get("page_turn_hook", ""),
            "focus_cuts": build.focus_cuts_of(c),
            "cut_count": len(panels),
            "cut_shapes": [p.get("shape") or "any" for p in panels],
            "rhythm": c.get("rhythm", "varied"),
        })

    plan = {
        "slug": root.name,
        "page_total": len(contis),
        "page_total_basis": f"derived from {len(contis)} conti pages",
        "pages": out_pages,
    }
    target = int(project.get("episode_pages") or 0)
    complete = target == 0 or len(contis) >= target
    issues = validate.validate_derived_plan(plan, list(contis.values()), project)
    if not complete:
        issues.append(validate.issue(
            "warning", "plan.incomplete", "plan",
            f"only {len(contis)} of {target} conti pages exist - the plan is a "
            "progress report and is not approved; finish stage 5 (all blocks) "
            "first"))
    errs = validate.errors(issues)
    plan_path = root / "episodes" / ep / "plan" / "page-story-plan.json"
    gate = root / "episodes" / ep / "plan" / "APPROVED"
    res = {
        "note": (f"{len(contis)} pages summarised from the contis"
                 + ("" if complete else f" · partial ({len(contis)}/{target})"))
                + ("" if not errs else f" · {len(errs)} error(s)"),
        "warnings": [i["message"] for i in validate.warnings(issues)],
        "files": [],
        "issues": issues,
    }
    if dry:
        res["system"] = "결정적 단계(코드 실행)입니다. AI 프롬프트가 없습니다."
        res["user"] = (f"콘티 → 페이지 계획 파생\n대상: 콘티 {len(contis)}장"
                       + ("" if complete else f" (아직 {target}장 중 {len(contis)}장)")
                       + "\n출력: plan/page-story-plan.json (template_suggestion/panel_target 금지)")
        return res
    if errs:
        raise StageError(
            "the plan cannot be derived; fix the conti (stage 5): "
            + _first_error(issues) + _more_errors(issues)
        )
    _write_json(plan_path, plan)
    episode = _read_json(root / "episodes" / ep / "episode.json", {})
    episode["page_total"] = len(contis)
    _write_json(root / "episodes" / ep / "episode.json", episode)
    if complete:
        _write_text(gate, f"derived from {len(contis)} contis · {_today()}\n")
        res["files"] = [_rel(root, plan_path), _rel(root, gate)]
    else:
        # a partial plan must not carry the gate: stage 7 requires it
        gate.unlink(missing_ok=True)
        res["files"] = [_rel(root, plan_path)]
    events.emit(root.name, "stage.progress", stage=stage.id, episode=ep, block=block,
                index=1, total=1, label=f"{len(contis)} pages")
    return res

def _merge_pages(existing: list[dict], incoming: list[dict]) -> list[dict]:
    by_page = {int(p.get("page", 0)): p for p in existing}
    for p in incoming:
        by_page[int(p.get("page", 0))] = p
    return [by_page[k] for k in sorted(by_page)]


# ============================================================ stage 5 conti
def _conti_check(project: dict, source: str = ""):
    def check(data: dict) -> list[dict]:
        contis = data.get("pages") or (data if isinstance(data, list) else [])
        out: list[dict] = []
        for conti in contis:
            out += validate.validate_conti(conti, project, require_layout=False)
            out += validate.validate_spatial_shots(conti, project)
            out += validate.validate_carrier_audit(conti, source)
        if not contis:
            out.append(validate.issue("error", "conti.none", "reply", "no pages in the reply"))
        return out
    return check


def _merge_cuts(existing: dict, incoming: dict, panel_numbers: set[int]) -> dict:
    """Replace only the named panels and their texts; keep everything else."""
    merged = json.loads(json.dumps(existing))
    inc_panels = {p.get("n"): p for p in incoming.get("panels", [])}
    merged["panels"] = [
        inc_panels.get(p.get("n"), p) if p.get("n") in panel_numbers else p
        for p in merged.get("panels", [])
    ]
    keep = [t for t in merged.get("texts", []) if t.get("panel_ref") not in panel_numbers]
    add = [t for t in incoming.get("texts", []) if t.get("panel_ref") in panel_numbers]
    merged["texts"] = keep + add
    for key in ("style", "story_job", "page_turn_hook", "focus_cuts", "carrier_audit",
                "cast_index", "validation"):
        if key in incoming:
            merged[key] = incoming[key]
    return merged


def _run_conti_cuts(root, stage, ep, project, episode, plan, cast, cuts, caller, dry, feedback) -> dict:
    by_page: dict[int, set[int]] = {}
    for c in cuts:
        by_page.setdefault(int(c["page"]), set()).add(int(c["n"]))

    existing: dict[int, dict] = {}
    for n in sorted(by_page):
        p = root / "episodes" / ep / "pages" / f"page-{n:03d}.conti.json"
        if not p.is_file():
            raise StageError(f"missing conti for page {n} — run stage 5 (콘티) first")
        existing[n] = _read_json(p)

    targets = ", ".join(f"page {n} panel {sorted(v)}" for n, v in sorted(by_page.items()))
    tier = project.get("canvas", {}).get("tier", "M")

    system = _system_prompt(stage)
    base = (
        f"# Project\n{_project_brief(project, episode)}\n\n"
        f"# Canvas tier {tier}: text bbox is a page ratio, 0..1 on each axis "
        "— keep the whole box inside 0..1\n\n"
        f"# Cast cards (use identifiers, never names unless drawn)\n"
        f"{json.dumps(cast, ensure_ascii=False, indent=2)}\n\n"
        f"# Current conti — keep everything else identical\n"
        f"{json.dumps(list(existing.values()), ensure_ascii=False, indent=2)}\n\n"
        f"# Task\nRewrite ONLY these cuts: {targets}. Change the beat, shot, angle, "
        "characters, anchor_of, shape, intent, dialogue and sfx of the named panels, "
        "and their text entries. Return full contis for those pages with every OTHER "
        "panel and text left exactly as given. Return {\"pages\": [<conti>...]}. "
        "Exactly one anchor_of per character per page. A `bg` belongs to a panel "
        "that establishes the place; the rest carry none."
    )
    if feedback:
        base += f"\n\n# The user asks\n{feedback.strip()}"
    if dry:
        return {"dry": True, "system": system, "user": base}

    def check(data: dict) -> list[dict]:
        contis = data.get("pages") or (data if isinstance(data, list) else [])
        out: list[dict] = []
        seen = 0
        source = _read_text(root / "episodes" / ep / "source" / "novel.txt")
        for conti in contis:
            n = int(conti.get("page", 0))
            if n in existing:
                seen += 1
                merged = _merge_cuts(existing[n], conti, by_page[n])
                out += validate.validate_conti(merged, project, require_layout=False)
                out += validate.validate_spatial_shots(merged, project)
                out += validate.validate_carrier_audit(merged, source)
        if seen == 0:
            out.append(validate.issue("error", "conti.none", "reply", "no pages in the reply"))
        return out

    data, issues, tries = _ask_until_valid(stage, system, base, caller, check, feedback)
    if validate.errors(issues):
        raise StageError(
        "the cut still fails validation after "
        f"{tries} attempts ({_error_count(issues)} errors): "
        + _first_error(issues) + _more_errors(issues)
    )

    contis = data.get("pages") or (data if isinstance(data, list) else [])
    files = []
    for conti in contis:
        n = int(conti.get("page", 0))
        if n not in existing:
            continue
        p = root / "episodes" / ep / "pages" / f"page-{n:03d}.conti.json"
        _write_json(p, _merge_cuts(existing[n], conti, by_page[n]))
        files.append(_rel(root, p))
    return {"note": f"cuts rewritten — {targets}", "files": files, "issues": issues}


_PAGE_TYPE_BRIEF = (
    "page_type fixes the composition, not one universal shape:\n"
    "- character_intro: background cut -> large character cut (full body / appeal)\n"
    "- dialogue: speaker -> listener; a reply sits after/behind the listener; do not repeat the same two-shot\n"
    "- debate: repeated two-shots are legal 3-4 cuts; repetition is the meaning (rhythm repeat)\n"
    "- montage / process: equal-size cuts repeating the action (mopping, dusting, dishes); rhythm repeat\n"
    "- reaction: one-character close-up; the mass may sit on one side (intent reaction)\n"
    "- reveal: the reveal gets the focus cut; the cut before withholds it\n"
    "- action: the motion/impact gets the focus cut; the flow is one direction\n"
    "- transition: a place/time bridge; no dialogue unless it carries the turn\n"
)


def _page_plan_block(root: Path, ep: str, pages: list[int], project: dict) -> str:
    """The approved breakdown + the derived blueprint for this block.

    page_type comes from the plan; the number of focus cuts comes from the
    plan's `focus_count` (the moments the page is about). Neither is chosen by
    the author. The page grammar only supplies the cut range, shots and texts.
    """
    data = _read_json(root / "episodes" / ep / "source" / "assessment.json", {})
    rows = {int(r.get("page")): r
            for r in (data.get("page_breakdown") or []) if r.get("page")}
    if not rows:
        return ""
    lo = int(project.get("panels", {}).get("min", 3))
    hi = int(project.get("panels", {}).get("max", 5))
    out = ["# Approved page plan — page_type and focus_count are FIXED", ""]
    for p in pages:
        row = rows.get(p)
        if not row:
            continue
        bp = build.page_blueprint(str(row.get("page_type") or ""), (lo, hi))
        fc = row.get("focus_count")
        out.append(f"page {p} | {bp['page_type']} | {row.get('beat', '')}")
        focus_txt = (f"{fc} (from the beat)" if fc is not None
                     else "count from the beat")
        share = ""
        if fc == 1 and bp["focus_share"]:
            share = " | its share: " + ", ".join(
                f"{n} cuts {round(v[0] * 100)}-{round(v[1] * 100)}%"
                for n, v in bp["focus_share"].items())
        elif isinstance(fc, int) and fc >= 2:
            share = " | the named cuts are the largest and within 10% of each other"
        out.append(
            f"  -> focus cuts: {focus_txt} | cuts {bp['cuts'][0]}..{bp['cuts'][1]} | "
            f"what to focus: {bp['focus_hint'] or 'the page beat'} | "
            f"shots: {' > '.join(bp['shots'])} | texts <= {bp['texts']}{share}")
    out.append("")
    out.append("Follow the plan: page_type is fixed; focus_count is the number of "
               "moments the page is about (0, 1, 2, rarely 3) — list exactly that "
               "many cuts in focus_cuts and mark exactly those panels. Cut 1 "
               "establishes the place; a focus cut is a close shot; the last cut "
               "in reading order is the page-turn hook.")
    return "\n".join(out) + "\n\n"


def _run_conti(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    project = _read_json(root / "project.json")
    tier = project.get("canvas", {}).get("tier", "M")
    episode = _read_json(root / "episodes" / ep / "episode.json")
    bible = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})
    source = _read_text(root / "episodes" / ep / "source" / "novel.txt")

    cards = {c["id"]: c for c in bible.get("characters", [])}
    cast = [cards[c] for c in episode.get("cast", []) if c in cards]

    if cuts:
        return _run_conti_cuts(root, stage, ep, project, episode, None, cast, cuts, caller, dry, feedback)

    target = episode_pages if episode_pages is not None else project.get("episode_pages")
    try:
        page_total = int(target) if target is not None else 12
    except Exception:
        page_total = 12
    page_total = max(4, min(32, page_total))

    block = _block_from_pages(pages) if pages else block
    wanted = block_pages(page_total, block)
    selected = [p for p in (pages or wanted) if p in wanted] or wanted
    first = selected[0]

    # what the previous block already wrote: continuity of place, screen side,
    # time — and the source offset this block has to continue from.
    pages_dir = root / "episodes" / ep / "pages"
    previous: list[dict] = []
    for p in sorted(pages_dir.glob("page-*.conti.json")):
        n = int(p.stem.split("-")[1].split(".")[0])
        if n < first:
            try:
                previous.append(_read_json(p))
            except Exception:
                pass
    prev_end = 0
    for c in previous:
        span = c.get("source_span") or []
        if isinstance(span, list) and len(span) == 2:
            prev_end = max(prev_end, int(span[1]))

    system = _system_prompt(stage)
    base = (
        f"# Project\n{_project_brief(project, episode)}\n"
        f"episode_pages (target total): {page_total}\n\n"
        + _page_plan_block(root, ep, selected, project)
        + f"# Canvas tier {tier}: text bbox is a page ratio, 0..1 on each axis "
        "— keep the whole box inside 0..1\n\n"
        f"# Cast cards (use identifiers, never names unless drawn)\n"
        f"{json.dumps(cast, ensure_ascii=False, indent=2)}\n\n"
        + (f"# Previous contis — keep place, screen side and time consistent\n"
           f"{json.dumps(previous, ensure_ascii=False, indent=2)}\n\n" if previous else "")
        + f"# Source\n{source}\n\n"
        f"# Task\nAuthor ONE 字コンテ per page for the approved {page_total}-page plan. "
        f"Write ONLY pages {selected} (block {block} of {max(1, (page_total + 3) // 4)}). "
        f"The page types and focus counts in the approved plan are fixed; do not re-paginate. "
        f"Return exactly {{\"pages\": [<conti>...]}} for those pages.\n"
        f"Page {first} begins at source offset {prev_end} and continues from there.\n\n"
        "Each conti is:\n"
        "{page, spread, page_type, rhythm, focus_cuts [panel n, ...], story_job, source_span [start,end], "
        "carrier_audit {narration:{decision, reason}, sfx:{decision, reason}, "
        "dialogue:{decision, reason}}, "
        "reader_state {knows, learns, question}, page_turn_hook, page_function, style, "
        "layout {size_tier, reading}, cast_index [{label, anchors}], "
        "panels [{n, tier, shot, angle, beat, anchor_of, characters, ref_ids, bg, "
        "eyeline {subject, dir}, transition, shape, focus, object_at, object_scale, intent, "
        "dialogue [ids], sfx [ids], beats [ids|'text']}], "
        "texts [{id, kind, panel_ref, speaker, lines {ko:[..], en:[..], ja:[..]}, "
        "bubble, bbox [x1,y1,x2,y2], vertical}], validation {passed, issues}}.\n\n"
        "Rules:\n"
        "- focus_cuts: the plan gives this page's focus_count. List EXACTLY that many "
        "panel numbers (0 to 3) and mark exactly those panels focus: true. 0 means no "
        "cut leads and the layout will cut evenly; 1 means one dominant moment; 2 means "
        "two moments of equal weight (the two largest panels); 3 is rare. The page_type "
        "does not decide this number — the beat does.\n"
        "- page_type: take it from the approved plan, verbatim. rhythm: varied, or repeat "
        "only for process/montage/debate.\n"
        "- shape on every cut: tall | wide | square | close | any. The layout is chosen later "
        "to satisfy these; do NOT name a template, a panel count target or a layout id.\n"
        "- A detail of a character's body or clothing (a hand, shoe, sleeve, watch) "
        "names that character in characters/ref_ids and the beat describes the "
        "visible piece with the card's anchors (charcoal pinstripe trousers, "
        "black oxford shoes) — never an ownerless 'polished shoe'.\n"
        "- object_at: left | center | right for an object cut; object_scale multiplies the "
        "object so it can fill the cut; intent records a declared exception "
        "(reaction, object_fill, looking_away).\n"
        "- beats is the reading order inside the cut: a figure id, or 'text' for the next "
        "lettering item. Write it for every cut with two or more entities.\n"
        "- source_span must be contiguous: the next page starts where this one ends.\n"
        "- carrier_audit: for narration, sfx and dialogue, declare used | none | "
        "not-in-source. If the page's source span has the cue and you drop it, "
        "the decision is none WITH a reason (e.g. 'the line is shown by the "
        "image'). A page that says nothing about its carriers is an error "
        "(conti.no-carrier-audit).\n"
        "- A page with two or more characters needs ONE shared frame: two or "
        "three of them in the same cut, whatever the shot size — sitting, "
        "standing, facing each other. Background is not required for this cut. "
        "A place change is a separate shot: it shows the new place and may "
        "include the characters or not. The shared frame's position is free "
        "(not only cut 1). Never run three single-face close-ups without it "
        "(conti.no-arrangement-shot / conti.face-run).\n"
        f"- total panels per page stays inside {project.get('panels', {}).get('min', 1)}.."
        f"{project.get('panels', {}).get('max', 8)}.\n"
        f"{_panel_mix_hint(project, page_total)}\n"
        f"- Every text bbox is a page ratio and sits INSIDE the page: 0 <= x1 < x2 <= 1 and "
        "0 <= y1 < y2 <= 1.\n"
        "- Every text declares its own bbox, inside its cut, clear of faces and "
        "bodies, and at most 2.5:1. A missing box is an error, never auto-placed. "
        "If it does not fit, move the box, split the line at a sentence end, or "
        "move the line to another cut — never change the page's layout for one "
        "balloon (a layout is panel geometry, the bbox is the lettering).\n"
        "- Author all three languages in parallel (ko, en, ja).\n"
        f"- Project writing_direction is `{project.get('writing_direction', 'horizontal')}`: "
        "set each text entry's `vertical` to match (horizontal -> false, vertical -> true). "
        "A single text may override it when the panel needs it.\n\n"
        f"# Composition by page type\n{_PAGE_TYPE_BRIEF}"
    )
    if feedback:
        base += f"\n\n# The user asks\n{feedback.strip()}"
    if dry:
        return {"dry": True, "system": system, "user": base}

    data, issues, tries = _ask_until_valid(stage, system, base, caller, _conti_check(project, source), feedback)
    if validate.errors(issues):
        raise StageError(
        "the conti still fails validation after "
        f"{tries} attempts ({_error_count(issues)} errors): "
        + _first_error(issues) + _more_errors(issues)
    )

    contis = data.get("pages") or (data if isinstance(data, list) else [])
    files = []
    for conti in contis:
        n = int(conti["page"])
        if n not in wanted:
            continue
        p = root / "episodes" / ep / "pages" / f"page-{n:03d}.conti.json"
        _write_json(p, conti)
        files.append(_rel(root, p))
        events.emit(root.name, "stage.progress", stage=stage.id, episode=ep,
                    block=block, index=len(files), total=len(wanted),
                    label=f"page {n}", page=n)

    # the episode's conti gate: stamped only when every page of the target exists
    if all((pages_dir / f"page-{n:03d}.conti.json").is_file()
           for n in range(1, page_total + 1)):
        gate = pages_dir / "CONTI_APPROVED"
        _write_text(gate, f"{page_total} pages · {_today()}\n")
        files.append(_rel(root, gate))

    return {"note": f"conti for pages {selected[0]}..{selected[-1]}", "files": files, "issues": issues}


def _block_from_pages(pages: list[int]) -> int:
    return block_of(min(pages))


# =========================================================== stage 7 layout
def _normalize_reading_order(conti: dict, project: dict) -> None:
    """Make every cut's declared order the order the boxes actually read in.

    The author's order is a plan; once the boxes exist, the page's reading
    order is spatial: top to bottom, then right to left (RTL). Writing that
    back into `dialogue` and `beats` keeps the conti honest and stops the
    checker from judging a plan against a different placement.
    """
    from . import compose
    reading = (conti.get("layout") or {}).get("reading") or \
        project.get("reading_direction", "rtl")
    rtl = reading != "ltr"
    mapping = build.assign_panels(conti, project)
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    by_id = {str(t.get("id")): t for t in conti.get("texts", [])}
    for n, lp in mapping["assigned"].items():
        cut = cuts.get(n)
        if not cut:
            continue
        bb = [float(v) for v in (lp.get("content_bbox") or lp.get("bbox"))]
        heads = {f["id"]: compose.head_box(f)
                 for f in compose.figure_slots(cut, bb, reading)}
        items: list[tuple[float, float, str, str]] = []
        for cid in [str(c) for c in cut.get("characters") or []]:
            hb = heads.get(cid)
            if hb:
                items.append(((hb[1] + hb[3]) / 2, (hb[0] + hb[2]) / 2, "figure", cid))
        for tid in [str(t) for t in cut.get("dialogue") or []]:
            b = (by_id.get(tid) or {}).get("bbox")
            if isinstance(b, list) and len(b) == 4:
                items.append(((b[1] + b[3]) / 2, (b[0] + b[2]) / 2, "text", tid))
        if not items:
            continue
        items.sort(key=lambda it: (it[0], -it[1] if rtl else it[1]))
        order = [it[3] if it[2] == "figure" else "text" for it in items]
        if any(it[2] == "figure" for it in items):
            cut["beats"] = order
        cut["dialogue"] = [it[3] for it in items if it[2] == "text"]


def _px_aspect_ok(shape: str, box: list[float]) -> bool:
    if shape in ("any", "close", "", None):
        return True
    w = max(1e-6, box[2] - box[0])
    h = max(1e-6, box[3] - box[1])
    ratio = w / (h * units.PAGE_ASPECT)
    if shape == "tall":
        return ratio <= 1 / 1.2
    if shape == "wide":
        return ratio >= 1.2
    if shape == "square":
        return 0.9 <= ratio <= 1.1
    return True


# The renderer-shape vector and its 3% duplicate rule are owned by the
# validation core; selection uses exactly the checker's definition.
_layout_vec = vlayout.layout_vec
_near = vlayout.near


def _boxes_fit(panels: list[dict], shapes: list[str], focus_cuts: list[int],
               policy: dict | None = None) -> bool:
    ordered = sorted(panels, key=lambda p: p.get("n", 0))
    if len(ordered) != len(shapes):
        return False
    if not all(_px_aspect_ok(s, p["bbox"]) for s, p in zip(shapes, ordered)):
        return False
    for i in range(len(ordered)):
        for j in range(i + 1, len(ordered)):
            a, b = ordered[i]["bbox"], ordered[j]["bbox"]
            ox = min(a[2], b[2]) - max(a[0], b[0])
            oy = min(a[3], b[3]) - max(a[1], b[1])
            if ox > 1e-6 and oy > 1e-6:
                return False
    areas = [max(0.0, (p["bbox"][2] - p["bbox"][0]) * (p["bbox"][3] - p["bbox"][1]))
             for p in ordered]
    total_area = sum(areas) or 1.0
    fair = 1.0 / len(ordered)
    if min(areas) / total_area < 0.5 * fair:
        return False
    focus = {int(n) for n in focus_cuts}
    picked = [areas[p.get("n") - 1] for p in ordered if p.get("n") in focus]
    rest = [areas[p.get("n") - 1] for p in ordered if p.get("n") not in focus]
    if not focus:
        # no focus cut: no cut may lead the fair share by more than the focus
        # allowance (the same cap a declared focus cut obeys)
        lead = float((policy or build.DEFAULT_LAYOUT)["focus_lead"])
        return max(areas) / total_area <= fair + lead + 1e-9
    if len(picked) != len(focus):
        return False
    if len(focus) == 1:
        f = picked[0]
        if f < max(areas) - 1e-6:
            return False
        # the validator wants a visible lead, not a 1px win
        if rest and max(rest) > 0 and f <= max(rest) * 1.01:
            return False
        lead = float((policy or build.DEFAULT_LAYOUT)["focus_lead"])
        cap = min(0.45, fair + lead)
        if (f / total_area) > cap + 0.02:
            return False
        return True
    # two or three focus cuts: they are the largest and equal within 10%
    if rest and min(picked) + 1e-6 < max(rest):
        return False
    return max(picked) / max(1e-6, min(picked)) <= 1.1


def _run_layout(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    """Fit a layout to each conti page: the conti already decided the cuts and
    the shapes, so this stage only chooses geometry. It writes the template back
    into the conti and the boxes into the sheet. No template that matches is a
    stage error, never a silent re-shape of the page."""
    project = _read_json(root / "project.json")
    bible = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})
    plan = _read_json(root / "episodes" / ep / "plan" / "page-story-plan.json")
    assessment = _read_json(root / "episodes" / ep / "source" / "assessment.json", {})
    plan_rows = {int(r.get("page")): r
                 for r in (assessment.get("page_breakdown") or []) if r.get("page")}
    page_total = int(plan.get("page_total", len(plan.get("pages", []))))
    block = _block_from_pages(pages) if pages else block
    wanted = list(pages) if pages else block_pages(page_total, block)
    characters = {c["id"]: c for c in bible.get("characters", [])}
    lang = project.get("languages", {}).get("default", "ko")
    tier = project.get("canvas", {}).get("tier", "M")
    reading = project.get("reading_direction") or project.get("reading") or "rtl"
    policy = build.layout_policy(project)
    health = build.main_catalog_health()
    if not health["ok"]:
        exp5 = health["expected_by_panels"].get(5, 0)
        got5 = health["main_by_panels"].get(5, 0)
        raise StageError(
            f"the main layout catalog is incomplete: {health['main_total']}/"
            f"{health['expected_total']} main layouts (five-cut {got5}/{exp5}). "
            "Missing e.g. " + (", ".join(health["missing"][:5]) or "?")
            + ". Rebuild it with `python tools/build_layout_catalog.py` — "
            "do NOT change pages to fit a broken catalog."
        )

    pages_dir = root / "episodes" / ep / "pages"
    files: list[str] = []
    issues: list[dict] = []

    # only earlier pages constrain this page: layouts are chosen in page order,
    # so re-running block 2 does not treat a later block's old shape as fixed
    first_wanted = min(wanted) if wanted else 1
    used_ids: set[str] = set()
    used_vecs: list[tuple] = []
    index_by_id = {r["id"]: r for r in build.layout_index()}
    group_pages: dict[str, list[int]] = {}
    try:
        plp = json.loads(build._res(
            "manga-craft/templates/panel-layout-policy.json").read_text(encoding="utf-8"))
    except Exception:
        plp = {}
    three = (plp.get("hardRules") or {}).get("horizontalThree") or {}
    restrict_group = three.get("restrictionGroup")
    restrict_gap = int(three.get("minimumInterveningPages", 4))
    restrict_window = int(three.get("rollingWindowPages", 20))
    restrict_max = int(three.get("maximumInWindow", 3))
    restrict_on = bool(three.get("enabled", True))

    def group_allowed(layout_id: str, page: int) -> bool:
        if not restrict_on or not restrict_group:
            return True
        row = index_by_id.get(str(layout_id).split("#")[0]) or {}
        if row.get("restriction_group") != restrict_group:
            return True
        prev = group_pages.get(restrict_group, [])
        if prev and page - max(prev) - 1 < restrict_gap:
            return False
        window = [p for p in prev if page - restrict_window < p <= page]
        return len(window) < restrict_max

    for other in sorted(pages_dir.glob("page-*.conti.json")):
        n = int(other.stem.split("-")[1].split(".")[0])
        if n >= first_wanted:
            continue
        try:
            c = _read_json(other)
        except Exception:
            continue
        tpl = (c.get("layout") or {}).get("template_id")
        if tpl:
            used_ids.add(str(tpl).split("#")[0])
            row = index_by_id.get(str(tpl).split("#")[0]) or {}
            if row.get("restriction_group"):
                group_pages.setdefault(row["restriction_group"], []).append(n)
            vec = _layout_vec(
                str(tpl), c.get("layout", {}).get("size_tier") or tier,
                c.get("layout", {}).get("reading") or reading,
                c.get("layout", {}).get("weights"),
                c.get("layout", {}).get("focus_share"),
                (build.focus_cuts_of(c) or [None])[0]
                if len(build.focus_cuts_of(c)) == 1 else None,
                policy)
            if vec:
                used_vecs.append(vec)

    done = 0
    for n in wanted:
        conti_path = pages_dir / f"page-{n:03d}.conti.json"
        if not conti_path.is_file():
            raise StageError(f"missing conti for page {n} — run stage 5 (콘티) first")
        conti = _read_json(conti_path)
        panels = conti.get("panels") or []
        if not panels:
            raise StageError(f"page {n} has no cuts")
        focus_list = build.focus_cuts_of(conti)
        single_focus = focus_list[0] if len(focus_list) == 1 else None
        page_type = conti.get("page_type")
        shapes = [p.get("shape") or "any" for p in panels]
        layout = conti.setdefault("layout", {})
        template_id = layout.get("template_id")
        if template_id:
            vec = _layout_vec(
                str(template_id), layout.get("size_tier") or tier,
                layout.get("reading") or reading, layout.get("weights"),
                layout.get("focus_share"), single_focus, policy)
            try:
                existing_boxes, _ = build.panel_boxes(
                    str(template_id), layout.get("size_tier") or tier,
                    layout.get("reading") or reading, layout.get("weights"),
                    layout.get("focus_share"), single_focus, policy)
            except Exception:
                existing_boxes = []
            if not existing_boxes or not _boxes_fit(
                    existing_boxes, shapes, focus_list,
                    policy):
                vec = None
                template_id = None
                layout.pop("template_id", None)
                layout.pop("weights", None)
                layout.pop("focus_share", None)
            elif str(template_id).split("#")[0] in used_ids or (
                    vec is not None and any(_near(vec, u) for u in used_vecs)):
                # the same layout or the same composition already exists on
                # another page: re-pick instead of shipping a duplicate
                template_id = None
                layout.pop("template_id", None)
                layout.pop("weights", None)
                layout.pop("focus_share", None)
            elif not group_allowed(template_id, n):
                # the kept template would break the restriction window
                template_id = None
                layout.pop("template_id", None)
                layout.pop("weights", None)
                layout.pop("focus_share", None)
            elif not focus_list and (
                    index_by_id.get(str(template_id).split("#")[0]) or {}
            ).get("orientation") in ("mixed", "columns"):
                # a page with no focus cut takes horizontal bands
                template_id = None
                layout.pop("template_id", None)
                layout.pop("weights", None)
                layout.pop("focus_share", None)
            elif vec:
                used_vecs.append(vec)
        # an auto-placed box is not a declaration: when the words change, drop it
        # and let the build size the balloon again. A box the author wrote stays.
        for t in conti.get("texts", []):
            if t.get("box_source") == "auto":
                # an auto box and its ratio are both derived: clear both so the
                # authoring pass places the words again instead of reusing a
                # stale pixel box.
                t.pop("bbox", None)
                t.pop("bbox_ratio", None)
                t.pop("font", None)

        if not template_id:
            focus = list(focus_list)
            mode = "single" if len(focus) == 1 else "equal"
            # Ask for every origin. `search_layouts` already ranks the main
            # catalog first, and the usage sort below lets an extension win
            # only when it declares the page type's purpose the main lacks.
            cands = build.search_layouts(len(panels), focus, mode=mode)
            cands = [c for c in cands if c["id"] not in used_ids
                     and group_allowed(c["id"], n)]
            # Judge the real boxes, not only the template's nominal shape: a
            # candidate the validator would reject (focus over the cap, a cut
            # below the fair share) is not a candidate.
            fits = []
            for c in cands:
                boxes, _ = build.panel_boxes(
                    c["id"], tier, reading, None, None, None, policy)
                if not _boxes_fit(boxes, shapes, focus_list,
                                  policy):
                    continue
                vec = _layout_vec(c["id"], tier, reading, None, None, None,
                                  policy)
                if vec is not None and any(_near(vec, u) for u in used_vecs):
                    continue
                fits.append(c)
            if not focus:
                equal = [c for c in fits if c.get("equal")]
                fits = equal or fits
                bands = [c for c in fits if c.get("orientation") == "rows"]
                fits = bands or fits
            # The source catalog's usage tags are the selection rule: rank a
            # layout that declares this page_type's usages above one that does
            # not (a dialogue page must not take a "Character entrance"
            # breakout). Usage is a preference, not a filter, so the page stays
            # feasible when the catalog is thin.
            fits.sort(key=lambda c: (
                0 if (not focus and c.get("equal")) else
                (1 if not focus else 0),
                0 if (not focus and c.get("orientation") == "rows") else 1,
                -build.usage_score(c, page_type),
                0 if c.get("origin") == "source" else 1,
                abs(float(c.get("dominant_share") or 0) - 0.55),
                str(c.get("id")),
            ))
            focus_share: float | None = None
            if not fits and single_focus:
                # No template has the focus cut naturally largest. The catalog
                # still supplies the arrangement: focus_share enlarges the
                # story's cut on that layout and shrinks the rest. No layout is
                # invented, and a diagonal base is skipped because its boxes
                # overlap by design.
                bases = [r for r in build.layout_index()
                         if r["panels"] == len(panels) and not r["strip"]
                         and r["id"] not in used_ids and not r.get("diagonal")
                         and not r.get("uneven") and group_allowed(r["id"], n)]
                usages = build.PAGE_TYPE_USAGE.get(str(page_type or ""), set())
                bases.sort(key=lambda r: (
                    0 if set(r.get("usage") or []) & usages else 1,
                    0 if r.get("origin") == "source" else 1,
                    r["id"],
                ))
                lead = float(policy["focus_lead"])
                fair = 1.0 / max(1, len(panels))
                cap = min(0.45, fair + lead)
                shares = sorted({round(cap, 2), round(cap - 0.02, 2),
                                 round(cap - 0.04, 2), round(fair + 0.02, 2)},
                                reverse=True)
                for base in bases:
                    for share in shares:
                        boxes, _ = build.panel_boxes(
                            base["id"], tier, reading, None, share, single_focus,
                            policy)
                        if not _boxes_fit(boxes, shapes, focus_list,
                                          policy):
                            continue
                        vec = _layout_vec(base["id"], tier, reading, None,
                                          share, single_focus, policy)
                        if vec is not None and any(
                                _near(vec, u) for u in used_vecs):
                            continue
                        fits = [base]
                        focus_share = share
                        break
                    if fits:
                        break
            if not fits:
                doms = sorted({int(r["dominant_n"]) for r in build.layout_index()
                               if r["panels"] == len(panels) and not r["strip"]
                               and not r.get("uneven") and not r.get("diagonal")
                               and r.get("dominant_n")})
                raise StageError(
                    f"page {n}: no catalog layout fits {len(panels)} cuts with "
                    f"shapes {shapes} and focus cuts {focus_list}. Fix the PAGE, "
                    "not the catalog: (1) pages_reorder_cut {page, from_n, to_n} "
                    "to move a focus beat onto a cut the layout makes large"
                    + (f" — layouts with {len(panels)} cuts dominate at cuts {doms}"
                       if doms else "")
                    + "; (2) change the page's focus count or cut count; "
                    "(3) layouts_search lists real candidates. Never invent a "
                    "layout or enlarge a focus past the fair share + 8 points."
                )
            template_id = fits[0]["id"]
            layout["template_id"] = template_id
            layout.setdefault("size_tier", tier)
            layout.setdefault("reading", reading)
            layout.pop("weights", None)
            if focus_share:
                layout["focus_share"] = focus_share
            else:
                layout.pop("focus_share", None)

        final_vec = _layout_vec(
            str(layout.get("template_id")), layout.get("size_tier") or tier,
            layout.get("reading") or reading, layout.get("weights"),
            layout.get("focus_share"), single_focus, policy)
        if final_vec:
            used_vecs.append(final_vec)
        used_ids.add(str(layout.get("template_id")).split("#")[0])
        tpl_row = index_by_id.get(str(layout.get("template_id")).split("#")[0]) or {}
        if tpl_row.get("restriction_group"):
            pages_of = group_pages.setdefault(tpl_row["restriction_group"], [])
            if n not in pages_of:
                pages_of.append(n)

        # the lettering authoring pass declares boxes for texts that have none,
        # once; the build then draws those boxes verbatim
        build.author_missing_texts(conti, project)
        _normalize_reading_order(conti, project)
        issues += validate.validate_conti(conti, project, require_layout=True)
        issues += validate.validate_page_grammar(conti, plan_rows.get(n), project)
        issues += validate.validate_spatial_shots(conti, project)
        issues += vcomposition.page_balance_issues(conti, project)
        issues += vcomposition.text_balance_issues(conti, project)
        # the screen must run the same lettering/composition checks verify_run
        # runs: reading order, face/body cover, overlap and cut geometry live in
        # these two modules, and a stage that skips them shows a clean page that
        # is not clean.
        issues += lettering_over_heads(conti, project)
        issues += vcomposition.composition_issues(conti, project)
        draft = build.build_page(conti, project, characters, lang)
        # the page's real text boxes become the conti's declared boxes: the
        # conti is the truth the checker reads, so an auto-placed balloon must
        # not live only in the sheet (that is how bad ratios escaped checking).
        by_ref = {it.get("ref_id"): it for it in draft.get("items", [])
                  if it.get("label") == "text"}
        for t in conti.get("texts", []):
            # an author's declared box is the truth: the layout stage must not
            # re-label it "auto", or the next run clears it and the helper
            # places it again (the auto-placement path the author forbade)
            if t.get("box_source") == "author":
                continue
            placed = by_ref.get(t.get("id"))
            if placed and isinstance(placed.get("bbox"), list):
                t["bbox"] = placed["bbox"]
                t["bbox_ratio"] = list(placed["bbox"])
                t["box_source"] = "auto"
        draft_issues = validate.validate_draft(draft, project)
        issues += [i for i in draft_issues if i["code"] not in ("page.panel-count",)]
        if not dry:
            _write_json(conti_path, conti)
            sheet = pages_dir / f"page-{n:03d}.sheet.json"
            _write_json(sheet, draft)
            files.append(_rel(root, conti_path))
            files.append(_rel(root, sheet))
            done += 1
            events.emit(root.name, "stage.progress", stage=stage.id, episode=ep,
                        block=block, index=done, total=len(wanted),
                        label=f"page {n}", page=n)
        used_ids.add(template_id)

    # validate the pages this block laid out; a later block's stale shape is
    # not this run's failure (verify_run checks the whole episode afterwards)
    every = []
    for n in wanted:
        p = pages_dir / f"page-{n:03d}.conti.json"
        if p.is_file():
            try:
                every.append(_read_json(p))
            except Exception:
                pass
    issues += validate.validate_episode(every, project)

    errs = validate.errors(issues)
    res = {
        "note": f"layout {'(dry run) ' if dry else ''}for pages {wanted[0]}..{wanted[-1]}"
                + ("" if not errs else f" · {len(errs)} error(s)"),
        "warnings": [i["message"] for i in validate.warnings(issues)],
        "files": files,
        "issues": issues,
    }
    if dry:
        res["system"] = "결정적 단계(코드 실행)입니다. AI 프롬프트가 없습니다."
        res["user"] = (f"콘티 → 레이아웃/컷 시트\n대상 페이지: {wanted}\n"
                       f"출력: page-NNN.sheet.json + conti.layout.template_id")
        return res
    if errs:
        raise StageError(
            "the layout still fails validation: "
            + _first_error(issues) + _more_errors(issues)
        )

    if all((pages_dir / f"page-{k:03d}.sheet.json").is_file()
           for k in range(1, page_total + 1)):
        gate = root / "episodes" / ep / "layout" / "APPROVED"
        gate.parent.mkdir(parents=True, exist_ok=True)
        _write_text(gate, f"{page_total} pages laid out · {_today()}\n")
        files.append(_rel(root, gate))
    return res


# ========================================================== stage 8 artwork
def _pos_hint(bbox: list[float], width: int, height: int) -> str:
    """Where a box sits on the page, in words — context for the artist."""
    x1, y1, x2, y2 = bbox
    cx = ((x1 + x2) / 2) / max(1, width)
    cy = ((y1 + y2) / 2) / max(1, height)
    band = "left" if cx < 0.34 else "right" if cx > 0.66 else "center"
    row = "top" if cy < 0.34 else "bottom" if cy > 0.66 else "middle"
    w, h = x2 - x1, y2 - y1
    aspect = w / (h * units.PAGE_ASPECT) if h else 1
    shape = "wide horizontal" if aspect > 1.3 else "tall vertical" if aspect < 0.77 else "squarish"
    return f"{row}-{band}, {shape}"


_STYLE_FILLER = r"(?:textured|painterly|loose|breathable|expressive|violent|gentle|soft|cool|warm)?\s*"
_STYLE_TAIL = r"(?:\s+(?:bleed|bleeds|wash|washes|stroke|strokes|shading|texture|rendering|lines))?"


def _strip_style_words(text: str) -> str:
    """Remove medium/technique words from a caption.

    Style belongs to the summary; a panel says what it draws. Models keep
    slipping 'textured brushwork' into captions, so the words are removed
    mechanically rather than argued with.
    """
    out = text
    for word in validate.STYLE_WORDS:
        out = re.sub(_STYLE_FILLER + re.escape(word) + _STYLE_TAIL, " ", out, flags=re.IGNORECASE)
    out = re.sub(r"\s*,\s*(?=[,.])", "", out)     # ", ," and ", ."
    out = re.sub(r"\s{2,}", " ", out)
    out = re.sub(r"\s+([.,;:])", r"\1", out)
    out = re.sub(r"\.\s*\.", ".", out)
    return out.strip()


def _sentences(text: str) -> list[str]:
    parts = re.split(r"(?<=[.!?])\s+", text.strip())
    return [p for p in parts if p.strip()]


def _sanitize_artwork(data: dict, conti: dict, characters: dict | None = None) -> dict:
    """Mechanical fixes the model keeps missing, applied before validation.

    - style words are removed from captions (they belong to the summary)
    - the anchor panel carries the cast descriptor word for word: the card's
      text is placed first and the model's own sentences that merely restate
      it are dropped, so the drawing keeps its pose and framing and gains the
      canonical face
    """
    if not isinstance(data, dict):
        return data
    if isinstance(data.get("summary_caption"), str):
        cap = re.sub(r"\s{2,}", " ", data["summary_caption"]).strip()
        # the summary states the figures' skin tone (Type A) — take it from the
        # card when the drawing's own brief left it out
        if cap and not re.search(r"\b(?:skin|complexion|flesh)\b", cap, re.I):
            for card in (characters or {}).values():
                m = re.search(r"\b([a-z]+)\s+skin\b", card.get("descriptor", ""), re.I)
                if m:
                    # after the style sentence, so it stays inside the brief and
                    # out of the render-tag run that closes the summary
                    parts = _sentences(cap)
                    if parts:
                        parts.insert(1, f"Their skin is {m.group(1).lower()}.")
                        cap = " ".join(parts)
                    else:
                        cap = f"{cap} Their skin is {m.group(1).lower()}."
                    break
        data["summary_caption"] = cap

    anchor_of = {int(p.get("n", 0)): str(p.get("anchor_of"))
                 for p in conti.get("panels", []) if p.get("anchor_of")}
    cards = characters or {}

    for p in data.get("panels", []) or []:
        if not isinstance(p, dict) or not isinstance(p.get("caption"), str):
            continue
        cap = _strip_style_words(p["caption"])
        cid = anchor_of.get(int(p.get("n", 0)))
        if not cid:
            # a non-anchor frame never re-describes: drop the sentences that
            # merely restate a card (it keeps the label and one anchor)
            for card in (characters or {}).values():
                d_tokens = set(re.findall(r"[a-z]+", card.get("descriptor", "").lower()))
                if len(d_tokens) < 6:
                    continue
                keep = [s for s in _sentences(cap)
                        if len(set(re.findall(r"[a-z]+", s.lower())) & d_tokens)
                        / max(1, len(set(re.findall(r"[a-z]+", s.lower())))) < 0.6]
                cap = " ".join(keep).strip() or cap
        card = (cards.get(cid) or {}) if cid else {}
        desc = card.get("descriptor", "")
        if desc:
            desc_tokens = set(re.findall(r"[a-z]+", desc.lower()))
            keep = []
            for s in _sentences(cap):
                toks = set(re.findall(r"[a-z]+", s.lower()))
                overlap = len(toks & desc_tokens) / max(1, len(toks))
                if overlap < 0.6:
                    keep.append(s.strip())
            head = desc.strip()
            # the anti-drift device Type A writes into the drawing
            if card.get("age_phrase") and not re.search(r"neither\b.{0,120}?\bnor\b", cap, re.I):
                low = desc.lower()
                noun = "woman" if "woman" in low else "man" if " man" in low else "figure"
                head += f" Neither a big-headed child nor a mature older {noun}."
            cap = (head + " " + " ".join(keep)).strip()
        p["caption"] = re.sub(r"\s{2,}", " ", cap).strip()

    lines: list[str] = []
    for t in conti.get("texts", []):
        body = t.get("lines") or {}
        for lang in ("ko", "en", "ja"):
            for v in (body.get(lang) or []):
                if str(v).strip():
                    lines.append(str(v).strip())
    for t in data.get("texts", []) or []:
        if isinstance(t, dict) and isinstance(t.get("caption"), str):
            cap = _strip_style_words(t["caption"])
            cap = re.sub(r"\bmultilingual\b\s*", "", cap, flags=re.IGNORECASE)
            for line in lines:               # the caption describes the box; the
                if len(line) < 4:            # words stay in the conti (short glyphs
                    for quoted in (f'"{line}"', f"'{line}'", f"“{line}”"):
                        cap = cap.replace(quoted, " ")
                    continue
                cap = cap.replace(line, " ")
            # a stripped word must not leave a dangling clause behind
            cap = re.sub(r"\s*\b(?:of|at|from|near|beside|on|to)\s+the\s*,", ",", cap)
            cap = re.sub(r"\s*\b(?:of|at|from|near|beside)\s*,", ",", cap)
            t["caption"] = re.sub(r"\s{2,}", " ", re.sub(r"\s+([.,;:])", r"\1", cap)).strip()
    return data


def _artwork_check(conti: dict, characters: dict | None = None):
    def check(data: dict) -> list[dict]:
        return validate.validate_artwork(data, conti, characters)
    return check


def _run_artwork(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    """The artist: one finished page per model call, captions only (no geometry)."""
    project = _read_json(root / "project.json")
    plan = _read_json(root / "episodes" / ep / "plan" / "page-story-plan.json")
    episode = _read_json(root / "episodes" / ep / "episode.json")
    bible = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})
    page_total = int(plan.get("page_total", len(plan.get("pages", []))))
    block = _block_from_pages(pages) if pages else block
    wanted = list(pages) if pages else block_pages(page_total, block)

    cards = {c["id"]: c for c in bible.get("characters", [])}
    objects = {o["id"]: o for o in bible.get("objects", [])}
    cast = [cards[c] for c in episode.get("cast", []) if c in cards]
    art_style = str(project.get("art_style", ""))

    system = _system_prompt(stage)
    pages_dir = root / "episodes" / ep / "pages"
    files: list[str] = []
    issues: list[dict] = []
    done = 0

    for n in wanted:
        conti_path = pages_dir / f"page-{n:03d}.conti.json"
        sheet_path = pages_dir / f"page-{n:03d}.sheet.json"
        if not conti_path.is_file():
            raise StageError(f"missing conti for page {n} — run stage 5 (콘티) first")
        if not sheet_path.is_file():
            raise StageError(f"missing layout for page {n} — run stage 7 (레이아웃) first")
        conti = _read_json(conti_path)
        sheet = _read_json(sheet_path)

        boxes = []
        drawn_i = 0
        for it in sheet.get("items", []):
            if it.get("label") == "text":
                boxes.append({"kind": "text", "id": it.get("ref_id"), "box": it.get("bbox")})
            else:
                drawn_i += 1
                boxes.append({"kind": "panel", "n": drawn_i, "box": it.get("bbox")})

        box_lines = "\n".join(
            f"- {'panel ' + str(b['n']) if b['kind'] == 'panel' else 'text ' + str(b.get('id'))}: "
            f"{_pos_hint(b['box'], 1, 1)}"
            for b in boxes if isinstance(b.get("box"), list)
        )

        text_ids = [t.get("id") for t in conti.get("texts", [])]
        user = (
            f"# Project\n{_project_brief(project, episode)}\n\n"
            f"# Cast cards — describe from these; never write a name\n"
            f"{json.dumps(cast, ensure_ascii=False, indent=2)}\n\n"
            f"# Objects that may be drawn\n"
            f"{json.dumps(list(objects.values()), ensure_ascii=False, indent=2)}\n\n"
            f"# This page's conti (the plan — your notes, not the page)\n"
            f"{json.dumps(conti, ensure_ascii=False, indent=2)}\n\n"
            f"# The page's boxes in page ratios (0..1), in reading order\n"
            f"{box_lines}\n\n"
            f"# Page style hint\n{conti.get('style', '')}\n"
            f"adapter/art style: {art_style}\n\n"
            f"# Task\nYou are the manga artist. Draw page {n} in words.\n"
            f"Write the whole page again — do not copy the conti's beats.\n"
            f"Return exactly one object:\n"
            "{\"page\": %d, \"summary_caption\": \"...\", "
            "\"panels\": [{\"n\": <panel number>, \"caption\": \"...\"}], "
            "\"texts\": [{\"id\": \"<text id>\", \"caption\": \"...\"}]}\n"
            "Rules: one panels entry per panel (n must be 1..%d), one texts entry for "
            "every text id %s. For a panel decide whether it carries the place or drops "
            "it for the figure — only the panels that establish the place describe a "
            "background. Say where inside the panel each figure stands and how two "
            "people relate, in words. Fold light and texture into the sentence. Use the "
            "cast card's descriptor for the panel that anchors a character and its "
            "identifier_label elsewhere; never write a character's name. No coordinates, "
            "no panel-position prefix like 'Top-left panel:', no instructions to the "
            "model." % (n, drawn_i, json.dumps(text_ids, ensure_ascii=False))
        )
        if feedback:
            user += f"\n\n# The user asks\n{feedback.strip()}"

        if dry:
            return {"dry": True, "system": system, "user": user,
                    "note": f"artwork prompt for page {n}"}

        data, page_issues, tries = _ask_until_valid(stage, system, user, caller,
                                             _artwork_check(conti, cards), feedback)
        # the mechanical fixes run whether or not the model's reply was clean
        data = _sanitize_artwork(data, conti, cards)
        page_issues = validate.validate_artwork(data, conti, cards)
        errs = validate.errors(page_issues)
        issues += page_issues
        if errs:
            raise StageError(
        f"page {n} artwork still fails validation "
        f"({_error_count(page_issues)} errors): "
        + _first_error(page_issues) + _more_errors(page_issues)
    )
        if isinstance(data, dict):
            # the boxes this page was drawn against; stage 9 compares it
            data.setdefault("geometry", build.panel_geometry_key(sheet))
        art_path = pages_dir / f"page-{n:03d}.art.json"
        _write_json(art_path, data)
        files.append(_rel(root, art_path))
        done += 1
        events.emit(root.name, "stage.progress", stage=stage.id, episode=ep,
                    block=block, index=done, total=len(wanted),
                    label=f"page {n}", page=n)

    return {"note": f"artwork for pages {wanted[0]}..{wanted[-1]}", "files": files, "issues": issues}


LANG_NAME = {"ko": "Korean", "en": "English", "ja": "Japanese"}


def _apply_artwork(sheet: dict, art: dict, lang: str = "ko") -> dict:
    """Put the artist's captions onto the sheet's boxes. Boxes never move."""
    out = json.loads(json.dumps(sheet))
    summary = out.setdefault("summary", {})
    if str(art.get("summary_caption", "")).strip():
        # the summary's lettering clause is normalised the same way the text
        # captions are — it must promise exactly the language the page renders
        cap = str(art["summary_caption"]).strip()
        cap = re.sub(
            r"\b(?:Korean|English|Japanese)\b"
            r"(?:\s*(?:,\s*(?:and\s*)?|/\s*|\band\s+)\b(?:Korean|English|Japanese)\b)*",
            LANG_NAME.get(lang, "Korean"),
            cap,
            flags=re.IGNORECASE,
        )
        summary["caption"] = cap

    panels = {int(p.get("n", 0)): str(p.get("caption", "")).strip() for p in art.get("panels", [])}
    texts = {str(t.get("id")): str(t.get("caption", "")).strip() for t in art.get("texts", [])}
    # fallbacks, used only for sheets written before the wiring keys existed:
    # build sorts text boxes by id, and drawn boxes by panel number.
    panel_order = [panels[n] for n in sorted(panels)]
    text_order = [texts[k] for k in sorted(texts)]

    drawn_i = 0
    text_i = 0
    for item in out.get("items", []):
        if item.get("label") == "text":
            cap = texts.get(str(item.get("ref_id")))
            if cap is None:
                cap = text_order[text_i] if text_i < len(text_order) else None
            text_i += 1
        else:
            n = None
            note = str(item.get("note", ""))
            if note.startswith("panel-"):
                try:
                    n = int(note.split("-", 1)[1])
                except ValueError:
                    n = None
            cap = panels.get(n) if n is not None else None
            if cap is None:
                cap = panel_order[drawn_i] if drawn_i < len(panel_order) else None
            drawn_i += 1
        if cap:
            if item.get("label") == "text":
                # the caption names the language the lettering renders in; the
                # artist writes it before the compile language is known, so the
                # whole language run ("Korean, English and Japanese") collapses
                # to this sheet's one language here.
                cap = re.sub(
                    r"\b(?:Korean|English|Japanese)\b"
                    r"(?:\s*(?:,\s*(?:and\s*)?|/\s*|\band\s+)\b(?:Korean|English|Japanese)\b)*",
                    LANG_NAME.get(lang, "Korean"),
                    cap,
                    flags=re.IGNORECASE,
                )
            item["caption"] = cap
    return out


# =========================================================== stage 9 prompts
def _run_prompts(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    project = _read_json(root / "project.json")
    plan = _read_json(root / "episodes" / ep / "plan" / "page-story-plan.json")
    page_total = int(plan.get("page_total", len(plan.get("pages", []))))
    block = _block_from_pages(pages) if pages else block
    wanted = list(pages) if pages else block_pages(page_total, block)
    style = build.negative_style(project)

    pages_dir = root / "episodes" / ep / "pages"
    prompts_dir = root / "episodes" / ep / "prompts"
    files: list[str] = []
    issues: list[dict] = []
    done = 0

    for n in wanted:
        sheet_path = pages_dir / f"page-{n:03d}.sheet.json"
        art_path = pages_dir / f"page-{n:03d}.art.json"
        if not sheet_path.is_file():
            raise StageError(f"missing layout for page {n} — run stage 7 (레이아웃) first")
        if not art_path.is_file():
            raise StageError(f"missing artwork for page {n} — run stage 8 (만화가) first")
        sheet = _read_json(sheet_path)
        art = _read_json(art_path)
        key = art.get("geometry")
        if key:
            # the drawing is bound to the panel boxes, not to the lettering boxes
            if key != build.panel_geometry_key(sheet):
                raise StageError(
                    f"page {n} panels moved since it was drawn — "
                    "draw the page again (stage 8)"
                )
        elif art_path.stat().st_mtime < sheet_path.stat().st_mtime:
            raise StageError(
                f"artwork for page {n} is older than its panel boxes — "
                "the page was re-boxed, so draw it again (stage 8)"
            )
        lang = project.get("languages", {}).get("default", "ko")
        draft = _apply_artwork(sheet, art, lang)
        if not (isinstance(draft.get("width"), int)
                and isinstance(draft.get("height"), int)):
            raise StageError(
                f"page {n}: the sheet has no canvas width/height - rebuild "
                "stage 7 (layout) before compiling prompts")
        draft_issues = validate.validate_draft(draft, project)
        issues += [i for i in draft_issues if i["code"] not in ("page.panel-count",)]
        prompt_text = build.compile_draft(draft)
        prompt_obj = json.loads(prompt_text[prompt_text.index("{"):])
        width, height = draft.get("width") or 0, draft.get("height") or 0
        issues += [i for i in validate.validate_prompt(prompt_obj, width, height, project)
                   if i["code"] not in ("page.panel-count",)]
        if not dry:
            _write_text(prompts_dir / f"page-{n:03d}.prompt.txt", prompt_text + "\n")
            _write_text(prompts_dir / f"page-{n:03d}.negative.txt", build.negative(style) + "\n")
        files += [
            _rel(root, prompts_dir / f"page-{n:03d}.prompt.txt"),
            _rel(root, prompts_dir / f"page-{n:03d}.negative.txt"),
        ]
        done += 1
        events.emit(root.name, "stage.progress", stage=stage.id, episode=ep,
                    block=block, index=done, total=len(wanted),
                    label=f"page {n}", page=n)

    errs = validate.errors(issues)
    res = {
        "note": f"prompts {'(dry run) ' if dry else ''}compiled for pages {wanted[0]}..{wanted[-1]}"
                + ("" if not errs else f" · {len(errs)} error(s)"),
        "warnings": [i["message"] for i in validate.warnings(issues)],
        "files": files,
        "issues": issues,
    }
    if dry:
        res["system"] = "결정적 단계(코드 실행)입니다. AI 프롬프트가 없습니다."
        res["user"] = f"만화가 원고 → 프롬프트 컴파일\n대상 페이지: {wanted}\n스타일: {style}\n출력: page-NNN.prompt.txt, page-NNN.negative.txt"
    return res


# ================================================================ comic stages
def _comic_brief_text(root: Path, ep: str) -> str:
    """The comic brief — brief.md, else the wizard's novel.txt (comic saves either)."""
    src = root / "episodes" / ep / "source"
    return _read_text(src / "brief.md") or _read_text(src / "novel.txt")


def _run_comic_brief(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    """Stage comic-1: accept the moment-sequence brief. No novel, just a brief."""
    eproot = root / "episodes" / ep
    episode = _read_json(eproot / "episode.json")
    gate = eproot / "source" / "APPROVED"
    if gate.is_file() and not feedback:
        return {"note": "source gate already stamped", "files": [], "issues": []}

    brief = eproot / "source" / "brief.md"
    novel = eproot / "source" / "novel.txt"
    road = episode.get("source_origin", "provided")

    if road == "provided":
        text = _read_text(brief).strip() or _read_text(novel).strip()
        if not text:
            raise StageError("브리프가 없습니다. 위저드에서 짧은 이야기를 입력하세요.")
        _write_text(brief, text if text.endswith("\n") else text + "\n")
        _write_text(gate, f"provided · {_today()}\n")
        return {"note": "brief kept verbatim",
                "files": [_rel(root, brief), _rel(root, gate)], "issues": []}

    raw = _read_text(brief).strip() or _read_text(novel).strip()
    if not raw:
        raise StageError("전제/장르/개요가 없습니다. 위저드에서 입력하세요.")
    project = _read_json(root / "project.json")
    system = _system_prompt(stage)
    user = (
        f"# Project\n{_project_brief(project, episode)}\n\n"
        f"# Road\n{road}\n\n"
        f"# Input\n{raw}\n\n"
        f"# Task\nWrite this comic's brief now, exactly as this stage's document "
        "defines. Plain prose only — no title, no JSON, no commentary."
    )
    if feedback:
        user += f"\n\n# The user asks\n{feedback.strip()}"
    if dry:
        return {"dry": True, "system": system, "user": user}

    text = str(_ask(stage, system, user, caller, json_mode=False)).strip()
    if len(text) < 80:
        raise StageError("the authored brief is too short to be usable")
    _write_text(brief, text + "\n")
    _write_text(gate, f"{road} · {_today()}\n")
    return {"note": f"authored from {road}",
            "files": [_rel(root, brief), _rel(root, gate)], "issues": []}


def _comic_plan_check(project: dict):
    def check(data: dict) -> list[dict]:
        return validate.validate_comic_plan(data, project)
    return check


def _run_comic_plan(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    """Stage comic-5: plan the pages as a sequence of still moments (no cuts)."""
    project = _read_json(root / "project.json")
    episode = _read_json(root / "episodes" / ep / "episode.json")
    brief = _comic_brief_text(root, ep)

    prev = _read_json(root / "episodes" / ep / "plan" / "comic-plan.json", None)
    existing_block = ""
    scope = ""
    if prev and pages:
        existing_block = f"\n# Current plan\n{json.dumps(prev, ensure_ascii=False, indent=2)}\n"
        scope = (
            f"Rewrite ONLY pages {sorted(set(pages))}, keeping page_total at "
            f"{prev.get('page_total')}. Return those pages only:\n"
        )

    raw_target = episode_pages if episode_pages is not None else project.get("episode_pages")
    try:
        target_pages = int(raw_target) if raw_target is not None else 4
    except Exception:
        target_pages = 4
    target_pages = max(4, min(32, target_pages))

    system = _system_prompt(stage)
    base = (
        f"# Project\n{_project_brief(project, episode)}\n"
        f"{existing_block}\n"
        f"# Brief\n{brief}\n\n"
        f"# Task\nPlan this comic as exactly {target_pages} still frames "
        f"(page_total = {target_pages}), exactly as this stage's document defines.\n"
        + scope + "Return the plan object it defines."
    )
    if dry:
        return {"dry": True, "system": system, "user": base}

    if prev and pages:
        def check(data: dict) -> list[dict]:
            merged = {**prev, "pages": _merge_pages(prev.get("pages", []), data.get("pages", []))}
            merged["page_total"] = prev.get("page_total")
            return validate.validate_comic_plan(merged, project)

        data, issues, tries = _ask_until_valid(stage, system, base, caller, check, feedback)
        if validate.errors(issues):
            raise StageError(
        "the comic plan still fails validation after "
        f"{tries} attempts ({_error_count(issues)} errors): "
        + _first_error(issues) + _more_errors(issues)
    )
        plan = {**prev, "pages": _merge_pages(prev.get("pages", []), data.get("pages", []))}
        plan.setdefault("slug", prev.get("slug", root.name))
        plan.setdefault("moment_basis", prev.get("moment_basis", ""))
    else:
        data, issues, tries = _ask_until_valid(stage, system, base, caller, _comic_plan_check(project), feedback)
        if validate.errors(issues):
            raise StageError(
        "the comic plan still fails validation after "
        f"{tries} attempts ({_error_count(issues)} errors): "
        + _first_error(issues) + _more_errors(issues)
    )
        plan = data

    page_total = int(plan["page_total"])
    plan["page_total"] = page_total
    pages_out = sorted(plan.get("pages", []), key=lambda p: int(p.get("page", 0)))
    for i, page in enumerate(pages_out, start=1):
        page.setdefault("page", i)
        page["block"] = block_of(int(page["page"]))
    plan["pages"] = pages_out

    plan_path = root / "episodes" / ep / "plan" / "comic-plan.json"
    _write_json(plan_path, plan)
    episode["page_total"] = page_total
    _write_json(root / "episodes" / ep / "episode.json", episode)
    gate = root / "episodes" / ep / "plan" / "APPROVED"
    _write_text(gate, f"{plan.get('moment_basis', '')} · {_today()}\n")
    return {"note": f"{page_total} frames planned",
            "files": [_rel(root, plan_path), _rel(root, gate)], "issues": issues}


def _run_comic_scene(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    """Stage comic-6: one still frame + lettering per page (no panels)."""
    project = _read_json(root / "project.json")
    tier = project.get("canvas", {}).get("tier", "M")
    episode = _read_json(root / "episodes" / ep / "episode.json")
    plan = _read_json(root / "episodes" / ep / "plan" / "comic-plan.json")
    bible = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})
    brief = _comic_brief_text(root, ep)

    cards = {c["id"]: c for c in bible.get("characters", [])}
    cast = [cards[c] for c in episode.get("cast", []) if c in cards]

    page_total = int(plan.get("page_total", len(plan.get("pages", []))))
    block = _block_from_pages(pages) if pages else block
    wanted = block_pages(page_total, block)
    selected = [p for p in (pages or wanted) if p in wanted] or wanted
    slice_ = [p for p in plan.get("pages", []) if int(p.get("page", 0)) in set(selected)]
    if not slice_:
        raise StageError(f"no comic-plan pages for {selected}")

    system = _system_prompt(stage)
    base = (
        f"# Project\n{_project_brief(project, episode)}\n\n"
        f"# Canvas tier {tier}: every bbox is a page ratio, 0..1 on each axis "
        "(centre 0.5, 0.5); never a pixel coordinate\n\n"
        f"# Cast cards\n{json.dumps(cast, ensure_ascii=False, indent=2)}\n\n"
        f"# Plan (pages {selected[0]}..{selected[-1]})\n"
        f"{json.dumps(slice_, ensure_ascii=False, indent=2)}\n\n"
        f"# Brief\n{brief}\n\n"
        f"# Task\nDraw the scene for each of pages {selected} now, exactly as this "
        f"stage's document defines. Return {{\"pages\": [<scene>...]}} for those pages only."
    )
    if feedback:
        base += f"\n\n# The user asks\n{feedback.strip()}"
    if dry:
        return {"dry": True, "system": system, "user": base}

    def check(data: dict) -> list[dict]:
        scenes = data.get("pages") or (data if isinstance(data, list) else [])
        out: list[dict] = []
        if not scenes:
            out.append(validate.issue("error", "comic-scene.none", "reply", "no pages in the reply"))
        for sc in scenes:
            out += validate.validate_comic_scene(sc, project)
        return out

    data, issues, tries = _ask_until_valid(stage, system, base, caller, check, feedback)
    if validate.errors(issues):
        raise StageError(
        "the scene still fails validation after "
        f"{tries} attempts ({_error_count(issues)} errors): "
        + _first_error(issues) + _more_errors(issues)
    )

    scenes = data.get("pages") or (data if isinstance(data, list) else [])
    files = []
    for sc in scenes:
        n = int(sc.get("page", 0))
        if n not in selected:
            continue
        p = root / "episodes" / ep / "pages" / f"page-{n:03d}.scene.json"
        _write_json(p, sc)
        files.append(_rel(root, p))
    return {"note": f"comic scenes for pages {selected[0]}..{selected[-1]}", "files": files, "issues": issues}


def _run_comic_prompts(root: Path, stage: Stage, ep: str, caller, dry, feedback, pages, ids, cuts, block, episode_pages=None) -> dict:
    """Stage comic-7: compile each still frame into a Type C prompt (deterministic)."""
    project = _read_json(root / "project.json")
    plan = _read_json(root / "episodes" / ep / "plan" / "comic-plan.json")
    bible = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})
    page_total = int(plan.get("page_total", len(plan.get("pages", []))))
    block = _block_from_pages(pages) if pages else block
    wanted = list(pages) if pages else block_pages(page_total, block)
    style = build.negative_style(project)
    lang = project.get("languages", {}).get("default", "ko")
    characters = {c["id"]: c for c in bible.get("characters", [])}

    pages_dir = root / "episodes" / ep / "pages"
    prompts_dir = root / "episodes" / ep / "prompts"
    files: list[str] = []
    issues: list[dict] = []
    plan_pages = {int(p.get("page", 0)): p for p in plan.get("pages", [])}

    for n in wanted:
        scene_path = pages_dir / f"page-{n:03d}.scene.json"
        if not scene_path.is_file():
            raise StageError(f"missing comic scene for page {n} — run comic-6 (장면) first")
        scene = _read_json(scene_path)
        issues += validate.validate_comic_scene(scene, project)
        # a page is the next frame of one running moment, not a fresh picture —
        # tell the page what it continues and the single thing that changes
        pp = plan_pages.get(n, {})
        prev = plan_pages.get(n - 1, {})
        bits: list[str] = []
        if page_total > 1:
            bits.append(f"This is frame {n} of {page_total} — one continuous moment in one place, read in order.")
        if prev.get("moment"):
            bits.append(f"It continues directly from the previous frame: {str(prev['moment']).strip().rstrip('.')}.")
        if pp.get("state_in"):
            si = re.sub(r"^\s*page\s*\d+\s*[:.\-]\s*", "", str(pp["state_in"]), flags=re.I).strip().rstrip(".")
            if si:
                bits.append(f"It opens in the state carried in: {si}.")
        # `change` belongs to page 2 onward — page 1 has nothing before it
        if n >= 2 and pp.get("change"):
            ch = re.sub(r"^\s*page\s*\d+\s*[:.\-]\s*", "", str(pp["change"]), flags=re.I).strip().rstrip(".")
            if ch:
                bits.append(f"The only thing that changes here: {ch}.")
        continuity = " ".join(bits) or None
        # the place's colour/light (plan) and the page's count tags close the
        # style line, the way the reference does
        girls = boys = others = 0
        for cid in (scene.get("characters") or []):
            low = str(characters.get(cid, {}).get("descriptor", "")).lower()
            if low.startswith("she is") or " woman" in low or "girl" in low:
                girls += 1
            elif low.startswith("he is") or " man" in low or "boy" in low:
                boys += 1
            else:
                others += 1
        tag_parts = []
        if girls:
            tag_parts.append(f"{girls}girl")
        if boys:
            tag_parts.append(f"{boys}boy")
        if others:
            tag_parts.append(f"{others}other")
        look = str(plan.get("look", "")).strip()
        scene_tags = str(plan.get("tags", "")).strip().strip(", ")
        # reference order: palette/light/skin, then the count tags, then the
        # scene and wardrobe tags
        style_suffix = ", ".join([p for p in (look, *tag_parts, scene_tags) if p])
        draft = build.compile_single_frame(
            scene, project, characters, lang,
            continuity=continuity, style_suffix=style_suffix or None,
        )
        issues += validate.validate_draft(draft, project)
        prompt_text = build.compile_draft(draft)
        prompt_obj = json.loads(prompt_text[prompt_text.index("{"):])
        width, height = draft.get("width") or 0, draft.get("height") or 0
        issues += validate.validate_prompt(prompt_obj, width, height, project)
        if not dry:
            _write_text(prompts_dir / f"page-{n:03d}.prompt.txt", prompt_text + "\n")
            _write_text(prompts_dir / f"page-{n:03d}.negative.txt", build.negative(style) + "\n")
        files += [
            _rel(root, prompts_dir / f"page-{n:03d}.prompt.txt"),
            _rel(root, prompts_dir / f"page-{n:03d}.negative.txt"),
        ]

    errs = validate.errors(issues)
    res = {
        "note": f"comic prompts {'(dry run) ' if dry else ''}compiled for pages {wanted[0]}..{wanted[-1]}"
                + ("" if not errs else f" · {len(errs)} error(s)"),
        "warnings": [i["message"] for i in validate.warnings(issues)],
        "files": files,
        "issues": issues,
    }
    if dry:
        res["system"] = "결정적 단계(코드 실행)입니다. AI 프롬프트가 없습니다."
        res["user"] = f"장면 → 단일 프레임 프롬프트 컴파일\n대상 페이지: {wanted}\n언어: {lang}\n스타일: {style}\n출력: page-NNN.prompt.txt, page-NNN.negative.txt"
    return res


# ================================================================== dispatch
_RUNNERS = {
    "manga-1-source": _run_source,
    "manga-3-bible": _run_bible,
    "manga-4-conti": _run_conti,
    "manga-6-page-plan": _run_page_plan,
    "manga-5-layout": _run_layout,
    # comic (Type C): a sequence of still frames, no cut splitting
    "comic-1-brief": _run_comic_brief,
    "comic-5-plan": _run_comic_plan,
    "comic-6-scene": _run_comic_scene,
    "comic-7-prompts": _run_comic_prompts,
}


def run(
    slug: str,
    stage_id: str,
    *,
    ep: str | None = None,
    block: int = 1,
    caller: Caller | None = None,
    dry: bool = False,
    feedback: str | None = None,
    pages: list[int] | None = None,
    ids: list[str] | None = None,
    cuts: list[dict] | None = None,
    episode_pages: int | None = None,
    actor: str = "ui",
) -> dict:
    stage = registry.BY_ID.get(stage_id)
    if stage is None:
        raise StageError(f"unknown stage {stage_id!r}")
    stage_id = stage.id
    root = _root(slug)

    if stage.scope == "episode" and not ep:
        raise StageError(f"{stage_id} is an episode stage — an episode is required")

    missing = [
        registry.render(req, ep)
        for req in stage.requires
        if not (root / registry.render(req, ep)).exists()
    ]
    if missing:
        raise StageError("run these first: " + ", ".join(missing))

    if stage.mode == "present":
        return {"stage": stage_id, "note": "project.json already holds the settings", "files": [], "issues": []}

    if not dry:
        existing = _stage_files(root, stage, ep)
        if existing:
            # emit_event=False: this snapshot backs up the whole stage's files
            # before the run rewrites a few of them. Reporting all of them as
            # "changed" made the feed's page number wrong — a retake of page 7
            # looked like a rewrite of page 1. The accurate list comes from the
            # runner's result, emitted below.
            history.snapshot(root, existing, stage=stage_id, note=feedback or "",
                             episode=ep, actor=actor, emit_event=False)

    # A stage takes minutes, so a browser watching it needs the edges, not just
    # the snapshot in the middle: start, then the work, then how it ended and
    # how long it took. The write event in history.snapshot carries the files.
    events.emit(slug, "stage.start", stage=stage_id, episode=ep, block=block, actor=actor,
                dry=bool(dry))
    # A stage takes minutes, so a browser watching it needs the edges, not just
    # the snapshot in the middle: start, then the work, then how it ended and
    # how long it took. The write event in history.snapshot carries the files.
    _t0 = _time.monotonic()
    runner = _RUNNERS[stage_id]
    try:
        result = runner(root, stage, ep, caller, dry, feedback, pages, ids, cuts, block, episode_pages)
    except BaseException as exc:
        events.emit(slug, "stage.end", stage=stage_id, episode=ep, ok=False,
                    note=str(exc)[:300], dur=round(_time.monotonic() - _t0, 1), actor=actor)
        raise
    result.setdefault("stage", stage_id)
    result["dry"] = bool(dry)
    events.emit(slug, "stage.end", stage=stage_id, episode=ep, ok=True,
                note=result.get("note", ""), dur=round(_time.monotonic() - _t0, 1),
                actor=actor)

    # The page plan is derived, never authored: every conti write re-derives it
    # in the same run, so the conti screen always shows the current plan and the
    # plan gate appears the moment the last page exists. A plan failure belongs
    # on the conti result, not as a failed conti run.
    if stage_id == "manga-4-conti" and not dry and ep:
        plan_stage = registry.BY_ID["manga-6-page-plan"]
        try:
            plan_result = _run_page_plan(root, plan_stage, ep, None, False,
                                         None, None, None, None, block, None)
            result["derived_page_plan"] = plan_result.get("note", "")
            for f in plan_result.get("files") or []:
                if f not in result.setdefault("files", []):
                    result["files"].append(f)
            result.setdefault("issues", []).extend(
                i for i in (plan_result.get("issues") or [])
                if i.get("level") == "error")
        except StageError as exc:
            result.setdefault("issues", []).append(
                validate.issue("error", "plan.derive-failed",
                               f"page {block * 4}", str(exc)))

    # the write event, after the work, with what actually changed. A retake of
    # one page rewrites one conti and the boxes derived from it; the browser
    # follows those file names to the page being worked on.
    changed = [f for f in (result.get("files") or [])]
    if changed:
        events.emit(slug, "write", stage=stage_id, episode=ep, actor=actor,
                    note=result.get("note", ""), files=changed)
    return result


# -------------------------------------------------------------- retemplate
def _template_panel_count(template_id: str) -> int | None:
    """Panel count of a layout from either library, or None when unknown."""
    moss = build.moss_layout(template_id)
    if moss is not None:
        return len(moss.get("panels", []))
    tpl = next((t for t in build.library().get("templates", []) if t.get("id") == template_id), None)
    tiers = (tpl or {}).get("tiers") or []
    if not tiers:
        return None
    return max(len(tier.get("panels", [])) for tier in tiers)


def retemplate_plan(slug: str, ep: str, page: int, template_id: str,
                    actor: str = "ui") -> dict:
    """Set a page's layout. The layout lives in the conti now (stage 7), so this
    is the same write as `retemplate` — the plan is derived and never holds a
    template."""
    return retemplate(slug, ep, page, {"template_id": template_id}, actor=actor)


def retemplate(slug: str, ep: str, page: int, layout: dict,
               actor: str = "ui") -> dict:
    """Swap a page's layout template, re-validate, and rebuild that page.

    The conti is the source of truth, so the change is made there first; the
    build then re-derives the boxes from the new template. A template with the
    wrong panel count is refused — the conti and the template must agree. So is
    a template another page of the episode already uses.
    """
    root = _root(slug)
    project = _read_json(root / "project.json")
    path = root / "episodes" / ep / "pages" / f"page-{page:03d}.conti.json"
    if not path.is_file():
        raise StageError(f"no conti for page {page}")

    new_id = layout.get("template_id")
    if new_id:
        pages_dir = root / "episodes" / ep / "pages"
        for other in sorted(pages_dir.glob("page-*.conti.json")):
            n = int(other.stem.split("-")[1].split(".")[0])
            if n == page:
                continue
            try:
                c = _read_json(other)
            except Exception:
                continue
            if (c.get("layout") or {}).get("template_id") == new_id:
                raise StageError(
                    f"layout {new_id} is already on page {n} — "
                    "a layout is used on one page of the episode only"
                )

    conti = _read_json(path)
    history.snapshot(root, [_rel(root, path)], stage="manga-4-conti",
                     note=f"retemplate page {page}", episode=ep, actor=actor)
    conti.setdefault("layout", {}).update(layout)

    # a template has its own tier sizes, so re-seat the panels into it in
    # reading order — otherwise two panels can land on the same box
    tpl = next((t for t in build.library()["templates"]
                if t["id"] == conti["layout"].get("template_id")), None)
    if tpl:
        index = 0
        for tier_index, tier in enumerate(tpl["tiers"]):
            for _ in range(len(tier["panels"])):
                if index < len(conti.get("panels", [])):
                    conti["panels"][index]["tier"] = tier_index
                    index += 1

    issues = validate.validate_conti(conti, project)
    if validate.errors(issues):
        raise StageError("that template does not fit this page: " + _first_error(issues))

    _write_json(path, conti)
    # boxes are deterministic, so rebuild them here. The artist's captions were
    # written for the old boxes, so they are left alone and go stale — the prompt
    # stage refuses until the page is drawn again (a model call the user starts).
    sheet_result = run(slug, "manga-5-layout", ep=ep, pages=[page])
    return {
        "conti": {"stage": "manga-4-conti", "note": f"page {page} · template {conti['layout'].get('template_id')}",
                  "files": [_rel(root, path)], "issues": issues},
        "sheet": sheet_result,
        "needs_redraw": True,
    }


# -------------------------------------------------------------- orchestrate
def _blocks_of(root: Path, ep: str) -> int:
    plan = _read_json(root / "episodes" / ep / "plan" / "page-story-plan.json", None)
    total = int(plan.get("page_total", len(plan.get("pages", [])))) if plan else 0
    if not total:
        project = _read_json(root / "project.json", {})
        total = int(project.get("episode_pages") or 0)
    if not total:
        pages = root / "episodes" / ep / "pages"
        total = len(list(pages.glob("page-*.conti.json"))) if pages.is_dir() else 0
    return max(1, (total + 3) // 4) if total else 0


def _page_total(root: Path, ep: str, project: dict | None = None) -> int:
    """The episode's page count: the derived plan when it exists, else the
    project's episode_pages, else the contis already written."""
    plan = _read_json(root / "episodes" / ep / "plan" / "page-story-plan.json", None)
    total = int(plan.get("page_total") or 0) if plan else 0
    if not total:
        project = project if project is not None else _read_json(root / "project.json", {})
        total = int(project.get("episode_pages") or 0)
    if not total:
        d = root / "episodes" / ep / "pages"
        total = len(list(d.glob("page-*.conti.json"))) if d.is_dir() else 0
    return total


def _block_done(root: Path, ep: str, stage_id: str, block: int, page_total: int) -> bool:
    pages = block_pages(page_total, block)
    if stage_id == "manga-4-conti":
        return all((root / "episodes" / ep / "pages" / f"page-{n:03d}.conti.json").is_file() for n in pages)
    if stage_id == "manga-5-layout":
        return all((root / "episodes" / ep / "pages" / f"page-{n:03d}.sheet.json").is_file() for n in pages)
    if stage_id == "manga-8-artwork":
        return all((root / "episodes" / ep / "pages" / f"page-{n:03d}.art.json").is_file() for n in pages)
    if stage_id == "manga-9-prompts":
        return all((root / "episodes" / ep / "prompts" / f"page-{n:03d}.prompt.txt").is_file() for n in pages)
    if stage_id == "comic-6-scene":
        return all((root / "episodes" / ep / "pages" / f"page-{n:03d}.scene.json").is_file() for n in pages)
    if stage_id == "comic-7-prompts":
        return all((root / "episodes" / ep / "prompts" / f"page-{n:03d}.prompt.txt").is_file() for n in pages)
    return False


def orchestrate(
    slug: str,
    episode: str | None = None,
    *,
    caller: Caller | None = None,
    from_n: int = 1,
    to_n: int = 9,
    actor: str = "ui",
) -> dict:
    """Run the table in order for one episode, stopping where a human must decide.

    Stages whose gate exists are skipped; the block stages build only the blocks
    that are not done. A failure stops the run and says where, so nothing is
    silently skipped.
    """
    root = _root(slug)
    project = _read_json(root / "project.json")
    log: list[dict] = []

    if not episode:
        eps = project.get("episodes", [])
        episode = eps[-1] if eps else None
    if not episode:
        raise StageError("no episode to run — add one in the wizard")

    mode = project.get("mode", "manga")
    for stage in registry.STAGES_BY_MODE.get(mode, registry.MANGA_STAGES):
        if not (from_n <= stage.n <= to_n):
            continue

        statuses = registry.status_for(root, project, episode, None)
        row = next((r for r in statuses if r.id == stage.id), None)
        if row is None or row.state == "unavailable":
            log.append({"stage": stage.id, "n": stage.n, "status": "skipped",
                        "note": row.reason if row else ""})
            continue
        if row.state == "blocked":
            log.append({"stage": stage.id, "n": stage.n, "status": "blocked", "note": row.reason})
            return {"ok": False, "stopped_at": stage.id, "episode": episode, "log": log}

        if stage.per_block:
            nblocks = _blocks_of(root, episode)
            if nblocks == 0:
                log.append({"stage": stage.id, "n": stage.n, "status": "blocked",
                            "note": "no page plan yet"})
                return {"ok": False, "stopped_at": stage.id, "episode": episode, "log": log}
            plan = _read_json(root / "episodes" / episode / "plan" / "page-story-plan.json", {})
            page_total = int(plan.get("page_total", nblocks * 4))
            ran = 0
            for b in range(1, nblocks + 1):
                if _block_done(root, episode, stage.id, b, page_total):
                    log.append({"stage": stage.id, "n": stage.n, "block": b, "status": "done-skip"})
                    continue
                try:
                    res = run(slug, stage.id, ep=episode, block=b, caller=caller, actor=actor)
                except StageError as e:
                    log.append({"stage": stage.id, "n": stage.n, "block": b,
                                "status": "error", "note": str(e)})
                    return {"ok": False, "stopped_at": f"{stage.id} block {b}",
                            "episode": episode, "log": log}
                ran += 1
                log.append({"stage": stage.id, "n": stage.n, "block": b, "status": "ok",
                            "note": res.get("note"),
                            "errors": len(validate.errors(res.get("issues", [])))})
            if ran == 0:
                log.append({"stage": stage.id, "n": stage.n, "status": "done-skip"})
            continue

        if row.state == "done":
            log.append({"stage": stage.id, "n": stage.n, "status": "done-skip"})
            continue

        try:
            res = run(slug, stage.id, ep=episode, caller=caller, actor=actor)
        except StageError as e:
            log.append({"stage": stage.id, "n": stage.n, "status": "error", "note": str(e)})
            return {"ok": False, "stopped_at": stage.id, "episode": episode, "log": log}
        log.append({"stage": stage.id, "n": stage.n, "status": "ok", "note": res.get("note"),
                    "errors": len(validate.errors(res.get("issues", [])))})

    return {"ok": True, "episode": episode, "log": log}


# --------------------------------------------------------------------- review
_REVIEW_CACHE: dict[tuple[str, str], tuple[float, list[dict]]] = {}


def _episode_issues(root: Path, slug: str, ep: str) -> list[dict]:
    """The one episode validation, shared by every stage review.

    A review is not its own set of checks: it reports what the episode audit
    says. The result is cached on the newest page/plan mtime so the UI can poll
    without re-running the whole audit every second.
    """
    from ..validation.episode import check as episode_check
    ep_dir = root / "episodes" / ep
    stamp = 0.0
    for pattern in ("pages/page-*.json", "plan/page-story-plan.json"):
        for p in ep_dir.glob(pattern):
            stamp = max(stamp, p.stat().st_mtime)
    key = (slug, ep)
    hit = _REVIEW_CACHE.get(key)
    if hit and hit[0] == stamp:
        return [dict(i) for i in hit[1]]
    issues = episode_check(slug, ep, root)
    _REVIEW_CACHE[key] = (stamp, [dict(i) for i in issues])
    return issues


def review(slug: str, stage_id: str, *, ep: str | None = None, block: int = 1) -> dict:
    """What a stage produced, and whether it still validates — without running."""
    stage = registry.BY_ID.get(stage_id)
    if stage is None:
        raise StageError(f"unknown stage {stage_id!r}")
    root = _root(slug)
    project = _read_json(root / "project.json")

    files: list[str] = []
    if stage.per_block and ep:
        # scope review files/updated_at to the current 4-page block
        page_total = _page_total(root, ep, project)
        wanted = block_pages(page_total, block)
        if stage_id == "manga-4-conti":
            for n in wanted:
                p = root / "episodes" / ep / "pages" / f"page-{n:03d}.conti.json"
                if p.is_file():
                    files.append(_rel(root, p))
        elif stage_id == "manga-5-layout":
            for n in wanted:
                p = root / "episodes" / ep / "pages" / f"page-{n:03d}.sheet.json"
                if p.is_file():
                    files.append(_rel(root, p))
        elif stage_id == "manga-8-artwork":
            for n in wanted:
                p = root / "episodes" / ep / "pages" / f"page-{n:03d}.art.json"
                if p.is_file():
                    files.append(_rel(root, p))
        elif stage_id == "manga-9-prompts":
            for n in wanted:
                for p in sorted((root / "episodes" / ep / "prompts").glob(f"page-{n:03d}*.prompt.txt")) if (root / "episodes" / ep / "prompts").is_dir() else []:
                    files.append(_rel(root, p))
                neg = root / "episodes" / ep / "prompts" / f"page-{n:03d}.negative.txt"
                if neg.is_file():
                    files.append(_rel(root, neg))
        else:
            for pattern in stage.produces:
                for path in registry.matches(root, registry.render(pattern, ep, block)):
                    files.append(_rel(root, path))
    else:
        for pattern in stage.produces:
            for path in registry.matches(root, registry.render(pattern, ep)):
                files.append(_rel(root, path))

    issues: list[dict] = []
    summary: dict[str, Any] = {}

    if stage_id == "manga-1-source" and ep:
        episode = _read_json(root / "episodes" / ep / "episode.json", {})
        novel = root / "episodes" / ep / "source" / "novel.txt"
        brief = root / "episodes" / ep / "source" / "brief.md"
        summary["road"] = episode.get("source_origin")
        summary["approved"] = (root / "episodes" / ep / "source" / "APPROVED").is_file()
        summary["chars"] = len(_read_text(novel)) if novel.is_file() else len(_read_text(brief))
        summary["excerpt"] = _read_text(novel)[:600] if novel.is_file() else _read_text(brief)[:600]
    elif stage_id == "manga-4-refsheets":
        pool = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})
        rows = []
        for bucket in ("characters", "objects"):
            for c in pool.get(bucket, []):
                card_dir = root / "bible" / "characters" / c["id"]
                prompt_path = card_dir / "sheet.prompt.txt"
                sheet_text = ""
                if prompt_path.is_file():
                    try:
                        sheet_text = prompt_path.read_text(encoding="utf-8").strip()
                    except Exception:
                        sheet_text = ""
                rows.append({
                    "id": c["id"], "bucket": bucket,
                    "name": c.get("name") or {},
                    "identifier_label": c.get("identifier_label"),
                    "descriptor": c.get("descriptor"),
                    "sheet": (c.get("reference") or {}).get("sheet"),
                    "approved": (c.get("reference") or {}).get("approved"),
                    "sheet_text": sheet_text,
                })
        summary["cast"] = rows
    elif stage_id == "manga-3-bible":
        pool = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})
        episode = _read_json(root / "episodes" / ep / "episode.json", {}) if ep else {}
        issues = validate.validate_bible(pool, episode.get("cast"))
        summary["cast"] = [
            {"id": c["id"], "name": c.get("name"), "identifier_label": c.get("identifier_label"),
             "descriptor": c.get("descriptor"), "anchors": c.get("anchors"),
             "reference": c.get("reference")}
            for c in pool.get("characters", [])
        ]
    elif stage_id == "manga-6-page-plan" and ep:
        plan = _read_json(root / "episodes" / ep / "plan" / "page-story-plan.json", None)
        contis = []
        for p in sorted((root / "episodes" / ep / "pages").glob("page-*.conti.json")):
            try:
                contis.append(_read_json(p))
            except Exception:
                pass
        if plan:
            issues = validate.validate_derived_plan(plan, contis, project)
            summary["page_total"] = plan.get("page_total")
            summary["pages"] = [
                {"page": p.get("page"), "page_function": p.get("page_function"),
                 "page_type": p.get("page_type"), "story_job": p.get("story_job"),
                 "cut_count": p.get("cut_count"), "cut_shapes": p.get("cut_shapes"),
                 "focus_cuts": p.get("focus_cuts"),
                 "rhythm": p.get("rhythm"), "source_span": p.get("source_span")}
                for p in plan.get("pages", [])
            ]
    elif stage_id == "manga-4-conti" and ep:
        page_total = _page_total(root, ep, project)
        contis = []
        for n in range(1, page_total + 1):
            p = root / "episodes" / ep / "pages" / f"page-{n:03d}.conti.json"
            if not p.is_file():
                continue
            conti = _read_json(p)
            layout = conti.get("layout") or {}
            contis.append({"page": n, "panels": len(conti.get("panels", [])),
                           "texts": len(conti.get("texts", [])),
                           "page_type": conti.get("page_type"),
                           "rhythm": conti.get("rhythm"),
                           "focus_cuts": build.focus_cuts_of(conti),
                           "template_suggestion": layout.get("template_id"),
                           "story_job": conti.get("story_job"),
                           "conti": conti})
        issues += _episode_issues(root, slug, ep)
        summary["pages"] = contis
    elif stage_id == "manga-5-layout" and ep:
        page_total = _page_total(root, ep, project)
        pages = []
        for n in range(1, page_total + 1):
            sheet = root / "episodes" / ep / "pages" / f"page-{n:03d}.sheet.json"
            if not sheet.is_file():
                continue
            draft = _read_json(sheet)
            issues += validate.validate_draft(draft, project)
            conti_path = root / "episodes" / ep / "pages" / f"page-{n:03d}.conti.json"
            conti = _read_json(conti_path, {}) if conti_path.is_file() else {}
            layout = conti.get("layout") or {}
            pages.append({"page": n, "panels": sum(1 for it in draft.get("items", []) if it.get("label") != "text"),
                          "texts": sum(1 for it in draft.get("items", []) if it.get("label") == "text"),
                          "width": draft.get("width"), "height": draft.get("height"),
                          "template_suggestion": layout.get("template_id"),
                          "focus_cuts": build.focus_cuts_of(conti)})
        issues += _episode_issues(root, slug, ep)
        summary["pages"] = pages
    elif stage_id == "manga-8-artwork" and ep:
        page_total = _page_total(root, ep, project)
        pages = []
        for n in range(1, page_total + 1):
            art_path = root / "episodes" / ep / "pages" / f"page-{n:03d}.art.json"
            if not art_path.is_file():
                continue
            art = _read_json(art_path)
            conti_path = root / "episodes" / ep / "pages" / f"page-{n:03d}.conti.json"
            conti = _read_json(conti_path, {}) if conti_path.is_file() else {}
            if conti:
                pool = _read_json(root / "bible" / "characters.json", {"characters": [], "objects": []})
                cards = {c["id"]: c for c in pool.get("characters", [])} | {
                    o["id"]: o for o in pool.get("objects", [])
                }
                issues += validate.validate_artwork(art, conti, cards)
            layout = conti.get("layout") or {}
            pages.append({
                "page": n,
                "panels": len(art.get("panels", [])),
                "texts": len(art.get("texts", [])),
                "summary_caption": art.get("summary_caption"),
                "panel_captions": art.get("panels", []),
                "text_captions": art.get("texts", []),
                "template_suggestion": layout.get("template_id"),
                "focus_cuts": build.focus_cuts_of(conti),
            })
        summary["pages"] = pages
    elif stage_id == "manga-9-prompts" and ep:
        page_total = _page_total(root, ep, project)
        pages = []
        for n in range(1, page_total + 1):
            prompt_path = root / "episodes" / ep / "prompts" / f"page-{n:03d}.prompt.txt"
            sheet_path = root / "episodes" / ep / "pages" / f"page-{n:03d}.sheet.json"
            if not prompt_path.is_file():
                continue
            draft = _read_json(sheet_path, {}) if sheet_path.is_file() else {}
            conti_path = root / "episodes" / ep / "pages" / f"page-{n:03d}.conti.json"
            conti = _read_json(conti_path, {}) if conti_path.is_file() else {}
            layout = conti.get("layout") or {}
            row = {"page": n,
                   "panels": sum(1 for it in draft.get("items", []) if it.get("label") != "text") if draft else None,
                   "texts": sum(1 for it in draft.get("items", []) if it.get("label") == "text") if draft else None,
                   "width": draft.get("width"), "height": draft.get("height"),
                   "template_suggestion": layout.get("template_id"),
                   "focus_cuts": build.focus_cuts_of(conti)}
            pages.append(row)
        summary["pages"] = pages
    elif stage_id == "comic-1-brief" and ep:
        episode = _read_json(root / "episodes" / ep / "episode.json", {})
        brief = root / "episodes" / ep / "source" / "brief.md"
        summary["road"] = episode.get("source_origin")
        summary["approved"] = (root / "episodes" / ep / "source" / "APPROVED").is_file()
        summary["chars"] = len(_read_text(brief))
        summary["excerpt"] = _read_text(brief)[:600]
    elif stage_id == "comic-5-plan" and ep:
        plan = _read_json(root / "episodes" / ep / "plan" / "comic-plan.json", None)
        if plan:
            issues = validate.validate_comic_plan(plan, project)
            summary["page_total"] = plan.get("page_total")
            summary["pages"] = plan.get("pages", [])
    elif stage_id in ("comic-6-scene", "comic-7-prompts") and ep:
        plan = _read_json(root / "episodes" / ep / "plan" / "comic-plan.json", {"page_total": 0})
        page_total = int(plan.get("page_total", 0))
        rows = []
        for n in range(1, page_total + 1):
            scene_path = root / "episodes" / ep / "pages" / f"page-{n:03d}.scene.json"
            if stage_id == "comic-7-prompts" and not (root / "episodes" / ep / "prompts" / f"page-{n:03d}.prompt.txt").is_file():
                continue
            if not scene_path.is_file():
                continue
            scene = _read_json(scene_path)
            if stage_id == "comic-6-scene":
                issues += validate.validate_comic_scene(scene, project)
            rows.append({"page": n, "texts": len(scene.get("texts", [])), "scene": scene})
        summary["pages"] = rows

    updated_at = None
    if files:
        try:
            mtimes = []
            for f in files:
                fp = root / f
                if fp.is_file():
                    mtimes.append(fp.stat().st_mtime)
            if mtimes:
                from datetime import datetime
                updated_at = datetime.fromtimestamp(max(mtimes)).isoformat(timespec="seconds")
        except Exception:
            updated_at = None

    stale: list[int] = []
    if ep and stage.per_block:
        try:
            stale = registry.stale_pages(root, ep, stage_id, block)
        except Exception:
            stale = []
    return {
        "stage": stage_id,
        "exists": bool(files),
        "files": files,
        "issues": issues,
        "error_count": len(validate.errors(issues)),
        "warning_count": len(validate.warnings(issues)),
        "summary": summary,
        "history": history.list_snapshots(root, stage_id)[:20],
        "updated_at": updated_at,
        "stale": bool(stale),
        "stale_pages": stale,
        "stale_reason": (
            f"이전 단계가 변경됨 — 아래 결과는 낡았습니다 "
            f"({', '.join(str(p) for p in stale)}p). 다시 실행하세요."
            if stale else None
        ),
    }


# --------------------------------------------------------------------- misc
def _first_error(issues: list[dict]) -> str:
    e = validate.errors(issues)
    return f"{e[0]['where']}: {e[0]['message']}" if e else "unknown"


def _today() -> str:
    from datetime import date

    return date.today().isoformat()


def status(slug: str, ep: str | None = None) -> list[dict]:
    root = _root(slug)
    project = _read_json(root / "project.json")
    episode = _read_json(root / "episodes" / ep / "episode.json", {}) if ep else None
    return [s.__dict__ for s in registry.status_for(root, project, ep, episode)]
