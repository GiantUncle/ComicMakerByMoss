"""One episode audit, used by the verify endpoint and the stage reviews.

There is one validation of an episode. This module owns it. `tools/check_episode.py`
is a thin CLI around `check()`; the API's `verify_run` runs that CLI; and a stage
review reports the same list instead of assembling a smaller one of its own.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

REPO = Path(__file__).resolve().parents[3]


def check(slug: str, ep: str, root: Path | None = None) -> list[dict]:
    """Every rule, on every page of one episode, from the files on disk."""
    # imported here: app.stages.__init__ pulls the runner, which imports this
    # module; a module-level import would close that cycle.
    from ..stages import build, validate
    from . import layout as vlayout
    from .lettering import over_heads as lettering_over_heads
    from .lettering_capacity import capacity as lettering_capacity
    from .composition import (
        composition_issues,
        page_issues as composition_page_issues,
        page_balance_issues,
        text_balance_issues,
    )
    from .captions import caption_names_issues
    from .objects import orphan_detail_issues

    root = root or Path(os.environ.get("CM_PROJECTS", REPO / "projects")) / slug
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    pages_dir = root / "episodes" / ep / "pages"
    novel_path = root / "episodes" / ep / "source" / "novel.txt"
    source = novel_path.read_text(encoding="utf-8") if novel_path.is_file() else ""

    issues: list[dict] = []

    # ---- contis are the source; the plan is a derived summary of them
    contis = []
    for conti_path in sorted(pages_dir.glob("page-*.conti.json")):
        contis.append(json.loads(conti_path.read_text(encoding="utf-8")))

    plan_type: dict[int, str] = {}
    plan_path = root / "episodes" / ep / "plan" / "page-story-plan.json"
    if plan_path.is_file():
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        issues += validate.validate_derived_plan(plan, contis, project)
        plan_type = {
            int(p.get("page", 0)): str(p.get("page_type") or "")
            for p in plan.get("pages", [])
        }
    else:
        issues.append(validate.issue("error", "episode.no-plan", "plan",
                                     "page-story-plan.json is missing"))

    plan_rows: dict[int, dict] = {}
    assessment_path = root / "episodes" / ep / "source" / "assessment.json"
    if assessment_path.is_file():
        try:
            assessment = json.loads(assessment_path.read_text(encoding="utf-8"))
            plan_rows = {int(r.get("page")): r
                         for r in (assessment.get("page_breakdown") or [])
                         if r.get("page")}
        except Exception:
            plan_rows = {}

    for conti in contis:
        issues += validate.validate_conti(conti, project, require_layout=False)
        issues += validate.validate_page_grammar(
            conti, plan_rows.get(int(conti.get("page", 0))), project)
        issues += validate.validate_spatial_shots(conti, project)
        issues += validate.validate_carrier_audit(conti, source)
        issues += lettering_capacity(conti, project)

    issues += validate.validate_episode(contis, project, whole_episode=True)
    issues += vlayout.layout_policy_issues(contis, project)
    bible_path = root / "bible" / "characters.json"
    if bible_path.is_file():
        bible = json.loads(bible_path.read_text(encoding="utf-8"))
        issues += orphan_detail_issues(contis, bible)
        issues += caption_names_issues(pages_dir, bible, project)

    conti_by_page = {int(c.get("page", 0)): c for c in contis}

    issues += composition_page_issues(contis, project, plan_type)

    # ---- artwork: the artist's page must cover every panel and text
    art_pages: set[int] = set()
    for art_path in sorted(pages_dir.glob("page-*.art.json")):
        try:
            art = json.loads(art_path.read_text(encoding="utf-8"))
        except Exception as exc:
            issues.append(validate.issue("error", "art.bad-json", art_path.name,
                                         f"artwork is not parseable: {exc}"))
            continue
        art_page = int(art.get("page", 0) or 0)
        art_pages.add(art_page)
        conti = conti_by_page.get(art_page)
        if conti is None:
            issues.append(validate.issue("warning", "art.no-conti", art_path.name,
                                         "artwork has no matching conti page"))
            continue
        issues += validate.validate_artwork(art, conti)
    for page_n in sorted(conti_by_page):
        if page_n not in art_pages:
            issues.append(validate.issue(
                "warning", "art.not-checked", f"page {page_n}",
                "there is no artwork file for this page - its art is not checked"))

    # ---- the same check, straight off the layout boxes
    from ..pageshape import load as load_layout, problems as shape_problems
    seen_shape: dict[tuple, int] = {}
    index_by_id = {row["id"]: row for row in build.layout_index()}
    for conti in contis:
        tpl = (conti.get("layout") or {}).get("template_id")
        where = f"page {conti.get('page', '?')}"
        if not tpl:
            issues.append(validate.issue("error", "episode.no-layout", where,
                                         "no layout.template_id"))
            continue
        layout = load_layout(tpl)
        if layout is not None:
            for p in shape_problems(layout, conti.get("split")):
                issues.append(validate.issue("error", "layout.wrong-shape", where, p))
        mapping = build.assign_panels(conti, project)
        pw, ph = mapping["width"], mapping["height"]
        boxes = [p["bbox"] for p in mapping.get("panels", [])]
        areas = [float((b[2] - b[0]) * (b[3] - b[1])) for b in boxes]
        total = sum(areas) or 1.0
        big = max(range(len(boxes)), key=lambda i: areas[i]) if boxes else None
        if big is None:
            continue
        sig = (len(boxes), tuple(round(a / total, 2) for a in areas))
        if sig in seen_shape:
            issues.append(validate.issue(
                "error", "episode.repeat-shape", where,
                f"this page composition is the same as page {seen_shape[sig]} "
                f"(template {tpl} vs its twin) - give each page its own cut shape"))
        else:
            seen_shape[sig] = int(conti.get("page", 0))

        # composition policy: a horizontal band page is the default. A big
        # side panel beside a small column is a character page (a full-body
        # figure), and a big top/bottom panel is a moment page.
        row = index_by_id.get(str(tpl).split("#")[0])
        if row is not None and conti.get("layout"):
            focus = plan_type.get(int(conti.get("page", 0)), "")
            page_type = str(conti.get("page_type") or focus)
            wants_character = page_type in ("character_intro", "reaction")
            wants_moment = page_type in ("character_intro", "reaction", "reveal", "action")
            orient = row.get("orientation")
            dn = int(row.get("dominant_n") or 0)
            boxes = row.get("bboxes") or []
            if 1 <= dn <= len(boxes):
                bb = boxes[dn - 1]
                cx = (bb[0] + bb[2]) / 2
                side = cx < 0.4 or cx > 0.6
                if orient == "mixed" and side and not wants_character:
                    issues.append(validate.issue(
                        "error", "layout.big-side-without-character", where,
                        "the big side panel is for a character page (a full-body "
                        "figure); this page is not that - use horizontal bands"))
                if orient == "mixed" and not side and not wants_moment:
                    issues.append(validate.issue(
                        "error", "layout.big-panel-without-focus", where,
                        "a dominant top/bottom panel is for a person or a key "
                        "moment; this page has neither - use horizontal bands"))
                if orient == "columns" and not row.get("equal"):
                    issues.append(validate.issue(
                        "error", "layout.columns-not-montage", where,
                        "full-height columns are for an equal montage; use "
                        "horizontal bands"))

        # the page's focus cut - the one carrying the most dialogue - must be
        # in the largest panel.
        talk: dict[int, int] = {}
        for t in conti.get("texts", []):
            if str(t.get("kind") or "") not in ("dialogue", "thought", "shout"):
                continue
            src = t.get("source") or {}
            lines = t.get("lines") or {}
            body = src.get("ko") or next(iter(src.values()), "")
            if not body:
                body = "".join(lines.get("ko") or [])
            n = t.get("panel_ref")
            if isinstance(n, int) and n in mapping["assigned"]:
                talk[n] = talk.get(n, 0) + len(str(body))
        if talk:
            focus_n = max(talk, key=talk.get)
            area = lambda b: float((b[2] - b[0]) * (b[3] - b[1]))
            cut_box = mapping["assigned"][focus_n].get("bbox")
            biggest = max((area(p["bbox"]) for p in mapping.get("panels", [])),
                          default=0.0)
            if cut_box and area(cut_box) < biggest - 1.0:
                issues.append(validate.issue(
                    "error", "layout.focus-not-largest", where,
                    f"the cut with the most dialogue is panel {focus_n}, but its "
                    "panel is not the page's largest - the dominant panel must "
                    "carry the focus cut"))

    # ---- lettering against the figures: a balloon never covers a face.
    # The current conti of every page is checked, whether or not a sheet or
    # prompt was rebuilt: the page state is the truth, not a stale artifact.
    for page_n, conti in sorted(conti_by_page.items()):
        issues += lettering_over_heads(conti, project)
        issues += composition_issues(conti, project)
        issues += page_balance_issues(conti, project)
        issues += text_balance_issues(conti, project)

    # ---- prompts: parse, required fields, canvas
    from ..derive import preview as preview_model
    prompts_dir = root / "episodes" / ep / "prompts"
    prompt_pages: set[int] = set()
    for prompt_path in sorted(prompts_dir.glob("page-*.prompt.txt")):
        text = prompt_path.read_text(encoding="utf-8")
        sheet_path = pages_dir / prompt_path.name.replace("prompt.txt", "sheet.json")
        width, height = None, None
        if sheet_path.is_file():
            sheet = json.loads(sheet_path.read_text(encoding="utf-8"))
            width, height = sheet.get("width"), sheet.get("height")
        page_no = int(prompt_path.stem.split("-")[1].split(".")[0])
        prompt_pages.add(page_no)
        conti_path = pages_dir / f"page-{page_no:03d}.conti.json"
        if conti_path.is_file() and conti_path.stat().st_mtime > prompt_path.stat().st_mtime:
            issues.append(validate.issue(
                "warning", "prompt.not-checked", f"page {page_no}",
                "the stored prompt is older than the conti - it is not checked "
                "(compile the page again to verify it)"))
            continue
        try:
            obj = json.loads(text[text.index("{"):])
        except Exception as exc:
            issues.append(validate.issue("error", "prompt.bad-json", prompt_path.name,
                                         f"prompt is not parseable: {exc}"))
            continue
        for i in validate.validate_prompt(obj, width or 0, height or 0, project):
            issues.append({**i, "where": f"{prompt_path.name}/{i.get('where', '')}"})

        # the compiled caption decides what the preview draws. A spoken line
        # whose caption resolves to plain lettering or a rectangle has lost its
        # balloon, even if the conti still has one.
        conti = conti_by_page.get(page_no) or {}
        by_ref = {str(t.get("id")): t for t in conti.get("texts", [])}
        for it in obj.get("items", []):
            if it.get("label") != "text":
                continue
            src = by_ref.get(str(it.get("ref_id")))
            if not src:
                continue
            kind = str(src.get("kind") or "").lower()
            if kind not in ("dialogue", "thought", "shout"):
                continue
            style = preview_model._text_style(str(it.get("caption") or ""))
            if style not in ("balloon", "thought"):
                issues.append(validate.issue(
                    "error", "text.dialogue-without-balloon",
                    f"{prompt_path.name}/{it.get('ref_id')}",
                    "the compiled caption does not resolve to a balloon - a "
                    "spoken line must keep its balloon in the prompt"))

    return issues
