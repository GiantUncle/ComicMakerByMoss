"""Deterministic validation — the scripts decide, not the model.

Two things are checked, at every stage:

- **Structure.** Only the fields the schema defines, and every field the schema
  requires. A compiled prompt carries no wiring key: `ref_id` is dropped at
  compile time, so finding one means the build skipped a step.
- **Geometry.** The one rule a comic cannot bend: **panel boxes never overlap.**
  Balloons and lettering may sit over each other and over a panel, but two コマ
  cannot share a pixel. Boxes must also stay inside the canvas and be big enough
  to hold their lettering.

Every problem is a machine-readable issue, so the runner can hand the list
straight back to the model and ask for a fix — the stage is not done until the
errors are gone.
"""

from __future__ import annotations

import re
from typing import Any

from ..validation.issues import (
    OVERLAP_ABS as _OVERLAP_ABS,
    area as _area,
    errors,
    is_inset as _is_inset,
    issue,
    overlap as _overlap,
    overlaps_matter as _overlaps_matter,
    warnings,
)
from ..validation.layout import (
    layout_panel_count as _layout_panel_count,
    layout_vec as _layout_vec,
    near as _near_vec,
    panel_size_issues as _panel_size_issues,
    focus_shape_problems as _focus_shape_problems,
)
from .. import units
from . import build

LABELS = ("object", "character", "text", "panel", "subject")
DRAWN = ("object", "character", "panel", "subject")
DRAFT_ITEM_FIELDS = {
    "label", "caption", "bbox", "text", "tags", "palette",
    "note", "identity", "salience", "colors", "ref_id", "chain",
}
PROMPT_ITEM_FIELDS = {"label", "caption", "bbox", "text", "tags", "palette", "chain"}
KINDS = ("dialogue", "narration", "sfx", "thought", "sign", "title")
STRATEGIES = ("routine", "thought", "character", "space", "pair", "ensemble")
BUBBLES = ("round", "jagged", "rect", "oval", "none", "solid")
# conti-first: page-level intent and cut shape are declared by the conti author,
# and the layout must satisfy them.
PAGE_TYPES = (
    "character_intro", "dialogue", "debate", "montage", "process",
    "reaction", "reveal", "action", "transition",
)
RHYTHMS = ("varied", "repeat")
SHAPES = ("tall", "wide", "square", "close", "any")
SLUG = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
STYLE_WORDS = (
    "gouache", "watercolor", "watercolour", "lineart", "line art", "painterly",
    "3d render", "cgi", "photograph", "cel shading", "brushwork",
)

# How each lettering role must be named in a caption. The preview and the model
# both read the caption to tell a balloon from a narration box, so a narration
# called a balloon is drawn as one (that is exactly what used to happen).
CARRIER_WORDS: dict[str, tuple[str, ...]] = {
    "narration": ("narration", "caption", "rectangular box"),
    "dialogue": ("dialogue", "balloon", "bubble"),
    "thought": ("thought", "cloud"),
    "sfx": ("sound effect", "sound-effect", "sfx", "lettering"),
    "sign": ("sign", "signage", "lettering"),
    "title": ("title",),
}


def restates_line(caption: str, line: str) -> bool:
    """Does the caption quote a real run of the lettering?

    A shared common word is not a quotation: an English line "with" sits in
    "a box with a thin outline" but says nothing about the lettering. A run is
    quoted when it is a CJK phrase of at least five glyphs, or a Latin phrase
    of at least three words (or one long word). That keeps the rule about
    copied words and not about spelling.
    """
    s = str(line).strip()
    if not s:
        return False
    low = caption.lower()
    if re.search(r"[\u3000-\u9fff\uac00-\ud7af]", s):
        return len(s) >= 5 and s in caption
    words = s.split()
    if len(words) >= 3:
        return " ".join(words) in low
    if len(words) == 2:
        return len(s) >= 8 and s.lower() in low
    return len(s) >= 12 and s.lower() in low

# An overlap smaller than this is treated as boxes merely touching.
# ------------------------------------------------------------------ items core
def _min_font(height: int) -> float:
    return max(9.0, 11.0 * height / 1536)


def _check_bbox(box: Any, width: int, height: int) -> str | None:
    if not isinstance(box, list) or len(box) != 4:
        return "bbox must be [x1, y1, x2, y2]"
    if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in box):
        return "bbox must be four numbers"
    x1, y1, x2, y2 = box
    if not (x1 < x2 and y1 < y2):
        return "bbox must have positive width and height"
    if not (0 <= x1 and 0 <= y1 and x2 <= width and y2 <= height):
        space = "page (0..1)" if (width, height) == (1.0, 1.0) \
            else f"{width}x{height} canvas"
        return f"bbox {box} escapes the {space}"
    return None


def _check_items(
    items: list[dict],
    width: int,
    height: int,
    project: dict | None,
    *,
    compiled: bool,
) -> list[dict]:
    out: list[dict] = []
    allowed = PROMPT_ITEM_FIELDS if compiled else DRAFT_ITEM_FIELDS
    cl = build.script("compile_layout.py")
    min_font = _min_font(height)

    for i, item in enumerate(items):
        where = f"items[{i}]"
        if not isinstance(item, dict):
            out.append(issue("error", "item.not-object", where, "item must be an object"))
            continue

        unknown = set(item) - allowed
        if unknown:
            out.append(issue("error", "item.unknown-field", where,
                             f"unknown field(s) {sorted(unknown)}"))
        if compiled and "ref_id" in item:
            out.append(issue("error", "item.ref-id-leaked", where,
                             "compiled prompts carry no ref_id — the build must drop it"))

        label = item.get("label")
        if label not in LABELS:
            out.append(issue("error", "item.bad-label", where, f"label {label!r} is not one of {LABELS}"))
        cap_text = str(item.get("caption", ""))
        if not cap_text.strip():
            out.append(issue("error", "item.no-caption", where, "caption is empty"))
        # style belongs to the summary; a caption says what this box draws
        leaked = [w for w in STYLE_WORDS if w in cap_text.lower()]
        if leaked:
            out.append(issue("warning", "item.style-in-caption", where,
                             f"caption carries style words {leaked} — style lives in the summary "
                             "(prompt-formats.md §2)"))

        box_err = _check_bbox(item.get("bbox"), width, height)
        if box_err:
            out.append(issue("error", "item.bad-bbox", where, box_err))
            continue

        if label == "text":
            tw = str(item.get("ref_id") or where)
            body = item.get("text")
            if not isinstance(body, str) or not body.strip():
                out.append(issue("error", "item.text-empty", tw, "a text item needs lettering"))
            else:
                x1, y1, x2, y2 = item["bbox"]
                vertical = (y2 - y1) > (x2 - x1) * 1.15
                bw, bh = float(x2 - x1), float(y2 - y1)
                font = cl.implied_font_size(bw, bh, body, vertical)
                if font < min_font:
                    out.append(issue("error", "item.text-too-small", tw,
                                     f"lettering renders at ~{font:.0f}px (need >= {min_font:.0f}px) — "
                                     "enlarge this balloon or split the text into two boxes"))

    # the rule: panel boxes never overlap each other
    panels = [(i, it) for i, it in enumerate(items)
              if isinstance(it, dict) and it.get("label") in DRAWN and isinstance(it.get("bbox"), list)]
    def non_rect(it: dict) -> bool:
        """A diagonal/oval panel: its box is a stand-in, so its polygon may meet a
        neighbour. The dataset marks these; the tag survives compilation."""
        return any(
            str(t).startswith("shape:") and t != "shape:rectangular"
            for t in it.get("tags", [])
        )

    for a in range(len(panels)):
        for b in range(a + 1, len(panels)):
            ia, pa = panels[a]
            ib, pb = panels[b]
            if non_rect(pa) or non_rect(pb):
                continue
            if _overlaps_matter(pa["bbox"], pb["bbox"],
                                _OVERLAP_ABS) and not _is_inset(pa["bbox"], pb["bbox"]):
                pct = _overlap(pa["bbox"], pb["bbox"]) / min(_area(pa["bbox"]), _area(pb["bbox"])) * 100
                out.append(issue("error", "panels.overlap", f"items[{ia}]∩items[{ib}]",
                                 f"panel boxes overlap by {pct:.0f}% — コマ must never overlap. "
                                 "The only legal overlap is an inset, one panel inside another"))

    # ---- lettering: one panel per box, never on another box, never on a face
    lettering = [(i, it) for i, it in enumerate(items)
                 if isinstance(it, dict) and it.get("label") == "text"
                 and isinstance(it.get("bbox"), list)]
    for a in range(len(lettering)):
        for b in range(a + 1, len(lettering)):
            ia, ta = lettering[a]
            ib, tb = lettering[b]
            if _overlaps_matter(ta["bbox"], tb["bbox"], _OVERLAP_ABS):
                pct = _overlap(ta["bbox"], tb["bbox"]) / max(
                    1.0, min(_area(ta["bbox"]), _area(tb["bbox"]))) * 100
                out.append(issue("error", "texts.overlap", f"items[{ia}]∩items[{ib}]",
                                 f"text boxes overlap by {pct:.0f}% — lettering must not sit on lettering"))
    # A carrier is not required to stay inside one cut: a balloon that spills
    # a little past the cut border, or sits in the gutter between cuts, is
    # ordinary manga lettering. Only leaving the page canvas is an error, and
    # that is checked by `_check_bbox` above.

    # two boxes in one cut sharing a column read as one stack; spread them.
    # The tightest containing panel is the cut: an inset sits inside the
    # background frame too, and the frame is not where the lettering lives.
    def holder_of(box: list) -> int | None:
        inside = [(j, p) for j, p in panels if _is_inset(box, p["bbox"])]
        if not inside:
            return None
        return min(inside, key=lambda jp: _area(jp[1]["bbox"]))[0]

    by_panel: dict[int, list[tuple[int, list]]] = {}
    for i, t in lettering:
        holder = holder_of(t["bbox"])
        if holder is not None:
            by_panel.setdefault(holder, []).append((i, t["bbox"]))
    for holder, group in by_panel.items():
        pw = next((p["bbox"][2] - p["bbox"][0] for j, p in panels if j == holder), width)
        ph = next((p["bbox"][3] - p["bbox"][1] for j, p in panels if j == holder), height)
        carea = max(1.0, pw * ph)
        for i, b in group:
            area = max(0.0, (b[2] - b[0]) * (b[3] - b[1]))
            share = area / carea
            # a carrier that eats a cut leaves no room for the drawing
            if share > 0.40:
                out.append(issue("error", "text.carrier-too-large", f"items[{i}]",
                                 f"this carrier covers {share * 100:.0f}% of its cut — "
                                 "a balloon should leave the art most of the frame"))
        for a in range(len(group)):
            for b in range(a + 1, len(group)):
                ia, ba = group[a]
                ib, bb = group[b]
                ca, cb = (ba[0] + ba[2]) / 2, (bb[0] + bb[2]) / 2
                gap = max(ba[1], bb[1]) - min(ba[3], bb[3])
                short = min(ba[3] - ba[1], bb[3] - bb[1])
                # stacked narration captions are a normal two-box caption
                # block; a stack that reads as one column is a balloon problem
                caps = [str(next((it.get("caption", "") for k, it in lettering if k == j), ""))
                        for j in (ia, ib)]
                if not any(
                    "speech balloon" in cap or "dialogue text" in cap or "thought text" in cap
                    for cap in caps
                ):
                    continue
                # boxes in one column with less than a balloon-height between
                # them read as a single stack, whatever their width
                if gap < short and abs(ca - cb) <= pw * 0.02:
                    out.append(issue("error", "texts.same-column", f"items[{ia}]∩items[{ib}]",
                                     "two text boxes share one vertical column in a cut — "
                                     "spread them across the panel"))

    if project:
        lo = project.get("panels", {}).get("min", 1)
        hi = project.get("panels", {}).get("max", 8)
        n = len(panels)
        if not (lo <= n <= hi):
            out.append(issue("warning", "page.panel-count", "items",
                             f"{n} panels outside the project range {lo}..{hi}"))
        if n >= 5 and not project.get("detail_panels", False):
            out.append(issue("warning", "page.detail-cuts", "items",
                             f"{n} panels — five or more means small, detailed cuts, which "
                             "the model draws poorly. Turn on detailed cuts to allow this"))
    return out


# ------------------------------------------------------------------- surfaces
def validate_draft(draft: dict, project: dict | None = None) -> list[dict]:
    out: list[dict] = []
    width, height = draft.get("width"), draft.get("height")
    if not (isinstance(width, int) and isinstance(height, int) and width > 0 and height > 0):
        return [issue("error", "canvas.bad", "draft", "draft needs integer width and height")]
    if width % 16 or height % 16:
        out.append(issue("error", "canvas.not-multiple-16", "draft",
                         f"{width}x{height} must be a multiple of 16"))
    summary = draft.get("summary") or {}
    if not str(summary.get("caption", "")).strip():
        out.append(issue("error", "summary.no-caption", "summary", "summary.caption is empty"))
    items = draft.get("items")
    if not isinstance(items, list) or not items:
        return out + [issue("error", "items.empty", "draft", "items must be a nonempty array")]
    # the draft stores page ratios; the prompt check measures the canvas pixels
    metric = build.draft_px(draft)
    out += _check_items(metric.get("items", items), width, height, project,
                        compiled=False)
    return out


# The shape every reference prompt has (A/C in docs/reference-prompts): the
# root keys, the coordinate contract, and one object per item. A prompt that
# drifts from this is not a layout MOSS-Image was shown examples of.
REFERENCE_ROOT = ("summary", "items", "bbox_coord_space", "bbox_format")
REFERENCE_LABELS = ("object", "character", "text")


def validate_reference_shape(prompt: dict) -> list[dict]:
    out: list[dict] = []
    missing = [k for k in REFERENCE_ROOT if k not in prompt]
    if missing:
        out.append(issue("error", "prompt.reference-root", "prompt",
                         f"missing root key(s) {missing} — the reference layout has {list(REFERENCE_ROOT)}"))
    extra = [k for k in prompt if k not in REFERENCE_ROOT + ("width", "height")]
    if extra:
        out.append(issue("warning", "prompt.reference-extra", "prompt",
                         f"unexpected root key(s) {extra}"))
    for i, it in enumerate(prompt.get("items") or []):
        if not isinstance(it, dict):
            continue
        if it.get("label") not in REFERENCE_LABELS:
            out.append(issue("error", "prompt.reference-label", f"items[{i}]",
                             f"label {it.get('label')!r} is not one of {list(REFERENCE_LABELS)}"))
        if it.get("label") == "text" and not str(it.get("text") or "").strip():
            out.append(issue("error", "prompt.reference-text", f"items[{i}]",
                             "a text item carries no text"))
        box = it.get("bbox")
        if not (isinstance(box, list) and len(box) == 4
                and all(isinstance(v, (int, float)) for v in box)):
            out.append(issue("error", "prompt.reference-bbox", f"items[{i}]",
                             "bbox must be four numbers"))
    return out


def validate_prompt(prompt: dict, width: int, height: int, project: dict | None = None) -> list[dict]:
    """Validate a compiled prompt (abs_centralized / yxyx)."""
    out: list[dict] = []
    out += validate_reference_shape(prompt)
    summary = prompt.get("summary") or {}
    if not str(summary.get("caption", "")).strip():
        out.append(issue("error", "summary.no-caption", "summary", "summary.caption is empty"))
    if prompt.get("bbox_coord_space") != "abs_centralized" or prompt.get("bbox_format") != "yxyx":
        out.append(issue("error", "prompt.coord-space", "prompt",
                         "compiled prompts must be abs_centralized / yxyx"))
    items = prompt.get("items")
    if not isinstance(items, list) or not items:
        return out + [issue("error", "items.empty", "prompt", "items must be a nonempty array")]

    # centred yxyx -> absolute xyxy so the geometry checks read the same space
    absolute = []
    for it in items:
        box = it.get("bbox") if isinstance(it, dict) else None
        if isinstance(box, list) and len(box) == 4:
            y1, x1, y2, x2 = box
            absolute.append({**it, "bbox": [x1 + width / 2, y1 + height / 2,
                                            x2 + width / 2, y2 + height / 2]})
        else:
            absolute.append(it)
    out += _check_items(absolute, width, height, project, compiled=True)
    return out


# -------------------------------------------------------------------- conti
def _panel_size_problems(panels: list[dict],
                         focus_cuts: list[int] | None = None,
                         policy: dict | None = None) -> list[str]:
    """The messages of the shared layout geometry rule."""
    return [message for _, message in _panel_size_issues(
        panels, focus_cuts, policy)]


def validate_conti(conti: dict, project: dict, require_layout: bool = True) -> list[dict]:
    """One page of a conti.

    `require_layout=False` is the stage-5 check: the conti authors the content
    and the cuts, and the layout is chosen later for it. With
    `require_layout=True` (stages 7-9) the page must already carry a template
    whose panel count matches the cuts.
    """
    out: list[dict] = []
    where = f"page {conti.get('page', '?')}"

    if not str(conti.get("story_job", "")).strip():
        out.append(issue("error", "conti.no-story-job", where, "story_job is empty"))

    page_type = conti.get("page_type")
    if page_type not in PAGE_TYPES:
        out.append(issue("error", "conti.bad-page-type", where,
                         f"page_type {page_type!r} is not one of {PAGE_TYPES}"))
    rhythm = conti.get("rhythm", "varied")
    if rhythm not in RHYTHMS:
        out.append(issue("error", "conti.bad-rhythm", where,
                         f"rhythm {rhythm!r} must be varied or repeat"))
    # the moments this page is about: 0..3 panel numbers. It replaces the old
    # single/even binary, which could not say "this page has two focuses".
    raw_focus = conti.get("focus_cuts")
    if raw_focus is None and ("focus_cut" in conti or "split" in conti):
        focus_list = build.focus_cuts_of(conti)
    elif not isinstance(raw_focus, list):
        focus_list = []
        out.append(issue("error", "conti.focus-cuts", where,
                         "focus_cuts must be a list of panel numbers (0 to 3)"))
    else:
        focus_list = build.focus_cuts_of(conti)

    layout = conti.get("layout") or {}
    tier = layout.get("size_tier") or project.get("canvas", {}).get("tier", "M")
    policy = build.layout_policy(project)
    size = units.TIER_SIZES.get(tier)
    if size is None:
        out.append(issue("error", "conti.bad-tier", where, f"unknown size tier {tier!r}"))
    if layout.get("reading") not in ("rtl", "ltr"):
        out.append(issue("error", "conti.bad-reading", where, "reading must be rtl or ltr"))

    panels = conti.get("panels")
    if not isinstance(panels, list) or not panels:
        out.append(issue("error", "conti.no-panels", where,
                         "panels must be a nonempty array"))
        panels = []

    if require_layout:
        template_id = layout.get("template_id")
        want = _layout_panel_count(template_id)
        if want is None:
            out.append(issue("error", "conti.bad-template", where,
                             f"layout {template_id!r} is not in either library"))
        elif want != len(panels):
            out.append(issue("error", "conti.panel-mismatch", where,
                             f"layout {template_id} lays out {want} panels but the conti has {len(panels)}"))
        elif True:
            # judge the real boxes, not the base template's legacy shape: a
            # weighted layout resizes the base, and the catalog and the old
            # pageshape library do not always describe the same geometry.
            for problem in _focus_shape_problems(
                    template_id, layout, focus_list, policy):
                out.append(issue("error", "layout.wrong-shape", where, problem))
            single_focus = focus_list[0] if len(focus_list) == 1 else None
            try:
                real, _ = build.panel_boxes(
                    template_id, tier, layout.get("reading") or "rtl",
                    layout.get("weights"), layout.get("focus_share"),
                    single_focus, policy)
            except Exception:
                real = []
            if real:
                for problem in _panel_size_problems(
                        real, focus_list, policy):
                    out.append(issue("error", "layout.panel-too-small", where, problem))

    lo = project.get("panels", {}).get("min", 1)
    hi = project.get("panels", {}).get("max", 8)
    if not (lo <= len(panels) <= hi):
        out.append(issue("error", "conti.panel-count", where,
                         f"{len(panels)} panels outside the project range {lo}..{hi}"))

    band: dict[str, int] = {}
    panel_numbers = set()
    for i, panel in enumerate(panels):
        pw = f"{where}/panels[{i}]"
        n = panel.get("n")
        if not isinstance(n, int):
            out.append(issue("error", "conti.panel-no-n", pw,
                             "panel needs an integer n"))
            n = i + 1
        panel_numbers.add(n)
        if not str(panel.get("beat", "")).strip():
            out.append(issue("error", "conti.panel-no-beat", pw, "panel beat is empty"))
        if not isinstance(panel.get("tier"), int):
            out.append(issue("error", "conti.panel-no-tier", pw, "panel needs an integer tier"))
        shape = panel.get("shape")
        if shape is not None and shape not in SHAPES:
            out.append(issue("error", "conti.bad-shape", pw,
                             f"shape {shape!r} is not one of {SHAPES}"))
        if "focus" in panel and not isinstance(panel.get("focus"), bool):
            out.append(issue("error", "conti.bad-focus-mark", pw, "panel focus must be true or false"))
        anchor = panel.get("anchor_of")
        if anchor:
            band[anchor] = band.get(anchor, 0) + 1
        # the cut's own reading order, when declared: a figure id or "text"
        # (the next lettering item) - anything else is a typo the preview
        # would silently ignore
        beats = panel.get("beats")
        if beats is not None:
            if not isinstance(beats, list):
                out.append(issue("error", "conti.bad-beats", pw, "beats must be a list"))
            else:
                chars = {str(c) for c in panel.get("characters") or []}
                for j, b in enumerate(beats):
                    if not isinstance(b, str) or (b != "text" and b not in chars):
                        out.append(issue(
                            "error", "conti.bad-beats", pw,
                            f"beats[{j}] {b!r} is neither 'text' nor a character of this cut"))
    for cid, count in band.items():
        if count != 1:
            out.append(issue("error", "conti.anchor-count", where,
                             f"{cid} has {count} anchor panels (need exactly one)"))
    # The focus cuts are the panels the layout must make largest. The list is
    # the author's statement of how many moments the page is about; the panel
    # marks must agree with it exactly.
    panel_numbers_int = {n for n in panel_numbers if isinstance(n, int)}
    if len(focus_list) > 3:
        out.append(issue("error", "conti.focus-count", where,
                         f"focus_cuts lists {len(focus_list)} cuts — a page is "
                         "about at most 3 moments"))
    if len(set(focus_list)) != len(focus_list):
        out.append(issue("error", "conti.focus-dup", where,
                         f"focus_cuts {focus_list} repeats a cut"))
    for n in focus_list:
        if n not in panel_numbers_int:
            out.append(issue("error", "conti.focus-cut", where,
                             f"focus_cuts names {n}, which is not a panel of "
                             f"this page {sorted(panel_numbers_int)}"))
    focus_marks = sorted(p.get("n") for p in panels if p.get("focus") is True)
    if sorted(set(focus_list)) != focus_marks:
        out.append(issue("error", "conti.focus-marks", where,
                         f"focus_cuts {sorted(focus_list)} but the panels marked "
                         f"focus: true are {focus_marks}"))
    # the anchor panel is where the figure is fully drawn: a part-only frame
    # (extreme close-up, insert) cannot hold a whole person
    for i, panel in enumerate(panels):
        if panel.get("anchor_of") and str(panel.get("shot", "")) in ("extreme_close", "insert"):
            out.append(issue("error", "conti.anchor-on-part-shot", f"{where}/panels[{i}]",
                             f"{panel['anchor_of']} is anchored on a {panel['shot']} frame — "
                             "anchor a character where the whole figure is in frame"))

    texts = conti.get("texts", [])
    seen_ids = set()
    for i, text in enumerate(texts):
        tw = f"{where}/texts[{i}]"
        tid = text.get("id")
        if tid in seen_ids:
            out.append(issue("error", "conti.dup-text-id", tw, f"duplicate text id {tid!r}"))
        seen_ids.add(tid)
        if text.get("kind") not in KINDS:
            out.append(issue("error", "conti.bad-kind", tw, f"kind {text.get('kind')!r} is not one of {KINDS}"))
        if text.get("bubble") not in BUBBLES:
            out.append(issue("error", "conti.bad-bubble", tw, f"bubble {text.get('bubble')!r} is not one of {BUBBLES}"))
        # a carrier may be page-level: in the gutter between two cuts, or
        # straddling their border, when one line continues across them.
        # panel_ref then names no single cut and the checker judges the text
        # against every cut it overlaps.
        if text.get("panel_ref") is not None and text.get("panel_ref") not in panel_numbers:
            out.append(issue("error", "conti.bad-panel-ref", tw,
                             f"panel_ref {text.get('panel_ref')!r} matches no panel"))
        lines = text.get("lines") or {}
        for lang in ("ko", "en", "ja"):
            value = lines.get(lang)
            if not isinstance(value, list) or not value:
                out.append(issue("error", "conti.missing-lang", tw, f"lines.{lang} is missing"))
        # Equal line counts across languages are not required: the renderer
        # wraps each language to the box width on the page, and forcing equal
        # counts would break words (forbidden). Only the presence is checked.
        box = text.get("bbox")
        if box is None:
            out.append(issue(
                "error", "text.not-placed", tw,
                "the text has no bbox — the conti author places it; it is "
                "never auto-filled"))
        elif size is not None:
            err = _check_bbox(box, 1.0, 1.0)
            if err:
                out.append(issue("error", "conti.text-box-off-canvas", tw,
                                 f"{err} — move the whole box inside the page"))
        if isinstance(box, list) and len(box) == 4:
            bw = float(box[2]) - float(box[0])
            bh = float(box[3]) - float(box[1])
            # a horizontal balloon is wider than tall; the tall oval of a
            # vertical-lettering reference is a different shape, not this one
            kind = str(text.get("kind") or "")
            if (bw > 0 and bh > 0 and kind not in ("sfx", "sign", "title")):
                vertical = bool(text.get("vertical"))
                phys_h = bh * units.PAGE_ASPECT
                if vertical and phys_h <= bw:
                    out.append(issue(
                        "error", "text.bad-orientation", tw,
                        f"vertical text in a {bw:.3f}x{bh:.3f} (page ratio) box "
                        "— a vertical balloon is taller than wide"))
                elif not vertical and bw <= phys_h:
                    out.append(issue(
                        "error", "text.bad-orientation", tw,
                        f"horizontal text in a {bw:.3f}x{bh:.3f} (page ratio) box "
                        "— a horizontal balloon is wider than tall; move it to a "
                        "band that has the width, never stand it on end"))

    # --- lettering density -------------------------------------------------
    # A manga page is not a silent storyboard. The six reference pages carry
    # 6.3 balloons, 0.5 narration and 1.2 SFX over 4.7 cuts; a normal dialogue
    # page is 30-50% lighter, so the floor is one carrier per cut and 0.8
    # balloons per cut. Below that the page reads as a silent film.
    kinds: dict[str, int] = {}
    for text in texts:
        k = str(text.get("kind") or "")
        kinds[k] = kinds.get(k, 0) + 1
    balloons = kinds.get("dialogue", 0) + kinds.get("thought", 0) \
        + kinds.get("shout", 0)
    narration = kinds.get("narration", 0)
    sfx = kinds.get("sfx", 0)
    carriers = balloons + narration + sfx + kinds.get("sign", 0) \
        + kinds.get("title", 0)
    page_chars = 0
    for text in texts:
        for line in (text.get("lines") or {}).get("ko") or []:
            page_chars += len(str(line).strip())
    # These are a measured STANDARD, not a gate. A silent page (sneak, walk,
    # atmosphere) may carry zero balloons; the author decides. The check only
    # warns, with the count and the reference band, so the page can be judged.
    if len(panels) >= 2:
        need_carriers = max(3, len(panels))
        if carriers < need_carriers:
            out.append(issue(
                "warning", "lettering.too-sparse", where,
                f"{carriers} carrier(s) for {len(panels)} cuts and {page_chars} "
                "characters — the reference carries about one carrier per cut. "
                "A silent page is allowed when the scene is deliberately silent; "
                "if it is not, fill the beats with the speech, narration and SFX "
                "the scene has"))
        need_balloons = max(1, int(len(panels) * 0.4))
        if balloons < need_balloons:
            per = (page_chars / balloons) if balloons else page_chars
            out.append(issue(
                "warning", "lettering.few-balloons", where,
                f"{balloons} speech balloon(s) for {len(panels)} cuts "
                f"({per:.0f} chars per balloon, {page_chars} on the page) — the "
                "reference splits the same reading load into more, smaller "
                "balloons; split long lines at a sentence end"))
        if str(page_type) in ("action", "montage", "process") and sfx == 0:
            out.append(issue(
                "warning", "lettering.no-sfx", where,
                "an action page has no sound word — add the effect the beat "
                "makes (step, door, paper, breath, cough); a page with no SFX "
                "and no narration reads as a silent film"))
        if page_chars < 40:
            out.append(issue(
                "warning", "lettering.reading-load", where,
                f"{page_chars} characters over {len(panels)} cuts — the "
                "reference is ~80 per page. A silent page is legitimate when "
                "the scene is silent; then the sound belongs on the art (SFX), "
                "not missing"))

    return out


# ------------------------------------------------------------------ episode
def validate_page_grammar(conti: dict, plan_row: dict | None,
                          project: dict) -> list[dict]:
    """The page skeleton is derived, not chosen: plan type, focus count, cut range."""
    out: list[dict] = []
    where = f"page {conti.get('page', '?')}"
    page_type = str(conti.get("page_type") or "")
    if plan_row:
        want = str(plan_row.get("page_type") or "")
        if want and page_type != want:
            out.append(issue(
                "error", "plan.page-type", where,
                f"page_type {page_type!r} does not match the approved plan "
                f"{want!r} — the conti follows the plan, it does not re-page"))
    lo = int(project.get("panels", {}).get("min", 3))
    hi = int(project.get("panels", {}).get("max", 5))
    bp = build.page_blueprint(page_type, (lo, hi))
    n = len(conti.get("panels") or [])
    if not (bp["cuts"][0] <= n <= bp["cuts"][1]):
        out.append(issue(
            "error", "conti.cut-count", where,
            f"{page_type} takes {bp['cuts'][0]}..{bp['cuts'][1]} cuts; "
            f"this page has {n}"))
    shots = [str(p.get("shot") or "") for p in conti.get("panels") or []]
    for a, b in zip(shots, shots[1:]):
        if a and a == b and a in ("close", "extreme_close"):
            out.append(issue(
                "warning", "conti.shot-repeat", where,
                f"two consecutive {a} cuts — vary the shot (wide → close → wide)"))
            break
    focus_list = build.focus_cuts_of(conti)
    if plan_row and plan_row.get("focus_count") is not None:
        want_n = int(plan_row["focus_count"])
        if len(focus_list) != want_n:
            out.append(issue(
                "error", "plan.focus-count", where,
                f"the approved plan says this page is about {want_n} moment(s); "
                f"the conti marks {len(focus_list)} focus cut(s) {focus_list}"))
    for focus in focus_list:
        fs = next((p for p in conti.get("panels") or []
                   if int(p.get("n", 0)) == int(focus)), None)
        if not fs:
            continue
        if str(fs.get("shot")) not in ("close", "medium", "extreme_close"):
            if not (page_type == "character_intro" and str(fs.get("shot")) == "wide"):
                out.append(issue(
                    "warning", "conti.focus-shot", where,
                    "the focus cut should be a close/medium shot (大ゴマは寄り); "
                    "a character_intro may use one wide full-body shot"))
    return out


# a face cut, for the run check: one figure in a close frame
FACE_SHOTS = ("close", "extreme_close", "insert")


def validate_spatial_shots(conti: dict, project: dict | None = None) -> list[dict]:
    """A page with several people must show them together once.

    The point is ARRANGEMENT, not background: when two or more characters are
    in the scene, one cut must put two or more of them in the same frame -
    sitting, standing, facing each other - whatever the shot size. Background
    is not required for this cut. A place change is a separate shot: it shows
    the new place and may include the characters or not. Three single-face cuts
    in a row without a shared frame is the failure this prevents.
    """
    out: list[dict] = []
    where = f"page {conti.get('page', '?')}"
    panels = conti.get("panels") or []
    cast: set[str] = set()
    for p in panels:
        cast |= {str(c) for c in (p.get("characters") or [])}
    if len(cast) >= 2:
        shared = [
            p for p in panels
            if len({str(c) for c in (p.get("characters") or [])}) >= 2
        ]
        if not shared:
            out.append(issue(
                "error", "conti.no-arrangement-shot", where,
                "this page carries two or more characters but no cut puts two "
                "of them in the same frame — the reader cannot see how they sit, "
                "stand or face each other. Add one shared frame (any shot size, "
                "background optional)."))
        run = 0
        for p in panels:
            face = (len({str(c) for c in (p.get("characters") or [])}) <= 1
                    and str(p.get("shot")) in FACE_SHOTS)
            if face:
                run += 1
                if run == 3:
                    out.append(issue(
                        "warning", "conti.face-run", where,
                        "three cuts in a row show one face each — the reader "
                        "loses the arrangement; put a shared frame between them"))
            else:
                run = 0
    return out


def validate_carrier_audit(conti: dict, source: str | None = None) -> list[dict]:
    """Every page declares what its lettering carries — silence included.

    The source may or may not have narration, dialogue or a sound effect. What
    is not allowed is to stay silent about it: each page names a decision for
    narration, sfx and dialogue, and the declaration must agree with the texts
    the page actually has. A "none" over a source that has the cue needs a
    reason.
    """
    out: list[dict] = []
    where = f"page {conti.get('page', '?')}"
    audit = conti.get("carrier_audit")
    if not isinstance(audit, dict):
        return [issue(
            "error", "conti.no-carrier-audit", where,
            "declare carrier_audit {narration, sfx, dialogue} with a decision "
            "and, when a cue exists but is not used, the reason")]

    span = conti.get("source_span") or [0, 0]
    excerpt = None
    if source and isinstance(span, list) and len(span) == 2:
        excerpt = source[int(span[0]):int(span[1])]
    cues = _source_cues(excerpt)

    texts = conti.get("texts", [])
    counts = {
        "narration": sum(1 for t in texts if str(t.get("kind")) == "narration"),
        "sfx": sum(1 for t in texts if str(t.get("kind")) == "sfx"),
        "dialogue": sum(1 for t in texts
                        if str(t.get("kind")) in ("dialogue", "thought", "shout")),
    }
    for key in ("narration", "sfx", "dialogue"):
        row = audit.get(key)
        if not isinstance(row, dict) or row.get("decision") not in (
                "used", "none", "not-in-source"):
            out.append(issue(
                "error", "conti.bad-carrier-audit", where,
                f"carrier_audit.{key} needs decision used|none|not-in-source"))
            continue
        decision = str(row["decision"])
        used = counts[key] > 0
        if decision == "used" and not used:
            out.append(issue(
                "error", "conti.carrier-audit-mismatch", where,
                f"carrier_audit.{key} says used but the page has no {key} text"))
        if decision != "used" and used:
            out.append(issue(
                "error", "conti.carrier-audit-mismatch", where,
                f"carrier_audit.{key} says {decision} but the page carries "
                f"{counts[key]} {key} text(s)"))
        has_cue = cues.get(key)
        if has_cue and decision == "not-in-source":
            out.append(issue(
                "error", "conti.carrier-audit-mismatch", where,
                f"carrier_audit.{key} says not-in-source, but this page's "
                f"source span has one"))
        if has_cue and decision == "none" and not str(row.get("reason") or "").strip():
            out.append(issue(
                "error", "conti.carrier-omitted", where,
                f"the source span has {key}, and the page drops it — give a "
                "reason, or carry it"))
    return out


def _source_cues(text: str | None) -> dict[str, bool | None]:
    """What the page's source excerpt offers, for the carrier audit."""
    if text is None:
        return {"narration": None, "sfx": None, "dialogue": None}
    lines = [l.strip() for l in text.splitlines() if l.strip()]
    dialogue = [l for l in lines if l[:1] in ("\u201c", "\u2018", '"', "'", "[", "\u300c")]
    narration = [l for l in lines if l not in dialogue and len(l) >= 12]
    sfx = re.findall(
        r"(치지직|삐이|쿵|툭|쾅|덜컥|우르릉|철컥|드르륵)", text)
    return {"narration": bool(narration), "sfx": bool(sfx),
            "dialogue": bool(dialogue)}


def validate_episode(contis: list[dict], project: dict | None = None,
                     whole_episode: bool = False) -> list[dict]:
    """Rules that hold across the pages of one episode, not inside one page.

    A layout is used on one page only. Two pages sharing a layout means the
    reader turns the page and sees the same boxes again.
    """
    out: list[dict] = []
    seen_ids: dict[str, int] = {}
    seen_vecs: list[tuple[int, list[tuple]]] = []
    for conti in contis:
        page = int(conti.get("page", 0))
        where = f"page {page or '?'}"
        layout = conti.get("layout") or {}
        tpl = layout.get("template_id")
        if not tpl:
            # conti-first: a page gets its layout at stage 7, so stage 5 has none
            continue
        tpl = str(tpl).split("#")[0]
        tier = layout.get("size_tier") or project.get("canvas", {}).get("tier", "M")
        reading = layout.get("reading") or "rtl"
        if tpl in seen_ids:
            out.append(issue("error", "episode.repeat-layout", where,
                             f"{tpl} is also on page {seen_ids[tpl]} — one "
                             "layout is used once per episode, not repeated "
                             "with smaller weights"))
        else:
            seen_ids[tpl] = page
        focus_list = build.focus_cuts_of(conti)
        vec = _layout_vec(
            tpl, tier, reading, layout.get("weights"),
            layout.get("focus_share"),
            focus_list[0] if len(focus_list) == 1 else None,
            build.layout_policy(project))
        if vec is None:
            continue
        twin = next(((p, prev) for p, prev in seen_vecs
                     if _near_vec(vec, prev)), None)
        if twin is not None:
            prev_page, _ = twin
            if prev_page != page:
                out.append(issue("error", "episode.near-duplicate-layout", where,
                                 f"the panels sit within 3% of page {prev_page} — "
                                 "that is the same composition, not a new page"))
        seen_vecs.append((page, vec))
    # --- sound across the episode ------------------------------------------
    # the reference carries ~1.2 SFX per page; a normal episode is 0.8. A
    # silent page is allowed; a silent episode is a silent film.
    sfx_pages = sum(
        1 for c in contis
        if any(str(t.get("kind") or "") == "sfx" for t in c.get("texts") or []))
    pages = len([c for c in contis if int(c.get("page") or 0) > 0])
    if whole_episode and pages >= 2 and sfx_pages < max(1, int(pages * 0.7)):
        out.append(issue(
            "warning", "lettering.sfx-coverage", "episode",
            f"only {sfx_pages} of {pages} pages carry a sound effect — about "
            "one page in four may be silent, not the whole episode; add the "
            "SFX the beats make (step, door, paper, breath, cough)"))
    balloons_total = sum(
        1 for c in contis for t in c.get("texts") or []
        if str(t.get("kind") or "") in ("dialogue", "thought", "shout"))
    if whole_episode and pages >= 2 and balloons_total < pages * 4:
        out.append(issue(
            "warning", "lettering.balloon-coverage", "episode",
            f"{balloons_total} speech balloons over {pages} pages — the "
            "measured normal is about 4 per page (the reference is 5.9-7.1, "
            "a dialogue/gag page 30-50% above it); split long lines and give "
            "each beat its own balloon"))
    return out


def validate_derived_plan(plan: dict, contis: list[dict], project: dict) -> list[dict]:
    """The page plan is a report over the contis, never an author.

    It may not choose a layout or a panel count: `template_suggestion`,
    `panel_target` and `layout` are `plan.not-derived` errors. Everything it
    states must be read back from the conti it names.
    """
    out: list[dict] = []
    by_page = {int(c.get("page", 0)): c for c in contis}
    total = plan.get("page_total")
    if not isinstance(total, int) or total <= 0:
        return [issue("error", "plan.no-page-total", "plan",
                      "page_total must be a positive integer")]
    if total != len(contis):
        out.append(issue("error", "plan.page-total", "plan",
                         f"page_total {total} but {len(contis)} contis exist"))
    pages = plan.get("pages")
    if not isinstance(pages, list) or not pages:
        return out + [issue("error", "plan.no-pages", "plan", "pages must be a nonempty array")]
    if len(pages) != total:
        out.append(issue("error", "plan.page-count", "plan",
                         f"{len(pages)} pages listed but page_total is {total}"))

    lo = project.get("panels", {}).get("min", 1)
    hi = project.get("panels", {}).get("max", 8)
    for i, page in enumerate(pages):
        n = int(page.get("page", i + 1))
        pw = f"page {n}"
        for forbidden in ("template_suggestion", "panel_target", "layout"):
            if forbidden in page:
                out.append(issue("error", "plan.not-derived", pw,
                                 f"the plan carries {forbidden!r}; only the conti decides layout and cut count"))
        conti = by_page.get(n)
        if conti is None:
            out.append(issue("error", "plan.orphan-page", pw, "no conti for this plan page"))
            continue
        if not str(page.get("story_job", "")).strip():
            out.append(issue("error", "plan.no-story-job", pw, "story_job is empty"))
        state = page.get("reader_state")
        if not isinstance(state, dict) or not all(k in state for k in ("knows", "learns", "question")):
            out.append(issue("error", "plan.no-reader-state", pw,
                             "reader_state needs knows/learns/question"))
        if n >= 2 and not str(page.get("page_turn_hook", "")).strip():
            out.append(issue("error", "plan.no-hook", pw, "page 2 onward needs a page_turn_hook"))
        if page.get("page_type") not in PAGE_TYPES:
            out.append(issue("error", "plan.bad-page-type", pw,
                             f"page_type {page.get('page_type')!r} is not one of {PAGE_TYPES}"))
        if page.get("rhythm") not in RHYTHMS:
            out.append(issue("error", "plan.bad-rhythm", pw,
                             f"rhythm {page.get('rhythm')!r} must be varied or repeat"))
        panels = conti.get("panels") or []
        cut_count = page.get("cut_count")
        if cut_count != len(panels):
            out.append(issue("error", "plan.cut-count", pw,
                             f"cut_count {cut_count!r} but the conti has {len(panels)} panels"))
        if not (lo <= len(panels) <= hi):
            out.append(issue("error", "plan.panel-count", pw,
                             f"{len(panels)} panels outside the project range {lo}..{hi}"))
        shapes = [p.get("shape") or "any" for p in panels]
        if page.get("cut_shapes") != shapes:
            out.append(issue("error", "plan.cut-shapes", pw,
                             f"cut_shapes {page.get('cut_shapes')!r} do not match the conti {shapes!r}"))
        if page.get("focus_cuts") != build.focus_cuts_of(conti):
            out.append(issue("error", "plan.focus-cuts", pw,
                             f"focus_cuts {page.get('focus_cuts')!r} does not match "
                             f"the conti {build.focus_cuts_of(conti)!r}"))
        span = page.get("source_span")
        if not (isinstance(span, list) and len(span) == 2
                and all(isinstance(x, int) for x in span) and span[0] < span[1]):
            out.append(issue("error", "plan.span", pw, f"source_span {span!r} is not [start, end]"))
    return out


# ------------------------------------------------------------------ artwork
# Stage 8 is the artist: it rewrites the page as a drawing. It must not fall
# back to the conti's own words, must not name the panel's position (the box
# already says it, authoring-spec §10.1), and must not carry coordinates.
POSITION_PREFIX = re.compile(
    r"^(top|upper|bottom|lower|middle|main|center|centre|left|right)[ -]",
    re.IGNORECASE,
)
COORDINATE_IN_CAPTION = re.compile(r"\[\s*-?\d")


PART_ONLY = re.compile(
    r"extreme close-up|isolates the|inset panel|only the (?:hand|hands|eyes|mouth|face|fingers)",
    re.IGNORECASE,
)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip().lower()


def validate_artwork(art: dict, conti: dict, characters: dict | None = None) -> list[dict]:
    out: list[dict] = []
    page = conti.get("page", "?")
    where = f"page {page}"

    if int(art.get("page", 0) or 0) != int(page or 0):
        out.append(issue("error", "art.missing-page", where,
                         f"artwork says page {art.get('page')!r} — it must be page {page}"))
    summary = str(art.get("summary_caption", "")).strip()
    if not summary:
        out.append(issue("error", "art.no-summary", where,
                         "summary_caption is empty — the page needs its art direction"))
    elif not re.search(r"balloon|lettering|speech|dialogue text", summary, re.IGNORECASE):
        out.append(issue("error", "art.summary-no-lettering-clause", where,
                         "the summary does not say how the lettering is rendered "
                         "(Type A: 'crisp ... dialogue text in clean speech bubbles')"))
    if summary and not re.search(r"\b(?:skin|complexion|flesh)\b", summary, re.IGNORECASE):
        out.append(issue("warning", "art.summary-no-skin", where,
                         "the summary does not state the figures' skin tone "
                         "(Type A: 'warm peach skin', 'smooth creamy skin tones')"))

    want_panels = {int(p.get("n", 0)) for p in conti.get("panels", [])}
    beat_of = {int(p.get("n", 0)): str(p.get("beat", "")).strip() for p in conti.get("panels", [])}
    seen_panels: set[int] = set()
    for i, p in enumerate(art.get("panels", [])):
        pw = f"{where}/panels[{i}]"
        n = int(p.get("n", 0) or 0)
        caption = str(p.get("caption", "")).strip()
        if not caption:
            out.append(issue("error", "art.empty-caption", pw, "panel caption is empty"))
            continue
        seen_panels.add(n)
        if n not in want_panels:
            out.append(issue("warning", "art.extra-panel", pw,
                             f"panel {n} is not in the conti ({sorted(want_panels)})"))
        if POSITION_PREFIX.match(caption):
            out.append(issue("warning", "art.position-prefix", pw,
                             "caption opens with a panel position — the box already says where"))
        if COORDINATE_IN_CAPTION.search(caption):
            out.append(issue("warning", "art.coordinates-in-caption", pw,
                             "caption carries coordinates — those live in the box"))
        if beat_of.get(n) and caption == beat_of[n]:
            out.append(issue("warning", "art.conti-copied", pw,
                             "caption is the conti's beat verbatim — the artist rewrites the page"))
        leaked = [w for w in STYLE_WORDS if w in caption.lower()]
        if leaked:
            out.append(issue("error", "art.style-in-caption", pw,
                             f"caption names the medium or technique {leaked} — style belongs to the "
                             "summary; a caption says what this panel draws"))
        neg = re.findall(r"\bno\s+(?:hair|skin tone|headwear|accessories|makeup|shoes)\b",
                         caption, re.IGNORECASE)
        if neg:
            out.append(issue("error", "art.negative-phrasing", pw,
                             f"caption says what is missing {neg} — write what is there "
                             "(authoring-spec.md §11.4)"))
    for n in sorted(want_panels - seen_panels):
        out.append(issue("error", "art.panel-missing", where, f"no caption for panel {n}"))

    # R-A: one full descriptor per character, on the panel that anchors them,
    # and the signature attribute stated once on the page.
    if characters:
        anchors: dict[str, int] = {}
        for p in conti.get("panels", []):
            cid = p.get("anchor_of")
            if cid:
                anchors[str(cid)] = int(p.get("n", 0))
        by_n = {int(p.get("n", 0)): str(p.get("caption", "")) for p in art.get("panels", [])}
        for cid, n in anchors.items():
            card = characters.get(cid) or {}
            desc = _norm(card.get("descriptor", ""))
            cap = _norm(by_n.get(n, ""))
            if desc and desc not in cap:
                out.append(issue("error", "art.anchor-not-verbatim", f"{where}/panels[{n}]",
                                 f"the panel anchoring {cid} must carry its cast descriptor word for "
                                 "word (character-consistency.md R-A)"))
            age = _norm(card.get("age_phrase", ""))
            if age and not re.search(r"neither\b.{0,120}?\bnor\b", str(by_n.get(n, "")), re.IGNORECASE):
                out.append(issue("warning", "art.anchor-no-age-clause", f"{where}/panels[{n}]",
                                 f"the anchor for {cid} carries no age-drift clause — Type A writes "
                                 "'neither a big-headed 10-year-old child nor a mature 20-year-old "
                                 "woman' into the drawing"))
            if PART_ONLY.search(cap):
                out.append(issue("error", "art.anchor-on-part-frame", f"{where}/panels[{n}]",
                                 f"panel {n} is a part-only frame but it anchors {cid} — a part frame "
                                 "is an object that shows only its part, and the full descriptor "
                                 "belongs on the frame where the figure is the subject"))
            sig = _norm(card.get("signature", ""))
            if sig:
                n_hits = sum(1 for cap2 in by_n.values() if sig in _norm(cap2))
                if n_hits > 1:
                    out.append(issue("error", "art.signature-repeated", where,
                                     f"the signature {sig!r} is stated {n_hits} times — an attribute "
                                     "is stated once on the page"))

        # a re-appearance gets the label and AT MOST one anchor, never the set
        anchors_of = {str(cid): [a for a in (characters.get(str(cid)) or {}).get("anchors", [])]
                      for cid in anchors}
        for p in art.get("panels", []):
            n = int(p.get("n", 0))
            if n in anchors.values():
                continue          # the anchor frame carries the descriptor
            cap = _norm(p.get("caption", ""))
            for cid, terms in anchors_of.items():
                hits = [t for t in terms if t and _norm(t) in cap]
                if len(hits) > 1:
                    out.append(issue("error", "art.reappearance-too-detailed", f"{where}/panels[{n}]",
                                     f"panel {n} re-describes {cid} with {len(hits)} anchors {hits} — "
                                     "a re-appearance carries the label and at most one anchor"))

    want_texts = {str(t.get("id")) for t in conti.get("texts", [])}
    lines_of: dict[str, list[str]] = {}
    for t in conti.get("texts", []):
        body = (t.get("lines") or {})
        lines_of[str(t.get("id"))] = [
            str(v).strip()
            for lang in ("ko", "en", "ja")
            for v in (body.get(lang) or [])
            if str(v).strip()
        ]
    seen_texts: set[str] = set()
    for i, t in enumerate(art.get("texts", [])):
        tw = f"{where}/texts[{i}]"
        tid = str(t.get("id"))
        caption = str(t.get("caption", "")).strip()
        if not caption:
            out.append(issue("error", "art.empty-caption", tw, f"caption for text {tid!r} is empty"))
            continue
        seen_texts.add(tid)
        # the caption describes the box; the words themselves live in the conti
        if any(restates_line(caption, line) for line in lines_of.get(tid, [])):
            out.append(issue("warning", "art.text-restates-words", tw,
                             "caption restates the lettering — describe the box, the words stay in the conti"))
        if not re.search(r"korean|english|japanese", caption, re.IGNORECASE):
            out.append(issue("warning", "art.text-language-missing", tw,
                             "caption does not name its language (Korean / English / Japanese)"))
        kind = {str(t.get("id")): t.get("kind") for t in conti.get("texts", [])}.get(tid)
        words = CARRIER_WORDS.get(str(kind), ())
        if words and not any(w in caption.lower() for w in words):
            out.append(issue("warning", "art.text-carrier-mismatch", tw,
                             f"the caption does not name the {kind} carrier ({', '.join(words)}) — "
                             "the preview and the model read it to tell a balloon from a box"))
        leaked = [w for w in STYLE_WORDS if w in caption.lower()]
        if leaked:
            out.append(issue("error", "art.style-in-caption", tw,
                             f"caption names the medium or technique {leaked} — style belongs to the "
                             "summary"))
        if want_texts and tid not in want_texts:
            out.append(issue("warning", "art.extra-text", tw,
                             f"text {tid!r} is not in the conti"))
    for tid in sorted(want_texts - seen_texts):
        out.append(issue("error", "art.text-missing", where, f"no caption for text {tid!r}"))
    return out

# ---------------------------------------------------------------- illustration
# Type B (docs/reference-prompts/B-*): a sectioned prose prompt. No JSON, no
# boxes. The trigger line comes first; then one style section and one section
# per region. Anything else is not a Type B prompt.
SECTION_NAME = re.compile(r"^[A-Za-z0-9_]+$")


def validate_sections(draft: dict, project: dict | None = None) -> list[dict]:
    """A Type B draft: trigger + style_and_aesthetic + one or more regions."""
    out: list[dict] = []
    style = str(draft.get("style_and_aesthetic", "")).strip()
    if not style:
        out.append(issue("error", "sections.no-style", "style_and_aesthetic",
                         "the style_and_aesthetic section is empty"))
    sections = draft.get("sections")
    if not isinstance(sections, list) or not sections:
        out.append(issue("error", "sections.empty", "sections",
                         "at least one region section is required"))
        return out
    seen: set[str] = set()
    for i, s in enumerate(sections):
        where = f"sections[{i}]"
        if not isinstance(s, dict):
            out.append(issue("error", "sections.not-object", where, "section must be an object"))
            continue
        name = str(s.get("name", "")).strip()
        if not name or not SECTION_NAME.match(name):
            out.append(issue("error", "sections.bad-name", where,
                             f"section name {name!r} must be one tight token (A-Za-z0-9_)"))
        elif name == "style_and_aesthetic":
            out.append(issue("error", "sections.dup-style", where,
                             "style_and_aesthetic is its own section — do not repeat it"))
        elif name in seen:
            out.append(issue("error", "sections.dup-name", where, f"duplicate section {name!r}"))
        else:
            seen.add(name)
        if not str(s.get("caption", "")).strip():
            out.append(issue("error", "sections.no-caption", where, "section caption is empty"))
    return out


# ----------------------------------------------------------------------- comic
def validate_comic_plan(plan: dict, project: dict | None = None) -> list[dict]:
    """A comic plan: pages are static moments, not panels. No cut/template fields."""
    out: list[dict] = []
    total = plan.get("page_total")
    if not isinstance(total, int) or total <= 0:
        return [issue("error", "comic-plan.no-page-total", "plan",
                      "page_total must be a positive integer")]
    # the plan is a spec: the one place and the through-line are its spine
    if not str(plan.get("setting", "")).strip():
        out.append(issue("error", "comic-plan.no-setting", "plan",
                         "setting (the one place, in detail) is empty"))
    if not str(plan.get("through_line", "")).strip():
        out.append(issue("error", "comic-plan.no-through-line", "plan",
                         "through_line (the running situation and emotional arc) is empty"))
    if not str(plan.get("look", "")).strip():
        out.append(issue("error", "comic-plan.no-look", "plan",
                         "look (the place's colour, light and skin rendering, one clause) is empty"))
    if not str(plan.get("tags", "")).strip():
        out.append(issue("error", "comic-plan.no-tags", "plan",
                         "tags (wardrobe + place, comma-separated) is empty"))
    pages = plan.get("pages")
    if not isinstance(pages, list) or not pages:
        return out + [issue("error", "comic-plan.no-pages", "plan", "pages must be a nonempty array")]
    if len(pages) != total:
        out.append(issue("error", "comic-plan.page-count", "plan",
                         f"{len(pages)} pages listed but page_total is {total}"))
    for i, page in enumerate(pages):
        pw = f"page {page.get('page', i + 1)}"
        if not str(page.get("moment", "")).strip():
            out.append(issue("error", "comic-plan.no-moment", pw, "moment (the still) is empty"))
        if not str(page.get("camera", "")).strip():
            out.append(issue("error", "comic-plan.no-camera", pw,
                             "camera (framing/POV) is empty — the shot must hold across frames"))
        if not isinstance(page.get("in_frame"), list) or not page["in_frame"]:
            out.append(issue("error", "comic-plan.no-in-frame", pw,
                             "in_frame must list every figure drawn on this page"))
        if not str(page.get("state_in", "")).strip():
            out.append(issue("error", "comic-plan.no-state-in", pw,
                             "state_in (what continues from the previous frame) is empty"))
        if int(page.get("page", 0)) >= 2 and not str(page.get("change", "")).strip():
            out.append(issue("error", "comic-plan.no-change", pw,
                             "page 2 onward says the single thing that changes from the previous frame"))
        # a comic page is one frame: the panel machinery must not leak in
        for forbidden in ("template_suggestion", "panel_target", "split", "focus"):
            if forbidden in page:
                out.append(issue("error", "comic-plan.forbidden-field", pw,
                                 f"{forbidden!r} is a manga cut field — a comic page is a single frame"))
    return out


def validate_comic_scene(scene: dict, project: dict | None = None) -> list[dict]:
    """A comic scene: one still frame plus its lettering. No panels, no layout."""
    out: list[dict] = []
    page = scene.get("page", "?")
    where = f"page {page}"
    if not str(scene.get("scene", "")).strip():
        out.append(issue("error", "comic-scene.no-scene", where,
                         "scene is empty — describe the whole frame"))
    if not str(scene.get("style", "")).strip():
        out.append(issue("warning", "comic-scene.no-style", where,
                         "no per-page style line — the summary will carry the project style"))

    box = scene.get("frame_bbox")
    if box is not None:
        err = _check_bbox(box, 1.0, 1.0)
        if err:
            out.append(issue("error", "comic-scene.frame-off-canvas", where,
                             f"frame_bbox (page ratio): {err}"))

    texts = scene.get("texts", [])
    if not isinstance(texts, list):
        out.append(issue("error", "comic-scene.texts", where, "texts must be an array"))
        return out
    seen_ids: set = set()
    for i, text in enumerate(texts):
        tw = f"{where}/texts[{i}]"
        tid = text.get("id")
        if tid in seen_ids:
            out.append(issue("error", "comic-scene.dup-text-id", tw, f"duplicate text id {tid!r}"))
        seen_ids.add(tid)
        if text.get("kind") not in KINDS:
            out.append(issue("error", "comic-scene.bad-kind", tw,
                             f"kind {text.get('kind')!r} is not one of {KINDS}"))
        if text.get("bubble") not in BUBBLES:
            out.append(issue("error", "comic-scene.bad-bubble", tw,
                             f"bubble {text.get('bubble')!r} is not one of {BUBBLES}"))
        lines = text.get("lines") or {}
        lengths = {}
        for lang in ("ko", "en", "ja"):
            value = lines.get(lang)
            if not isinstance(value, list) or not value:
                out.append(issue("error", "comic-scene.missing-lang", tw, f"lines.{lang} is missing"))
                lengths[lang] = 0
            else:
                lengths[lang] = len(value)
        served = {v for v in lengths.values() if v}
        if len(served) > 1:
            out.append(issue("error", "comic-scene.line-count", tw,
                             f"line counts differ across languages {lengths}"))
        box = text.get("bbox")
        if box is None:
            out.append(issue("error", "comic-scene.no-text-box", tw,
                             "no bbox — every line declares its own page-ratio box"))
        else:
            err = _check_bbox(box, 1.0, 1.0)
            if err:
                out.append(issue("error", "comic-scene.text-box-off-canvas", tw,
                                 f"{err} (page ratio)"))
    return out


def validate_bible(pool: dict, cast: list[str] | None = None) -> list[dict]:
    out: list[dict] = []
    ids = set()
    for bucket in ("characters", "objects"):
        for i, card in enumerate(pool.get(bucket, [])):
            cw = f"{bucket}[{i}]"
            cid = card.get("id")
            if not isinstance(cid, str) or not SLUG.match(cid):
                out.append(issue("error", "bible.bad-id", cw, f"id {cid!r} must be a kebab-case slug"))
            elif cid in ids:
                out.append(issue("error", "bible.dup-id", cw, f"duplicate id {cid!r}"))
            else:
                ids.add(cid)
            if not str(card.get("descriptor", "")).strip():
                out.append(issue("error", "bible.no-descriptor", cw, "descriptor is empty"))
            elif bucket == "characters" and not re.match(
                r"\s*apparent age group\s*:", card["descriptor"], re.IGNORECASE
            ):
                out.append(issue("error", "bible.descriptor-shape", cw,
                                 "descriptor must open with 'Apparent age group: <one of the "
                                 "seven>' — the shape is fixed by character-consistency.md §9"))
            else:
                low = card["descriptor"].lower()
                hit = [w for w in STYLE_WORDS if w in low]
                if hit:
                    out.append(issue("error", "bible.style-in-descriptor", cw,
                                     f"descriptor carries style words {hit} — appearance only"))
            if bucket == "characters":
                name = card.get("name") or {}
                filled = [l for l in ("ko", "en", "ja") if str(name.get(l, "")).strip()]
                # a character with no name in the story leaves `name` empty and the
                # workflow proceeds — identity is the descriptor, not a name. Only a
                # half-filled name (some languages, not all) is a problem.
                if filled and len(filled) < 3:
                    out.append(issue("warning", "bible.name-langs", cw,
                                     f"name is in only {filled} — give all three languages or leave it empty"))
                anchors = card.get("anchors") or []
                if not (2 <= len(anchors) <= 4):
                    out.append(issue("error", "bible.anchors", cw, f"{len(anchors)} anchors (need 2-4)"))
                if not str(card.get("signature", "")).strip():
                    out.append(issue("error", "bible.no-signature", cw, "need exactly one signature detail"))
                if not str(card.get("identifier_label", "")).strip():
                    out.append(issue("error", "bible.no-identifier", cw, "identifier_label is empty"))
                neg = re.findall(r"\bno\s+(?:hair|skin tone|headwear|accessories|makeup|shoes)\b",
                                 str(card.get("descriptor", "")), re.IGNORECASE)
                if neg:
                    out.append(issue("warning", "bible.negative-phrasing", cw,
                                     f"descriptor says what is missing {neg} — write what is there "
                                     "(authoring-spec.md §11.4)"))
    if cast is not None:
        unknown = [c for c in cast if c not in ids]
        if unknown:
            out.append(issue("error", "bible.cast-unknown", "cast", f"cast names ids not in the pool: {unknown}"))
    return out


# ------------------------------------------------------------------ geometry
def panel_overlaps(items: list[dict]) -> list[tuple[int, int]]:
    """Just the overlap pairs, for a quick gate check."""
    boxes = [(i, it.get("bbox")) for i, it in enumerate(items)
             if it.get("label") in DRAWN and isinstance(it.get("bbox"), list)]
    out = []
    for a in range(len(boxes)):
        for b in range(a + 1, len(boxes)):
            if _overlaps_matter(boxes[a][1], boxes[b][1]):
                out.append((boxes[a][0], boxes[b][0]))
    return out
