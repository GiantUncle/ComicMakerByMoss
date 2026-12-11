"""Stage 7's build — the deterministic half of the pipeline.

A model writes the conti (stage 6); the geometry is never the model's job. Here
the conti meets the layout library, the panel boxes come from
`instantiate_layout.py`, the prompt comes from `compile_layout.py` and the
negative from `build_negative.py`. Re-running gives identical output.

Nothing here writes files; the runner does. This module is pure enough that the
derive endpoint can call `build_page` for any language and canvas tier.
"""

from __future__ import annotations

import importlib.util
import json
import math
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

from .. import skills, units

FKEY_PREFIX = "<|artist|>fkey<|/artist|>"


def _res(rel: str) -> Path:
    """A skill resource, edited copy first, else the shipped original."""
    edited = skills.EDITED / rel
    return edited if edited.is_file() else skills.ORIGIN / rel


@lru_cache(maxsize=None)
def script(name: str):
    """The skill's own tool, edited copy first, else the shipped original."""
    path = _res(f"manga-craft/scripts/{name}")
    spec = importlib.util.spec_from_file_location(f"mcs_{name.replace('.', '_')}", path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader
    spec.loader.exec_module(module)
    return module


@lru_cache(maxsize=1)
def library() -> dict:
    return json.loads(_res("manga-craft/templates/layouts.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def page_grammar() -> dict:
    """The page grammar: page_type -> cut range, focus hint, shots, texts."""
    return json.loads(
        _res("manga-craft/templates/page-grammar.json").read_text(encoding="utf-8"))


def page_blueprint(page_type: str, cut_range: tuple[int, int]) -> dict:
    """What a page of this type must be, derived — never chosen by the author.

    `focus_cuts` is NOT in the blueprint: the page type fixes the cut range,
    the shot order and the text cap, while the number of moments the page is
    about belongs to the page's beat (the plan's `focus_count`).
    """
    grammar = page_grammar()
    spec = (grammar.get("page_types") or {}).get(str(page_type or ""), {})
    lo, hi = spec.get("cuts", [cut_range[0], cut_range[1]])
    lo = max(lo, cut_range[0])
    hi = min(hi, cut_range[1])
    if lo > hi:
        lo, hi = cut_range
    defaults = grammar.get("project_defaults") or {}
    return {
        "page_type": page_type,
        "cuts": [lo, hi],
        "focus_hint": spec.get("focus_hint"),
        "max_focus_cuts": int(defaults.get("max_focus_cuts") or 3),
        "focus_share": defaults.get("focus_share_by_cuts") or {},
        "shots": list(spec.get("shots") or []),
        "texts": int(spec.get("texts") or 3),
        "rules": grammar.get("rules") or {},
    }


def focus_cuts_of(conti: dict) -> list[int]:
    """The cuts this page is about, as a list (0..3 panel numbers).

    Reads `focus_cuts`; a legacy `focus_cut`/`split` pair is tolerated so old
    pages keep opening, but nothing writes that pair any more.
    """
    raw = conti.get("focus_cuts")
    if isinstance(raw, list):
        return [int(n) for n in raw if isinstance(n, int) or str(n).isdigit()]
    legacy = conti.get("focus_cut")
    if isinstance(legacy, int) and conti.get("split") != "even":
        return [int(legacy)]
    return []


def is_ltr(project: dict[str, Any]) -> bool:
    return project.get("reading_direction") == "ltr"


def tier_size(tier: str) -> tuple[int, int]:
    sizes = library()["sizes"]
    if tier not in sizes:
        raise ValueError(f"unknown canvas tier {tier!r}")
    size = sizes[tier]
    return size["w"], size["h"]


def _norm_panels(panels: list[dict], width: float, height: float) -> list[dict]:
    """Panels produced in pixels by a legacy library -> the same boxes in ratios."""
    w = float(width) or 1.0
    h = float(height) or 1.0
    out: list[dict] = []
    for p in panels:
        q = dict(p)
        q["bbox"] = units.to_ratio(p["bbox"], w, h)
        if isinstance(p.get("content_bbox"), list):
            q["content_bbox"] = units.to_ratio(p["content_bbox"], w, h)
        out.append(q)
    return out


def instantiate(template_id: str, tier: str, reading: str) -> list[dict]:
    """Legacy layout -> page ratios.

    The legacy script rounds its margins and gutters to whole canvas pixels, so
    instantiating at the requested tier would make the same layout drift with
    the tier. A layout is a page ratio, not a canvas: the script runs once on a
    fixed reference canvas and the result is divided into ratios. `tier` is
    kept for the call signature; it no longer changes the geometry.
    """
    inst = script("instantiate_layout.py")
    lib = library()
    template = inst.find_template(lib, template_id)
    ref = "M"
    size = inst.size_of(lib, ref)
    panels = inst.instantiate(template, size, reading)
    width, height = tier_size(ref)
    return _norm_panels(panels, width, height)


# ------------------------------------------------- the MOSS layout library
@lru_cache(maxsize=1)
def moss_library() -> dict:
    return json.loads(
        _res("manga-craft/templates/moss-layouts.json").read_text(encoding="utf-8")
    )


def moss_layouts() -> list[dict]:
    return moss_library()["layouts"]


def moss_layout(layout_id: str) -> dict | None:
    # a stored id may carry a per-page suffix (base#p3); the base template
    # supplies the arrangement and the conti's `weights` the proportions
    base = str(layout_id).split("#")[0]
    return next((x for x in moss_layouts() if x["id"] == base), None)


# ------------------------------------------------- the merged layout catalog
@lru_cache(maxsize=1)
def layout_catalog() -> dict | None:
    """The managed catalog: 79 source main + our extensions."""
    path = _res("manga-craft/templates/layout-catalog.json")
    if not path.is_file():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def catalog_layout(layout_id: str) -> dict | None:
    cat = layout_catalog()
    if not cat:
        return None
    base = str(layout_id).split("#")[0]
    return next((t for t in cat.get("templates", []) if t["id"] == base), None)


def _catalog_panels(layout: dict) -> list[dict]:
    return [{"n": int(p.get("order", i + 1)), "bbox": p["bbox"],
             "row": int(p.get("row", 1)), "position": p.get("position", ""),
             "role": p.get("role", "Standard")}
            for i, p in enumerate(layout.get("panels", []))]


def _catalog_strip(layout: dict) -> bool:
    return min_aspect({"panels": _catalog_panels(layout)}) < 0.34


def instantiate_catalog(layout_id: str, tier: str, reading: str) -> list[dict]:
    """A catalog layout (normalised fractions) -> panels in page ratios.

    The catalog already stores fractions of the frame; no canvas is applied, so
    the geometry is tier-independent from the start.
    """
    t = catalog_layout(layout_id)
    if t is None:
        raise KeyError(layout_id)

    def box(fraction: list[float]) -> list[float]:
        x1, y1, x2, y2 = [float(v) for v in fraction]
        if reading == "ltr":
            x1, x2 = 1 - x2, 1 - x1
        return [round(x1, 6), round(y1, 6), round(x2, 6), round(y2, 6)]

    panels = []
    for p in sorted(t.get("panels", []), key=lambda q: int(q.get("order", 0))):
        b = box(p["bbox"])
        cb = box(p.get("content_bbox") or p["bbox"])
        panels.append({
            "n": int(p.get("order", len(panels) + 1)),
            "tier": int(p.get("row", 1)) - 1,
            "bbox": b,
            "content_bbox": cb,
            "shape": "rectangular",
            "position": p.get("position", ""),
            "parent": None,
        })
    return panels


def is_detail(layout: dict) -> bool:
    """A layout that needs small, detailed cuts — five or more panels, or an inset."""
    return len(layout["panels"]) >= 5 or any(p.get("parent") for p in layout["panels"])


def _fraction_shape(box: list[float]) -> float:
    """Width fraction over height fraction, the catalog's own shape measure.

    The layout catalog is authored in normalized fraction space (x and y are
    independent 0..1 axes), and the strip threshold is calibrated there. This
    is not the physical page aspect; physical measures use `units.aspect`.
    """
    return (box[2] - box[0]) / max(1e-6, box[3] - box[1])


def min_aspect(layout: dict) -> float:
    """The skinniest panel in a layout, width over height."""
    boxes = layout.get("panels", [])
    return min(_fraction_shape(p["bbox"]) for p in boxes) if boxes else 1.0


def is_strip(layout: dict) -> bool:
    """A layout whose skinniest panel is thinner than the fraction threshold.

    The threshold is a fraction-space constant (see `_fraction_shape`), not a
    physical ratio. These layouts are withheld from the pick lists: they are a
    failure, not an option.
    """
    return min_aspect(layout) < 0.34


def uneven_gutters(boxes: list[list[float]], max_gap: float = 0.030,
                   tolerance: float = 0.020) -> bool:
    """Do the gutters between neighbouring cuts differ wildly?

    A layout is a page of cuts, not a set of islands. Neighbouring cuts share
    one gutter; if one gap is several times the gutter beside it, the page
    reads broken and the model draws a smeared band. Boxes are page ratios
    here.
    """
    def blocked(lo: float, hi: float, axis: str,
                ov0: float, ov1: float) -> bool:
        """Is another panel between these two, in the same band?"""
        for c in boxes:
            if axis == "y":
                if (c[1] >= lo - 1e-4 and c[3] <= hi + 1e-4
                        and min(c[2], ov1) - max(c[0], ov0) > 1e-4):
                    return True
            else:
                if (c[0] >= lo - 1e-4 and c[2] <= hi + 1e-4
                        and min(c[3], ov1) - max(c[1], ov0) > 1e-4):
                    return True
        return False

    gaps: list[float] = []
    n = len(boxes)
    for i in range(n):
        for j in range(i + 1, n):
            a, b = boxes[i], boxes[j]
            ox0, ox1 = max(a[0], b[0]), min(a[2], b[2])
            if ox1 - ox0 > 0.5 * min(a[2] - a[0], b[2] - b[0]):
                if a[3] <= b[1] and not blocked(a[3], b[1], "y", ox0, ox1):
                    gaps.append((b[1] - a[3]) * units.PAGE_ASPECT)
                elif b[3] <= a[1] and not blocked(b[3], a[1], "y", ox0, ox1):
                    gaps.append((a[1] - b[3]) * units.PAGE_ASPECT)
            oy0, oy1 = max(a[1], b[1]), min(a[3], b[3])
            if oy1 - oy0 > 0.5 * min(a[3] - a[1], b[3] - b[1]):
                if a[2] <= b[0] and not blocked(a[2], b[0], "x", oy0, oy1):
                    gaps.append(b[0] - a[2])
                elif b[2] <= a[0] and not blocked(b[2], a[0], "x", oy0, oy1):
                    gaps.append(a[0] - b[2])
    gaps = [g for g in gaps if g > 1e-4]
    if not gaps:
        return False
    return max(gaps) > max_gap or (max(gaps) - min(gaps) > tolerance)


def layout_strip(template_id: str) -> bool:
    """Is a layout id a strip, in any library?"""
    cat = catalog_layout(template_id)
    if cat is not None:
        return _catalog_strip(cat)
    moss = moss_layout(template_id)
    if moss is not None:
        return is_strip(moss)
    return False


def _focus(panels: list[dict]) -> dict | None:
    """The dominant panel: the largest one, its share of the page, and where it sits.

    The strategy of a page is mostly the choice of this panel — a beauty shot of
    the protagonist, or the decisive moment of the story (`comic-planning.md` §11).
    """
    if not panels:
        return None
    areas = [_area_of(p["bbox"]) for p in panels]
    total = sum(areas) or 1.0
    i = max(range(len(panels)), key=lambda k: areas[k])
    return {
        "n": panels[i].get("n", i + 1),
        "share": round(areas[i] / total, 3),
        "position": panels[i].get("position", ""),
    }


def _area_of(box: list[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def moss_layout_summary(detail_panels: bool | None = None) -> list[dict]:
    out = []
    for lay in moss_layouts():
        detail = is_detail(lay)
        out.append({
            "id": lay["id"],
            "name": lay["name"],
            "name_en": lay["name_en"],
            "category": lay["category"],
            "panels": len(lay["panels"]),
            "detail": detail,
            "strip": is_strip(lay),
            "inset": any(p.get("parent") for p in lay["panels"]),
            "focus": _focus(lay["panels"]),
        })
    return out


def catalog_summary() -> list[dict]:
    """The merged catalog for the picker: main + extensions with metadata."""
    cat = layout_catalog()
    if not cat:
        return []
    out = []
    for t in cat.get("templates", []):
        panels = t.get("panels", [])
        boxes = [p["bbox"] for p in panels]
        areas = [_area_of(b) for b in boxes]
        total = sum(areas) or 1.0
        shares = [a / total for a in areas]
        mn = min(shares) if shares else 0.0
        equal = bool(shares) and mn > 0 and max(shares) / mn <= 1.1
        focus = t.get("focus") or _focus([
            {"n": p.get("order", i + 1), "bbox": p["bbox"],
             "position": p.get("position", "")}
            for i, p in enumerate(panels)
        ])
        out.append({
            "id": t["id"],
            "name": t.get("name", ""),
            "name_en": t.get("name", ""),
            "name_ja": t.get("name_ja", ""),
            "category": (t.get("our") or {}).get("category") or t.get("family", ""),
            "panels": t.get("panelCount", len(panels)),
            "tiers": len(t.get("rows") or []),
            "detail": len(panels) >= 5,
            "strip": _catalog_strip(t),
            "inset": False,
            "focus": focus,
            "source": t.get("origin", "extension"),
            "origin": t.get("origin"),
            "catalog_role": t.get("catalogRole"),
            "frequency": t.get("frequency"),
            "usage": t.get("usage") or [],
            "page_types": page_types_for({"usage": t.get("usage") or []}),
            "restriction_group": t.get("restrictionGroup"),
            "diagonal": bool(t.get("diagonal")),
            "family": t.get("family"),
            "pageType": "even" if equal else "single",
            "boxes": [{"n": p.get("order", i + 1), "x": p["bbox"][0],
                       "y": p["bbox"][1], "w": p["bbox"][2] - p["bbox"][0],
                       "h": p["bbox"][3] - p["bbox"][1]}
                      for i, p in enumerate(panels)],
            "polygons": [p.get("polygon") for p in panels],
        })
    return out


def pickable_layouts(detail_panels: bool | None = None) -> list[dict]:
    """Layouts the agent may choose: no strip panels, detailed cuts only when
    the project opted in.

    Each entry also carries the **page type** it fits — what the page delivers —
    and the geometry that decides it, because that is what the agent should be
    choosing on (`comic-planning.md` §11, §12).
    """
    out = []
    for m in moss_layout_summary(detail_panels):
        if m["strip"]:
            continue
        lay = moss_layout(m["id"])
        out.append({**m, "page_type": classify(lay)})
    return out


# ----------------------------------------------------------- layout index
# Every template's cut order and each cut's size, computed once. A selection
# query ("3 equal cuts", "cut 2 is the focus") is then a filter over this
# table, not a walk that opens every template.
_LAYOUT_INDEX: list[dict] | None = None


def _row_from_catalog(t: dict) -> dict:
    panels = t.get("panels", [])
    boxes = [list(map(float, p["bbox"])) for p in panels]
    areas = [_area_of(b) for b in boxes]
    total = sum(areas) or 1.0
    shares = [round(a / total, 3) for a in areas]
    ranked = sorted(shares, reverse=True)
    ratio = ranked[0] / ranked[1] if len(ranked) > 1 and ranked[1] else 0.0
    top = max(range(len(areas)), key=lambda i: areas[i]) if areas else 0
    focus = t.get("focus") or {}
    dom_n = int(focus.get("n") or
                (panels[top].get("order", top + 1) if panels else 0))
    dom_share = float(focus.get("share") or (shares[top] if shares else 0.0))
    wide = sum(1 for b in boxes if b[2] - b[0] >= 0.7)
    tall = sum(1 for b in boxes if b[3] - b[1] >= 0.7)
    ys = {round(b[1], 1) for b in boxes}
    xs = {round(b[0], 1) for b in boxes}
    if panels and wide == len(panels) and len(ys) >= 2:
        orientation = "rows"
    elif panels and tall == len(panels) and len(xs) >= 2:
        orientation = "columns"
    else:
        orientation = "mixed"
    sig = (len(panels), tuple(sorted(round(s, 1) for s in shares)), dom_n,
           bool(t.get("diagonal")), round(float(t.get("verticalTilt", 0)), 2),
           round(float(t.get("horizontalTilt", 0)), 2))
    our = t.get("our") or {}
    return {
        "id": t["id"],
        "name": t.get("name", ""),
        "name_ja": t.get("name_ja", ""),
        "category": our.get("category") or t.get("family") or "main",
        "panels": len(panels),
        "order": [int(p.get("order", i + 1)) for i, p in enumerate(panels)],
        "shares": shares,
        "bboxes": boxes,
        "polygons": [p.get("polygon") for p in panels],
        "dominant_n": dom_n,
        "dominant_share": dom_share,
        "ratio": round(ratio, 2),
        "equal": bool(shares) and min(shares) > 0
                 and max(shares) / min(shares) <= 1.1,
        "orientation": orientation,
        "signature": sig,
        "strip": _catalog_strip(t),
        "uneven": uneven_gutters(boxes),
        "inset": False,
        "detail": len(panels) >= 5,
        "origin": t.get("origin"),
        "catalog_role": t.get("catalogRole"),
        "frequency": t.get("frequency"),
        "usage": t.get("usage") or [],
        "page_types": page_types_for({"usage": t.get("usage") or []}),
        "restriction_group": t.get("restrictionGroup"),
        "diagonal": bool(t.get("diagonal")),
        "base_template_id": t.get("baseTemplateId"),
        "focus": focus,
        "family": t.get("family"),
        "rows": t.get("rows") or [],
        "row_height_ratios": t.get("rowHeightRatios") or [],
        "split_positions": t.get("splitPositionsFromLeft") or [],
        "width_pattern": t.get("widthPattern", ""),
        "short_wide_panel": bool(t.get("shortWidePanel")),
        "assets": t.get("assets") or {},
        "editable": bool(t.get("editable")),
    }


def layout_index() -> list[dict]:
    global _LAYOUT_INDEX
    if _LAYOUT_INDEX is not None:
        return _LAYOUT_INDEX
    cat = layout_catalog()
    if cat is not None:
        _LAYOUT_INDEX = [_row_from_catalog(t) for t in cat.get("templates", [])]
        return _LAYOUT_INDEX
    out: list[dict] = []
    for lay in moss_layouts():
        panels = sorted(lay.get("panels", []), key=lambda p: p.get("n", 0))
        areas = [_area_of(p["bbox"]) for p in panels]
        total = sum(areas) or 1.0
        shares = [round(a / total, 3) for a in areas]
        ranked = sorted(shares, reverse=True)
        ratio = ranked[0] / ranked[1] if len(ranked) > 1 and ranked[1] else 0.0
        top = max(range(len(areas)), key=lambda i: areas[i]) if areas else 0
        # the shape includes WHICH cut is dominant: a big top band and a big
        # middle band can share the same area distribution and still read as
        # different pages
        sig = (len(panels), tuple(sorted(round(s, 1) for s in shares)),
               panels[top].get("n", top + 1) if panels else 0)
        # how the cuts are stacked: horizontal bands (rows), full-height
        # columns, or a mixed composition (a big side panel beside a column)
        wide = sum(1 for p in panels if p["bbox"][2] - p["bbox"][0] >= 0.7)
        tall = sum(1 for p in panels if p["bbox"][3] - p["bbox"][1] >= 0.7)
        ys = {round(p["bbox"][1], 1) for p in panels}
        xs = {round(p["bbox"][0], 1) for p in panels}
        if panels and wide == len(panels) and len(ys) >= 2:
            orientation = "rows"
        elif panels and tall == len(panels) and len(xs) >= 2:
            orientation = "columns"
        else:
            orientation = "mixed"
        out.append({
            "id": lay["id"],
            "name": lay.get("name", ""),
            "category": lay.get("category", ""),
            "panels": len(panels),
            "order": [p.get("n", i + 1) for i, p in enumerate(panels)],
            "shares": shares,
            "bboxes": [p.get("bbox") for p in panels],
            "dominant_n": panels[top].get("n", top + 1) if panels else 0,
            "dominant_share": shares[top] if shares else 0.0,
            "ratio": round(ratio, 2),
            "equal": bool(shares) and min(shares) > 0
                     and max(shares) / min(shares) <= 1.1,
            "orientation": orientation,
            "signature": sig,
            "strip": is_strip(lay),
            "inset": any(p.get("parent") for p in lay["panels"]),
            "detail": is_detail(lay),
        })
    _LAYOUT_INDEX = out
    return out


def main_catalog_health() -> dict:
    """Is the active catalog still the curated main 79 + extensions?

    The source catalog at `panel-templates-main.json` is the truth: its 79
    layouts are read-only and must all survive the build. A dedupe pass once
    compared main against itself and left 14 of 79, which made every five-cut
    page look impossible. The layout stage checks this *before* it blames a
    page, and points at the catalog build instead.
    """
    try:
        raw = json.loads(_res(
            "manga-craft/templates/panel-templates-main.json"
        ).read_text(encoding="utf-8"))
        expected = list(raw.get("templates") or raw.get("panels") or [])
    except Exception:
        expected = []
    exp_ids = {str(t.get("id")) for t in expected}
    exp_counts: dict[int, int] = {}
    for t in expected:
        n = int(t.get("panelCount") or len(t.get("panels") or []) or 0)
        exp_counts[n] = exp_counts.get(n, 0) + 1
    rows = layout_index()
    main = [r for r in rows if r.get("origin") == "source"]
    main_ids = {str(r.get("id")) for r in main}
    main_counts: dict[int, int] = {}
    for r in main:
        n = int(r.get("panels") or 0)
        main_counts[n] = main_counts.get(n, 0) + 1
    missing = sorted(exp_ids - main_ids) if exp_ids else []
    return {
        "ok": bool(expected) and not missing,
        "expected_total": len(expected),
        "main_total": len(main),
        "expected_by_panels": dict(sorted(exp_counts.items())),
        "main_by_panels": dict(sorted(main_counts.items())),
        "missing": missing,
        "active_total": len(rows),
    }


def search_layouts(
    panel_count: int,
    focus_panels: list[int] | None = None,
    mode: str = "single",
    split: str | None = None,
    used_signatures: set[tuple] | None = None,
    category: str | None = None,
    orientation: str | None = None,
    origin: str | None = None,
    usage: str | None = None,
    frequency: str | None = None,
) -> list[dict]:
    """Templates that satisfy the page's cut count and focus, ranked.

    - single: the named focus cut is the page's largest panel.
    - equal: the named focus cuts are the largest panels and equal within 10%.
    A page shape already used in the episode is excluded.
    """
    used = used_signatures or set()
    focus = [int(n) for n in (focus_panels or [])]
    out: list[dict] = []
    for row in layout_index():
        if row["panels"] != int(panel_count) or row["strip"] or row.get("uneven"):
            continue
        if split and ("single" if row["ratio"] >= 1.8 else "even") != split:
            continue
        if category and row["category"] != category:
            continue
        if orientation and row["orientation"] != orientation:
            continue
        if origin and row.get("origin") != origin:
            continue
        if usage and usage not in (row.get("usage") or []):
            continue
        if frequency and row.get("frequency") != frequency:
            continue
        if row["signature"] in used:
            continue
        shares = row["shares"]
        if focus:
            idx = [n - 1 for n in focus if 1 <= n <= len(shares)]
            if len(idx) != len(focus):
                continue
            if mode == "equal":
                picked = [shares[i] for i in idx]
                rest = [s for i, s in enumerate(shares) if i not in idx]
                if not picked or min(picked) <= 0:
                    continue
                if max(picked) / min(picked) > 1.1:
                    continue
                if rest and max(rest) > min(picked):
                    continue
            else:
                top = max(shares)
                if shares[idx[0]] < top - 1e-6:
                    continue
                if any(shares[i] >= shares[idx[0]] for i in range(len(shares)) if i != idx[0]):
                    continue
                # "dominant" has to be visibly dominant, not a 3% lead
                if row["ratio"] < 1.3:
                    continue
        out.append(row)
    # focus share near 55% for one dominant cut; for equal pages the most
    # even panels first. Ties are broken by id, so the result is stable.
    if mode == "equal":
        out.sort(key=lambda r: (0 if r.get("origin") == "source" else 1,
                                round(max(r["shares"]) - min(r["shares"]), 2),
                                r["id"]))
    else:
        out.sort(key=lambda r: (0 if r.get("origin") == "source" else 1,
                                abs(r["dominant_share"] - 0.55), r["id"]))
    return out


def dominant(lay: dict) -> dict:
    """The page's dominant panel: its share of the page and how far ahead of the
    second panel it is. Both measured, neither guessed."""
    panels = lay.get("panels") or []
    if not panels:
        return {"share": 0.0, "ratio": 0.0, "n": 0}
    areas = [
        (p["bbox"][2] - p["bbox"][0]) * (p["bbox"][3] - p["bbox"][1])
        for p in panels
    ]
    total = sum(areas) or 1.0
    srt = sorted(areas, reverse=True)
    second = srt[1] if len(srt) > 1 else 0.0
    return {
        "share": round(srt[0] / total, 3),
        "ratio": round(srt[0] / second, 2) if second else 0.0,
        "n": lay["panels"][areas.index(srt[0])]["n"],
    }


def classify(lay: dict) -> str:
    """What kind of page this layout is for, from the geometry alone.

    Two ways a page can be cut, and they are measured, not named after a story
    beat — dominance is the largest panel against the second, and share is the
    largest against the page:

    - `single`  one panel carries the page: the subject, seen whole or close.
    - `even`    panels of near-equal weight, in one order.
    """
    d = dominant(lay)
    # two ways a page can be cut, measured from the boxes
    if d["ratio"] >= 1.8:
        return "single"         # one panel carries the page; the rest are beside it
    return "even"               # panels of near-equal weight, in one order


def tier_layout_summary() -> list[dict]:
    """The 13 kata, resolved at M so the dominant panel can be reported too."""
    out = []
    for tpl in library()["templates"]:
        panels = instantiate(tpl["id"], "M", "rtl")
        out.append({
            "id": tpl["id"], "name_en": tpl["name_en"], "name_ja": tpl["name_ja"],
            "panels": len(panels), "tiers": len(tpl["tiers"]),
            "source": "tier", "detail": False,
            "focus": _focus([{"n": p["n"], "bbox": p["bbox"],
                              "position": f"tier {p['tier']}"} for p in panels]),
        })
    return out


def instantiate_moss(layout_id: str, tier: str, reading: str) -> list[dict]:
    """A dataset layout (normalised fractions) -> panels in page ratios."""
    lay = moss_layout(layout_id)
    if lay is None:
        raise KeyError(layout_id)

    def box(fraction: list[float]) -> list[float]:
        x1, y1, x2, y2 = fraction
        if reading == "ltr":
            x1, x2 = 1 - x2, 1 - x1
        return [round(x1, 6), round(y1, 6), round(x2, 6), round(y2, 6)]

    panels = []
    for p in sorted(lay["panels"], key=lambda x: x["n"]):
        panels.append({
            "n": p["n"],
            "tier": p["n"] - 1,
            "bbox": box(p["bbox"]),
            "content_bbox": box(p.get("content_bbox", p["bbox"])),
            "shape": p.get("shape", "rectangular"),
            "position": p.get("position", ""),
            "parent": p.get("parent"),
        })
    return panels


def _map_box(inner: list[float], outer: list[float], target: list[float]) -> list[float]:
    ow = max(1e-6, outer[2] - outer[0])
    oh = max(1e-6, outer[3] - outer[1])
    nw = target[2] - target[0]
    nh = target[3] - target[1]
    return [
        target[0] + (inner[0] - outer[0]) / ow * nw,
        target[1] + (inner[1] - outer[1]) / oh * nh,
        target[0] + (inner[2] - outer[0]) / ow * nw,
        target[1] + (inner[3] - outer[1]) / oh * nh,
    ]


def apply_weights(panels: list[dict], weights: list[float] | None,
                  reading: str = "rtl") -> list[dict]:
    """Resize a band/column layout's cuts by a weight vector.

    The base layout decides the arrangement; the weights decide how much of
    the page each cut takes. Rows get their height from the weight, columns
    their width (read right-to-left for rtl). A 3-cut rows base with weights
    [0.26, 0.48, 0.26] is the same arrangement as the base, with the middle
    cut enlarged - the shape is new without needing a new template.
    """
    n = len(panels)
    if not weights or len(weights) != n or n < 2:
        return panels
    ws = [max(0.01, float(w)) for w in weights]
    total_w = sum(ws) or 1.0
    ws = [w / total_w for w in ws]
    order = sorted(panels, key=lambda p: p.get("n", 0))
    boxes = [p["bbox"] for p in order]
    xmin = min(b[0] for b in boxes)
    xmax = max(b[2] for b in boxes)
    ymin = min(b[1] for b in boxes)
    ymax = max(b[3] for b in boxes)
    rows = all((b[2] - b[0]) >= 0.9 * (xmax - xmin) for b in boxes)
    cols = all((b[3] - b[1]) >= 0.9 * (ymax - ymin) for b in boxes)
    placed: list[tuple[dict, list[float]]] = []
    if rows:
        total = ymax - ymin
        gap = max(0.0, (total - sum(b[3] - b[1] for b in boxes)) / (n - 1))
        usable = total - gap * (n - 1)
        y = ymin
        for p, w, b in zip(order, ws, boxes):
            h = usable * w
            placed.append((p, [b[0], y, b[2], y + h]))
            y += h + gap
    elif cols:
        total = xmax - xmin
        gap = max(0.0, (total - sum(b[2] - b[0] for b in boxes)) / (n - 1))
        usable = total - gap * (n - 1)
        widths = [usable * w for w in ws]
        if reading == "ltr":
            x = xmin
            for i, (p, b) in enumerate(zip(order, boxes)):
                placed.append((p, [x, b[1], x + widths[i], b[3]]))
                x += widths[i] + gap
        else:
            x = xmax
            for i, (p, b) in enumerate(zip(order, boxes)):
                placed.append((p, [x - widths[i], b[1], x, b[3]]))
                x -= widths[i] + gap
    else:
        return panels
    out = []
    for p, nb in placed:
        nb = [round(v, 6) for v in nb]
        q = dict(p)
        q["bbox"] = nb
        if isinstance(p.get("content_bbox"), list):
            q["content_bbox"] = [round(v, 6)
                                 for v in _map_box(p["content_bbox"],
                                                   p["bbox"], nb)]
        out.append(q)
    return out


DEFAULT_LAYOUT = {
    "margin_x": 0.04,
    "margin_y": 0.04,
    "gutter_x": 0.016,
    "gutter_ratio": 1.5,
    "focus_lead": 0.08,
    "min_panel_w": 0.12,
    "min_panel_h": 0.08,
    "min_aspect": 0.25,
}


def layout_policy(project: dict | None) -> dict:
    """The project's layout numbers, over the engine defaults.

    Nothing here is global taste: a project that wants a wider page margin,
    a tighter gutter or a larger focus lead sets it in project.json. The
    defaults are the neutral catalog values.
    """
    return {**DEFAULT_LAYOUT, **((project or {}).get("layout") or {})}


# The source catalog's usage tags are a selection rule, not a label. This is
# the inverse of docs/design-layout-catalog.md §6.3: a page's page_type names
# the usages that fit it. The layout stage ranks candidates by this overlap, so
# a dialogue page is not given a "Character entrance" breakout.
PAGE_TYPE_USAGE: dict[str, set[str]] = {
    "character_intro": {"Character entrance", "Full-length figure at a doorway",
                        "Character emphasis", "Context and contrast",
                        "Emotional response", "Establishing scenery"},
    "dialogue": {"Dialogue", "Successive dialogue", "Action and reaction",
                 "Context and reaction"},
    "debate": {"Dialogue", "Successive dialogue", "Action and reaction",
               "Tension", "Conflict"},
    "reaction": {"Quiet reaction", "Quiet afterbeat", "Afterbeat",
                 "Context and reaction", "Emotional response",
                 "Strong contrast", "Scene contrast", "Elapsed time"},
    "reveal": {"Major reveal", "Key beat", "Opening", "Tension",
               "Sudden turn", "Strong contrast"},
    "action": {"Action", "Action and reaction", "Key beat", "Tension",
               "Sudden turn"},
    "transition": {"Time break", "Time passage", "Breath-held pause",
                   "Elapsed time", "Quiet afterbeat", "Scene contrast",
                   "Establishing scenery"},
    "montage": {"Everyday scene", "Small movements", "Sequence",
                "Time passage"},
    "process": {"Everyday scene", "Small movements", "Sequence"},
}

# The source 79 binds usage to a panel count and a frequency class: a reaction
# is a 2/3/4-cut special, a reveal is a 1/2/3-cut key beat, a transition is a
# 2/3/6/7-cut time passage, and a 5-cut straight is dialogue/tension. A page
# whose page_type has no source layout at its cut count is the normal fallback
# case, not a selection bug.
PAGE_TYPE_PANELS: dict[str, set[int]] = {
    "character_intro": {2, 5},
    "dialogue": {4, 5},
    "debate": {4, 5},
    "reaction": {2, 3, 4},
    "reveal": {1, 2, 3, 5},
    "action": {3, 5},
    "transition": {2, 3, 6, 7},
    "montage": {6},
    "process": {6},
}


def usage_score(row: dict, page_type: str | None) -> int:
    """How many of the page type's usages this layout declares."""
    wanted = PAGE_TYPE_USAGE.get(str(page_type or ""), set())
    return len(wanted & set(row.get("usage") or []))


def page_types_for(row: dict) -> list[str]:
    """The page types a layout's source usage tags serve (inverse §6.3)."""
    tags = set(row.get("usage") or [])
    return sorted(pt for pt, usages in PAGE_TYPE_USAGE.items()
                  if tags & usages)


def normalize_gutters(panels: list[dict], policy: dict | None = None) -> list[dict]:
    """One gutter width across the page: horizontal g, vertical 1.5g.

    The arrangement (rows, columns, which cut is large) is kept. Only the
    gutters are rebuilt: row heights share the page minus (rows-1)*g_y, and the
    widths inside a row share it minus (cols-1)*g_x. A row with one cut keeps
    its width and side, so a deliberately offset band stays offset.

    Boxes are page ratios (0..1). A layout whose rows overlap (a diagonal bbox)
    is returned unchanged: there is no row grid to normalise.
    """
    pol = {**DEFAULT_LAYOUT, **(policy or {})}
    order = sorted(panels, key=lambda p: int(p.get("n", 0)))
    if len(order) < 2:
        return panels
    boxes = [list(p["bbox"]) for p in order]
    old_x0 = min(b[0] for b in boxes)
    old_x1 = max(b[2] for b in boxes)
    # the page margin is the project's, not the engine's
    mx, my = float(pol["margin_x"]), float(pol["margin_y"])
    x0, x1 = mx, 1.0 - mx
    y0, y1 = my, 1.0 - my
    W, H = x1 - x0, y1 - y0
    if W <= units.EPS or H <= units.EPS:
        return panels

    groups: dict[tuple, list[int]] = {}
    for i, b in enumerate(boxes):
        groups.setdefault((round(b[1], 6), round(b[3], 6)), []).append(i)
    rows = sorted(groups.items(), key=lambda kv: kv[0][0])
    for (a0, a1), (b0, b1) in zip([k for k, _ in rows], [k for k, _ in rows][1:]):
        if b0 < a1 - units.EPS:
            return panels

    gx = float(pol["gutter_x"]) * W
    # the vertical gutter is a ratio of the horizontal one, on the page's real
    # shape: a width length becomes a y ratio through the aspect
    gy = gx * float(pol["gutter_ratio"]) / units.PAGE_ASPECT
    heights = [k[1] - k[0] for k, _ in rows]
    usable_h = H - gy * (len(rows) - 1)
    if usable_h <= units.EPS or sum(heights) <= units.EPS:
        return panels
    hscale = usable_h / sum(heights)

    new_y: dict[tuple, tuple[float, float]] = {}
    y = y0
    for (key, members) in rows:
        h = (key[1] - key[0]) * hscale
        new_y[key] = (y, y + h)
        y += h + gy

    out: list[dict] = []
    for i, p in enumerate(order):
        key = (round(boxes[i][1], 6), round(boxes[i][3], 6))
        ny0, ny1 = new_y[key]
        members = sorted(groups[key], key=lambda j: boxes[j][0])
        if len(members) == 1:
            # A lone band that filled the layout's frame is a full-width band:
            # re-margin it to the project's frame (every page shares one outer
            # margin). A deliberately narrower band keeps its side and width,
            # only clamped inside the project frame.
            band_w = boxes[i][2] - boxes[i][0]
            if band_w >= (old_x1 - old_x0) - units.EPS:
                nx0, nx1 = x0, x1
            else:
                nx0 = max(x0, min(boxes[i][0], x1 - units.EPS))
                nx1 = min(x1, max(boxes[i][2], x0 + units.EPS))
        else:
            widths = [boxes[j][2] - boxes[j][0] for j in members]
            usable_w = W - gx * (len(members) - 1)
            wscale = usable_w / sum(widths) if sum(widths) > units.EPS else 1.0
            x = x0
            placed: dict[int, tuple[float, float]] = {}
            for j, w in zip(members, widths):
                nw = w * wscale
                placed[j] = (x, x + nw)
                x += nw + gx
            nx0, nx1 = placed[i]
        nb = [round(nx0, 6), round(ny0, 6), round(nx1, 6), round(ny1, 6)]
        q = dict(p)
        q["bbox"] = nb
        if isinstance(p.get("content_bbox"), list):
            q["content_bbox"] = [round(v, 6) for v in
                                 _map_box(p["content_bbox"], p["bbox"], nb)]
        out.append(q)
    return out


def resize_focus(panels: list[dict], focus_n: int, share: float,
                 reading: str = "rtl", policy: dict | None = None) -> list[dict]:
    """Enlarge the focus cut on ANY layout, shrinking the rest to fit.

    The assigned layout keeps its arrangement. Two levers scale the page: the
    focus row's height and the focus column's width. Growing both by k makes
    the focus panel k² times its old area; the same row and column shrink to
    fill the frame, so the panel set keeps tiling the page. Every other cut
    keeps at least `min_frac` of the page, and the gutters are preserved.

    Returns new panel dicts (page ratios). When the layout has a cut that
    spans rows (no single row to scale), the input is returned unchanged.
    """
    order = sorted(panels, key=lambda p: int(p.get("n", 0)))
    n = len(order)
    if n < 2 or not (0.15 <= float(share) <= 0.75):
        return panels
    fi = int(focus_n) - 1
    if not (0 <= fi < n):
        return panels
    # A page has n cuts; the fair share is 1/n. The focus may lead by at most
    # 10 percentage points (and never past 45%), so the remaining cuts still
    # have room to exist. On a 5-cut page the focus tops out at 30%, on a
    # 6-cut page at ~27% — not the 40-50% that would swallow the rest.
    pol = {**DEFAULT_LAYOUT, **(policy or {})}
    fair = 1.0 / n
    lead = float(pol["focus_lead"])
    share = min(float(share), min(0.45, fair + lead))
    share = max(share, fair + 0.02)
    boxes = [list(p["bbox"]) for p in order]
    x0 = min(b[0] for b in boxes)
    x1 = max(b[2] for b in boxes)
    y0 = min(b[1] for b in boxes)
    y1 = max(b[3] for b in boxes)
    W, H = x1 - x0, y1 - y0
    if W <= units.EPS or H <= units.EPS:
        return panels

    # an uneven-gutter layout is already broken: scaling it only moves the
    # broken gaps around
    norm = [((b[0] - x0) / W, (b[1] - y0) / H,
             (b[2] - x0) / W, (b[3] - y0) / H) for b in boxes]
    if uneven_gutters(norm):
        return panels

    # diagonal layouts draw polygons whose bounding boxes overlap: there is no
    # clean tiling to scale, so leave them alone rather than create overlaps
    for i in range(n):
        for j in range(i + 1, n):
            a, b = boxes[i], boxes[j]
            ox = min(a[2], b[2]) - max(a[0], b[0])
            oy = min(a[3], b[3]) - max(a[1], b[1])
            if ox > units.EPS and oy > units.EPS:
                return panels

    # rows: panels sharing the same top and bottom edge
    groups: dict[tuple, list[int]] = {}
    for i, b in enumerate(boxes):
        groups.setdefault((round(b[1], 6), round(b[3], 6)), []).append(i)
    rows = sorted(groups.items(), key=lambda kv: kv[0][0])
    # a spanning cut would overlap two row bands; refuse rather than tear it
    for (a0, a1), (b0, b1) in zip([k for k, _ in rows], [k for k, _ in rows][1:]):
        if b0 < a1 - units.EPS:
            return panels

    focus_key = (round(boxes[fi][1], 6), round(boxes[fi][3], 6))
    if focus_key not in groups:
        return panels
    members = groups[focus_key]
    order_row = sorted(members, key=lambda i: boxes[i][0], reverse=(reading != "ltr"))
    focus_w = boxes[fi][2] - boxes[fi][0]
    focus_h = boxes[fi][3] - boxes[fi][1]
    if focus_w <= 0 or focus_h <= 0:
        return panels

    # gutters are part of the frame, not of a panel
    row_heights = [boxes[m[0]][3] - boxes[m[0]][1] for _, m in rows]
    gap_y = max(0.0, (H - sum(row_heights)) / max(1, len(rows) - 1))
    row_widths = [boxes[i][2] - boxes[i][0] for i in order_row]
    gap_x = max(0.0, (W - sum(row_widths)) / max(1, len(order_row) - 1))

    # k: the uniform growth that gives the focus its target share, clamped so
    # every other row/column keeps at least min_frac
    target = max(0.15, min(0.75, float(share))) * W * H
    ratio = target / (focus_w * focus_h)
    min_w = float(pol["min_panel_w"]) * W
    min_h = float(pol["min_panel_h"]) * H
    max_w = W - gap_x * (len(order_row) - 1) - min_w * (len(order_row) - 1)
    max_h = H - gap_y * (len(rows) - 1) - min_h * (len(rows) - 1)
    kw_max = max(1.0, max_w / focus_w) if len(order_row) > 1 else 1.0
    kh_max = max(1.0, max_h / focus_h) if len(rows) > 1 else 1.0
    # Grow the direction the arrangement can give without turning a neighbour
    # into a sliver: a focus that shares its row grows the row taller (its
    # columns keep their widths); a focus that owns its row/column grows that
    # dimension. A genuinely mixed focus can use both only after the first.
    if kw_max <= 1.001 and kh_max <= 1.001:
        return panels
    if len(rows) == 1:
        kw, kh = min(ratio, kw_max), 1.0
    elif len(order_row) == 1:
        kw, kh = 1.0, min(ratio, kh_max)
    else:
        # grow the row first, then widen the focus only as far as keeps every
        # neighbour at least 12% wide and 1:3.3 tall. The percentage never
        # wins over the hard minimum.
        kh = min(ratio, kh_max)
        new_h = focus_h * kh
        # min_aspect is a physical width/height floor; a y-ratio height becomes
        # a width length through the page's shape
        min_other_w = max(float(pol["min_panel_w"]) * W,
                          float(pol["min_aspect"]) * new_h * units.PAGE_ASPECT)
        kw_limit = (W - gap_x * (len(order_row) - 1)
                    - min_other_w * (len(order_row) - 1)) / focus_w
        kw = max(1.0, min(ratio / kh, kw_limit))
        kw = min(kw, kw_max)
    new_w = focus_w * kw
    new_h = focus_h * kh

    # other columns/rows share what is left in their old proportions
    other_w = sum(boxes[i][2] - boxes[i][0] for i in order_row if i != fi)
    other_h = sum(row_heights[j] for j, (key, _) in enumerate(rows) if key != focus_key)
    free_w = W - gap_x * (len(order_row) - 1) - new_w
    free_h = H - gap_y * (len(rows) - 1) - new_h

    # y per row
    new_y: dict[tuple, tuple[float, float]] = {}
    y = y0
    for key, m in rows:
        old_h = boxes[m[0]][3] - boxes[m[0]][1]
        if key == focus_key:
            h = new_h
        else:
            h = free_h * (old_h / other_h) if other_h > 0 else old_h
        new_y[key] = (y, y + h)
        y += h + gap_y

    # x per member of the focus row; other rows keep their columns
    placed: dict[int, tuple[float, float]] = {}
    cursor = x1
    for i in order_row:
        w = new_w if i == fi else (free_w * (boxes[i][2] - boxes[i][0]) / other_w
                                   if other_w > 0 else boxes[i][2] - boxes[i][0])
        placed[i] = (cursor - w, cursor)
        cursor -= w + gap_x

    out: list[dict] = []
    for i, p in enumerate(order):
        key = (round(boxes[i][1], 6), round(boxes[i][3], 6))
        ny0, ny1 = new_y.get(key, (boxes[i][1], boxes[i][3]))
        nx0, nx1 = placed.get(i, (boxes[i][0], boxes[i][2]))
        nb = [round(nx0, 6), round(ny0, 6), round(nx1, 6), round(ny1, 6)]
        q = dict(p)
        q["bbox"] = nb
        if isinstance(p.get("content_bbox"), list):
            q["content_bbox"] = [round(v, 6) for v in
                                 _map_box(p["content_bbox"], p["bbox"], nb)]
        out.append(q)
    return out


def panel_boxes(template_id: str, tier: str, reading: str,
                weights: list[float] | None = None,
                focus_share: float | None = None,
                focus_n: int | None = None,
                policy: dict | None = None) -> tuple[list[dict], str]:
    """Panels for a layout id, from the catalog or either legacy library.

    `focus_share` enlarges the named cut on the instantiated layout and shrinks
    the rest to fit. The catalog supplies the arrangement; the share supplies
    the dominance, so a page never needs a new catalog entry to make its focus
    cut the largest.

    Every box is a page ratio (0..1); no canvas pixel is created here.
    """
    cat = catalog_layout(template_id)
    if cat is not None:
        panels = instantiate_catalog(template_id, tier, reading)
        if cat.get("origin") == "source":
            kind = "catalog-main"
        else:
            panels, kind = apply_weights(panels, weights, reading), "catalog-extension"
    elif moss_layout(template_id) is not None:
        panels = instantiate_moss(template_id, tier, reading)
        panels, kind = apply_weights(panels, weights, reading), "moss"
    else:
        panels = instantiate(template_id, tier, reading)
        panels, kind = apply_weights(panels, weights, reading), "tier"
    panels = normalize_gutters(panels, policy)
    if focus_share and focus_n:
        panels = resize_focus(panels, int(focus_n), float(focus_share),
                              reading, policy)
        panels = normalize_gutters(panels, policy)
    return panels, kind


def composition(composition_id: str) -> dict | None:
    doc = json.loads(
        _res("manga-craft/templates/moss-compositions.json").read_text(encoding="utf-8")
    )
    return next((c for c in doc["compositions"] if c["id"] == composition_id), None)


# --------------------------------------------------------------- text captions
def _orientation(vertical: bool) -> str:
    return "vertical" if vertical else "horizontal"


LANG_NAME = {"ko": "Korean", "en": "English", "ja": "Japanese"}


def _lang_word(lang: str | None) -> str:
    """The lettering language, named per item — `prompt-formats.md` §2 / §7.

    `None` leaves it out (the manga build passes none, so its output is unchanged).
    """
    return (LANG_NAME.get(lang or "", "") + " ") if lang else ""


def text_caption(kind: str, bubble: str, vertical: bool,
                 lang: str | None = None) -> str:
    """The treatment, written as a caption the compiler and preview both read.

    The shape follows the role (`comic-planning.md` §6.0). The balloon's tail is
    not part of this caption: the balloon library (comicaljs) draws it from the
    shape and the speaker's mouth, so there is nothing for the prompt to say and
    no `tail` field anywhere. `lang` names the lettering language so a recompile
    swaps it.
    """
    o = _orientation(vertical)
    w = _lang_word(lang)
    if kind == "sfx":
        return (f"Bold {w}{o} comic sound effect lettering drawn on the art at the "
                "source of the sound, with a white halo around the letters.")
    if kind == "narration":
        if bubble == "solid":
            return f"Clean {w}{o} narration text in a solid black rectangular box with white lettering."
        return f"Clean {w}{o} narration text in an opaque white rectangular box with a thin black outline."
    if kind == "thought":
        return f"Clean {w}{o} thought text in an opaque white cloud-shaped balloon with a dotted outline."
    if kind == "sign":
        return f"Clean {w}{o} signage text painted on the surface of the object."
    if kind == "title":
        return f"Clean {w}{o} title lettering set over the art."
    if bubble == "round":
        return f"Clean {w}{o} dialogue text in a rounded, opaque white speech balloon with a thin black outline."
    if bubble == "oval":
        return f"Clean {w}{o} dialogue text in an oval, opaque white speech balloon with a thin black outline."
    if bubble == "jagged":
        return f"Clean {w}{o} shouted dialogue text in a jagged, opaque white balloon with a thin black outline."
    if bubble == "rect":
        return f"Clean {w}{o} dialogue text in a flat, opaque white rectangular balloon with a thin black outline."
    return f"Loose {w}{o} floating lettering on the art, no balloon outline."


def join_lines(entry: dict, lang: str) -> str:
    lines = (entry.get("lines") or {}).get(lang)
    if not lines:
        lines = (entry.get("lines") or {}).get("en") or []
    return "\n".join(lines)


def wrapped_body(entry: dict, lang: str, bbox: list, vertical: bool) -> str:
    """The words as the declared box carries them.

    The box's own horizontal width is the wrap width: lines are lowered at a
    word boundary (a space, or a comma followed by one), never through a word,
    and the type size is the one the box was authored for. Vertical text and a
    one-word sound effect are kept as they are.
    """
    kind = str(entry.get("kind") or "dialogue")
    if vertical or kind == "sfx":
        return join_lines(entry, lang)
    authored = (entry.get("lines") or {}).get(lang)
    if isinstance(authored, list) and authored:
        # one utterance is continuous prose; the box width wraps it, never a
        # sentence boundary
        src = " ".join(str(x) for x in authored).strip()
    else:
        src = (entry.get("source") or {}).get(lang)
    if not isinstance(src, str) or not src.strip():
        return join_lines(entry, lang)
    from . import compose

    size = float(entry.get("font") or 0)
    if size > 1.0:
        # a legacy pixel size stored on a ratio conti
        size = units.font_ratio(size, 992.0)
    if size <= 0:
        # the page's default type, as a share of its width
        size = 1.0 / 48.0
    # the type and the box are both page ratios, so the wrap is identical at
    # every canvas tier; the prompt converts to pixels later
    width = max(size * 2.0, float(bbox[2]) - float(bbox[0]) - 0.002)
    lines, _ = compose.wrap_text(str(src), size, width)
    return "\n".join(lines)


# ------------------------------------------------------------- cast index prose
def cast_index_prose(ids: list[str], characters: dict[str, dict]) -> str:
    """`label: anchor, anchor.` per line — never the name (a prompt draws)."""
    out = []
    for cid in ids:
        card = characters.get(cid)
        if not card:
            continue
        label = card.get("identifier_label") or "the figure"
        terms = [str(a).strip() for a in card.get("anchors", []) if str(a).strip()]
        sig = str(card.get("signature") or "").strip()
        # the signature is often already one of the anchors — do not emit it twice
        if sig and sig.lower() not in ", ".join(terms).lower():
            terms.append(sig)
        out.append(f"{label}: {', '.join(terms)}.")
    return "\n".join(out)


# ------------------------------------------------------------------ the build
def assign_panels(
    conti: dict[str, Any], project: dict[str, Any], tier_override: str | None = None
) -> dict[str, Any]:
    """Map every conti cut onto the layout panel it is drawn in.

    Shared by the build and by the lettering authoring pass so both see exactly
    the same geometry.
    """
    layout = conti.get("layout") or {}
    template_id = layout.get("template_id") or "DAN3"
    tier = tier_override or layout.get("size_tier") or project.get("canvas", {}).get("tier", "M")
    reading = layout.get("reading") or project.get("reading_direction", "rtl")

    panels, kind = panel_boxes(
        template_id, tier, reading, layout.get("weights"),
        layout.get("focus_share"),
        focus_cuts_of(conti)[0] if len(focus_cuts_of(conti)) == 1 else None,
        layout_policy(project))

    by_tier: dict[int, list[dict]] = {}
    counters: dict[int, int] = {}
    order = sorted(panels, key=lambda p: p["n"])
    if not order:
        return {"assigned": {}, "panels": [], "kind": kind, "units": "ratio",
                "width": 1.0, "height": 1.0, "tier": tier, "reading": reading}
    if kind == "tier":
        for p in panels:
            by_tier.setdefault(p["tier"], []).append(p)

    assigned: dict[int, dict] = {}
    placed = 0
    cuts = sorted(conti.get("panels", []),
                  key=lambda p: p.get("n") if isinstance(p.get("n"), int)
                  else 10**9)
    for idx, cp in enumerate(cuts, start=1):
        if kind != "tier":
            lp = order[placed] if placed < len(order) else order[-1]
            placed += 1
        else:
            t = int(cp.get("tier", 0))
            row = by_tier.get(t) or panels
            i = counters.get(t, 0)
            counters[t] = i + 1
            lp = row[i] if i < len(row) else row[-1]
        # the same key `build_page` uses: the declared n, or the cut's position
        assigned[int(cp["n"]) if isinstance(cp.get("n"), int) else idx] = lp
    return {
        "assigned": assigned, "panels": panels, "kind": kind,
        "units": "ratio", "width": 1.0, "height": 1.0,
        "tier": tier, "reading": reading,
    }


_PART_WORDS = {
    "head": ("hair", "face", "eye", "jaw", "cheek", "ear", "nose", "mouth",
             "눈", "얼굴", "머리", "턱", "볼", "귀", "코", "입"),
    "upper": ("suit", "jacket", "shirt", "tie", "blouse", "cardigan", "top",
              "collar", "sleeve", "chest", "paunch", "scarf",
              "정장", "재킷", "셔츠", "넥타이", "블라우스", "가디건", "상의",
              "옷", "가슴", "배", "스카프", "소매"),
    "lower": ("trouser", "skirt", "jeans", "belt", "waist",
              "바지", "치마", "청바지", "벨트", "허리"),
    "feet": ("shoe", "heel", "boot", "oxford", "foot", "feet",
             "구두", "신발", "굽", "발"),
    "signature": ("watch", "bracelet", "handkerchief", "ring",
                  "손목", "시계", "팔찌", "손수건"),
}


def visible_appearance(card: dict, shot: str | None,
                       beat: str | None = None) -> str:
    """The part of a character's card the cut actually shows.

    A close-up is hair/face; a medium shot adds the upper clothing; a full
    figure adds trousers and shoes. A detail (a shoe, a watch) selects the one
    part the beat names. The prompt never dumps the whole card into a
    close-up, and never leaves a named character undescribed.
    """
    parts = card.get("appearance") or {}
    s = str(shot or "").lower()
    b = str(beat or "").lower()
    if s in ("insert", "detail", "object"):
        keys = [key for key, words in _PART_WORDS.items()
                if any(w in b for w in words)]
        chosen = [str(parts[k]).strip() for k in keys
                  if str(parts.get(k) or "").strip()]
        return ", ".join(dict.fromkeys(chosen)) or str(
            parts.get("upper") or card.get("descriptor") or "").strip()
    if s in ("close", "face", "reaction"):
        pick = ["head"]
    elif s in ("full", "wide", "establish", "long"):
        pick = ["head", "upper", "lower", "feet", "signature"]
    else:
        pick = ["head", "upper", "signature"]
    return ", ".join(str(parts[p]).strip() for p in pick
                     if str(parts.get(p) or "").strip())


def standalone_caption(beat: str, cards: list[dict],
                       shot: str | None, replace_names: bool = True) -> str:
    """One cut is drawn alone: its caption must stand without the page.

    A cast name is not a prompt ("Park's shoe" tells the model nothing). Replace
    every name with the card's prompt label — "the heavy middle-aged man in a
    charcoal pinstripe suit" — and append the part of the card the shot shows.
    """
    text = str(beat or "").strip()
    if not replace_names:
        # the project opted out: keep its own wording and append the card
        anchor = cards[0] if cards else None
        if anchor and anchor.get("descriptor"):
            return f"{text} {anchor['descriptor']}".strip()
        return text
    shapes: list[str] = []
    for card in cards:
        subject = str(card.get("prompt_subject") or "").strip()
        label = f"the {subject}" if subject else str(
            card.get("prompt_label") or "").strip()
        names = [str(v) for v in (card.get("name") or {}).values() if v]
        names.append(str(card.get("id") or ""))
        # captions say "Park", not "Park Bu-jang": the surname alone is a name.
        # Hyphenated given names ("Do-hyun") stay whole.
        for n in list(names):
            for tok in re.split(r"\s+", n):
                if re.search(r"[\uac00-\ud7af]", tok):
                    if len(tok) >= 2:
                        names.append(tok)
                elif len(tok) >= 3:
                    names.append(tok)
        if label:
            for name in sorted(set(names), key=len, reverse=True):
                if not name:
                    continue
                text = text.replace(f"{name}'s", f"{label}'s")
                text = text.replace(name, label)
        part = visible_appearance(card, shot, beat)
        if part:
            shapes.append(part)
    if shapes:
        extra = ", ".join(dict.fromkeys(shapes))
        # the label already names the main garment; add the detail the framing
        # reveals (hair, trousers, shoes, signature) when it is not there yet
        if extra.lower() not in text.lower():
            text = f"{text} {extra}".strip()
    return text[:1].upper() + text[1:] if text else text


def build_page(
    conti: dict[str, Any],
    project: dict[str, Any],
    characters: dict[str, dict],
    lang: str,
    tier_override: str | None = None,
) -> dict[str, Any]:
    """A conti plus the layout library -> a compile_layout draft.

    Every box is a page ratio. `width`/`height` are the canvas the prompt will
    be compiled for; `compile_draft` is the one place that turns ratios into
    pixels.
    """
    units.require_ratio(conti)
    mapping = assign_panels(conti, project, tier_override)
    assigned = mapping["assigned"]
    panels = mapping["panels"]
    kind = mapping["kind"]
    width, height = tier_size(mapping["tier"])
    reading = mapping["reading"]

    cl = script("compile_layout.py")
    items: list[dict[str, Any]] = []
    present: list[str] = []

    cuts = sorted(conti.get("panels", []),
                  key=lambda p: p.get("n") if isinstance(p.get("n"), int)
                  else 10**9)
    for idx, cp in enumerate(cuts, start=1):
        key = int(cp["n"]) if isinstance(cp.get("n"), int) else idx
        lp = assigned.get(key)
        if lp is None:
            continue

        anchor = cp.get("anchor_of")
        named: list[str] = []
        if anchor:
            named.append(str(anchor))
        for cid in cp.get("characters") or []:
            if str(cid) not in named:
                named.append(str(cid))
        cards = [characters[str(cid)] for cid in named
                 if characters.get(str(cid))]
        replace_names = bool(
            (project.get("prompt") or {}).get("replace_names_with_appearance"))
        caption = standalone_caption(cp.get("beat", ""), cards, cp.get("shot"),
                                     replace_names)
        # the face the cut asks for, per staged figure: words for the model
        # beside the silhouette the preview draws from the same field
        expr_by_id = {str(f.get("id")): str(f.get("expression") or "")
                      for f in (cp.get("figures") or []) if isinstance(f, dict)}
        card_by_id = {str(c.get("id")): c for c in cards}
        breakout_by_id = {str(f.get("id")): bool(f.get("breakout"))
                          for f in (cp.get("figures") or []) if isinstance(f, dict)}
        expr_phrases = []
        for cid in named:
            expr = expr_by_id.get(str(cid))
            breaks = breakout_by_id.get(str(cid))
            if (not expr or expr == "neutral") and not breaks:
                continue
            card = card_by_id.get(str(cid)) or {}
            subj = str(card.get("prompt_subject") or "").strip()
            who = (f"the {subj}" if subj
                   else str(card.get("prompt_label") or "").strip() or str(cid))
            if expr and expr != "neutral":
                art = "an" if expr[:1] in "aeiou" else "a"
                expr_phrases.append(f"{who} has {art} {expr} expression")
            if breaks:
                expr_phrases.append(
                    f"{who} breaks out of the panel frame into the "
                    "neighbouring empty space")
        if expr_phrases:
            caption = f"{caption} " + "; ".join(expr_phrases) + "."
        shape = lp.get("shape", "rectangular")
        tags: list[str] = []
        if shape and shape != "rectangular":
            caption = f"A {shape} manga panel. {caption}".strip()
            # a slanted/oval panel's bounding box may overlap a neighbour's; the
            # tag tells the validator this rectangle is a stand-in for a polygon
            tags = [f"shape:{shape}"]
        item: dict[str, Any] = {
            "label": "character" if anchor else "object",
            "caption": caption,
            "bbox": list(lp["bbox"]),
            # wiring key for stage 8: which conti panel this box is. `note` is
            # dropped at compile time, so it never reaches the prompt.
            "note": f"panel-{int(cp.get('n', len(items) + 1))}",
        }
        if tags:
            item["tags"] = tags
        if anchor:
            item["ref_id"] = anchor
        items.append(item)
        for cid in cp.get("characters", []):
            if cid not in present:
                present.append(cid)

    # text items, placed per §5
    cut_by_n = {int(cp.get("n", 0)): cp for cp in conti.get("panels", [])}
    taken_by_panel: dict[int | None, list] = {}
    text_index: dict[int | None, int] = {}
    kind_rank = {"narration": 0, "sfx": 1, "thought": 2, "dialogue": 3}
    ordered = sorted(
        conti.get("texts", []),
        key=lambda e: (
            e.get("panel_ref") if isinstance(e.get("panel_ref"), int) else 0,
            kind_rank.get(str(e.get("kind")), 4),
            str(e.get("id", "")),
        ),
    )
    for entry in ordered:
        body = join_lines(entry, lang)
        if not body.strip():
            continue
        vertical = bool(entry.get("vertical"))
        key = entry.get("panel_ref")
        taken = taken_by_panel.setdefault(key, [])
        idx = text_index.get(key, 0)
        text_index[key] = idx + 1
        bbox = _text_bbox(
            entry, assigned, width, height, body, vertical, cl, taken,
            cut=cut_by_n.get(int(key)) if isinstance(key, int) else None,
            reading=reading, index=idx,
            ratio_units=str(conti.get("units") or "") == "ratio",
        )
        if bbox is None:
            continue
        items.append({
            "label": "text",
            "caption": text_caption(
                entry.get("kind", "dialogue"),
                entry.get("bubble", "round"),
                vertical,
            ),
            "text": wrapped_body(entry, lang, bbox, vertical),
            "bbox": bbox,
            # wiring key: stage 8 keys its lettering captions by this id, and
            # compile_layout drops it before the prompt is written
            "ref_id": entry.get("id"),
        })

    style = str(conti.get("style", "")).strip()
    index = conti.get("cast_index")
    if index:
        index_prose = "\n".join(
            f"{c.get('label', 'the figure')}: {', '.join(c.get('anchors', []))}."
            for c in index
        )
    else:
        index_prose = cast_index_prose(present, characters)
    caption = style if not index_prose else f"{style}\n{index_prose}"

    draft: dict[str, Any] = {
        "width": width,
        "height": height,
        "bbox_coord_space": "ratio",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["comic", "multi_panel", "digital_painting"],
            "canvas": "multi_panel",
            "caption": caption.strip(),
        },
        "items": items,
    }
    if str(project.get("art_style", "")).startswith("fkey"):
        draft["prefix"] = FKEY_PREFIX
    return draft


def panel_geometry_key(sheet: dict) -> str:
    """A stable key for a sheet's drawn boxes.

    The artist's captions are written against the panel boxes, not against the
    lettering boxes: re-sizing a text box does not invalidate the drawing, while
    moving a panel does. Stage 9 compares this key instead of file times.
    """
    import hashlib

    parts = [f"{sheet.get('width')}x{sheet.get('height')}"]
    for it in sheet.get("items", []):
        if it.get("label") == "text":
            continue
        box = it.get("bbox")
        if isinstance(box, list) and len(box) == 4:
            parts.append(",".join(str(round(float(v), 6)) for v in box))
    return hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _font_floor(height: int) -> float:
    """The smallest letter size that still reads at this canvas height."""
    return max(9.0, 11.0 * height / 1536)


def _wide(ch: str) -> bool:
    """A full-width glyph (CJK); the rest of the estimate is latin-ish."""
    return bool(re.match(r"[\u1100-\u11ff\u2e80-\u9fff\uac00-\ud7af\uf900-\ufaff]", ch))


def _text_bbox(entry, assigned, width, height, body, vertical, cl, taken: list | None = None,
               cut: dict | None = None, reading: str = "rtl", index: int = 0,
               ratio_units: bool = False):
    """A box the lettering can actually be read in.

    A declared box is the truth and is kept exactly (see below). When a text
    item has no box, one is composed from the cut: the shot and eyeline decide
    where the people are, the free side gets the balloon. Nothing here re-fits
    an existing box to the words.
    """
    taken = taken if taken is not None else []
    floor = _font_floor(height)

    # A ratio conti stores its boxes as shares of the page; the prompt needs
    # pixels, so they are converted here, at the one boundary. A legacy pixel
    # conti is honoured as it was authored.
    if ratio_units:
        raw = entry.get("bbox_ratio")
        if not (isinstance(raw, list) and len(raw) == 4):
            raw = entry.get("bbox")
        if isinstance(raw, list) and len(raw) == 4:
            return [float(v) for v in raw]
        return None

    raw = entry.get("bbox_ratio")
    if isinstance(raw, list) and len(raw) == 4:
        raw = [
            round(float(raw[0]) * width),
            round(float(raw[1]) * height),
            round(float(raw[2]) * width),
            round(float(raw[3]) * height),
        ]
    else:
        raw = entry.get("bbox")
    if isinstance(raw, list) and len(raw) == 4:
        # The declared box is the truth. Draw it exactly where it was
        # authored: no edge check, no shrink, no re-placement, no fallback.
        return [raw[0], raw[1], raw[2], raw[3]]

    # No declared box is a conti error, never something the renderer invents.
    # The validator raises text.not-placed; the fix is in the conti/lettering
    # authoring pass, not in the picture.
    return None


def author_missing_texts(conti: dict, project: dict) -> int:
    """Declare boxes for texts that have none — the lettering authoring pass.

    This is NOT the renderer: it runs once (stage 7 / pages_lettering), writes
    the chosen box into the conti, and from then on the build draws that box
    verbatim. If a line cannot fit at the readable floor, it is left without a
    box and the validator reports the cut; nothing is crushed into the panel.
    """
    from . import compose

    units.require_ratio(conti)
    layout = conti.get("layout") or {}
    template_id = layout.get("template_id")
    if not template_id:
        return 0
    # consecutive lines of one speaker in one cut are ONE utterance split at a
    # sentence end: join them, so they do not read as two independent balloons
    groups: dict[tuple, list[dict]] = {}
    for t in conti.get("texts", []):
        if str(t.get("kind") or "") not in ("dialogue", "thought", "shout"):
            continue
        key = (t.get("panel_ref"), str(t.get("speaker") or ""))
        groups.setdefault(key, []).append(t)
    for entries in groups.values():
        for prev, cur in zip(entries, entries[1:]):
            cur.setdefault("chain", str(prev.get("id")))
    tier = layout.get("size_tier") or project.get("canvas", {}).get("tier", "M")
    reading = layout.get("reading") or project.get("reading_direction", "rtl")
    panels, _ = panel_boxes(template_id, tier, reading,
                            layout.get("weights"), layout.get("focus_share"),
                            focus_cuts_of(conti)[0]
                            if len(focus_cuts_of(conti)) == 1 else None,
                            layout_policy(project))
    assigned = {int(p["n"]): p for p in panels}
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    lang = project.get("languages", {}).get("default", "ko")
    every: list[list] = []
    stack: dict[int | None, list] = {}
    def declared(t: dict) -> list | None:
        for key in ("bbox", "bbox_ratio"):
            b = t.get(key)
            if isinstance(b, list) and len(b) == 4:
                return b
        return None

    # a declared box already occupies the page: a new carrier must not sit on it,
    # in its own cut or in the neighbouring one (lettering never sits on
    # lettering anywhere on the page).
    for t in conti.get("texts", []):
        box = declared(t)
        if box is not None:
            every.append(box)
            ref = t.get("panel_ref")
            stack.setdefault(int(ref) if isinstance(ref, int) else None, []).append(box)
    written = 0
    for t in conti.get("texts", []):
        if declared(t) is not None:
            continue
        ref = t.get("panel_ref")
        ref = int(ref) if isinstance(ref, int) else None
        base = assigned.get(ref) or (next(iter(assigned.values())) if assigned else None)
        if base is None:
            continue
        body = "\n".join((t.get("lines") or {}).get(lang) or [])
        if not body.strip():
            continue
        vertical = bool(t.get("vertical"))
        # one type size for the page, as a share of its WIDTH so it never
        # depends on the canvas tier and wraps with the box width
        font = max(18.0 / 992.0, 1.0 / 48.0)
        variants = [_fit_balloon(body, vertical, font)]
        cut = cuts.get(ref, {})
        figures = compose.figure_slots(cut,
                                       base.get("content_bbox") or base["bbox"],
                                       reading)
        peers = [x for x in conti.get("texts", [])
                 if x.get("panel_ref") == ref
                 and str(x.get("kind")) in ("dialogue", "thought", "shout")]
        object_cut = (cut.get("object_at") not in (None, "", "outside")
                      or (str(cut.get("shot")) == "insert"
                          and not cut.get("characters"))) \
            and not cut.get("characters")
        _, box, _ = compose.author_box(
            base.get("content_bbox") or base["bbox"], figures, variants,
            str(t.get("kind") or "dialogue"), reading, every,
            t.get("speaker") or None, font, floor=12.0 / 992.0,
            page_box=[0.0, 0.0, 1.0, 1.0],
            stack=stack.get(ref, []),
            first_text=not stack.get(ref),
            multi_text=len(peers) >= 2 and str(t.get("kind")) in
            ("dialogue", "thought", "shout"),
            object_cut=object_cut,
        )
        if box is None:
            continue
        # The authored box is the truth. It is already a ratio of the page, so
        # no canvas is needed and the same box holds at every tier. A box
        # outside its cut (or outside the page) is still drawn where it was put;
        # this pass neither clamps nor moves it.
        rounded = [round(float(v), 6) for v in box]
        t["bbox"] = rounded
        t["bbox_ratio"] = list(rounded)
        t["font"] = round(font, 6)
        t["box_source"] = "auto"
        every.append(rounded)
        stack.setdefault(ref, []).append(rounded)
        written += 1
    return written


# --------------------------------------------------------------- compilation
def draft_px(draft: dict[str, Any]) -> dict[str, Any]:
    """A ratio draft -> the pixel draft `compile_layout.py` expects.

    This is the prompt boundary: the only place a ratio page box becomes a
    canvas pixel box. A legacy pixel draft is returned unchanged.
    """
    if str(draft.get("bbox_coord_space") or "abs") != "ratio":
        return draft
    import copy

    out = copy.deepcopy(draft)
    w = float(out.get("width") or 1.0)
    h = float(out.get("height") or 1.0)
    for it in out.get("items", []):
        b = it.get("bbox")
        if isinstance(b, list) and len(b) == 4:
            it["bbox"] = units.to_px(b, w, h)
    out["bbox_coord_space"] = "abs"
    return out


def compile_draft(draft: dict[str, Any]) -> str:
    """Validate a draft and return the prompt text (with the trigger line)."""
    cl = script("compile_layout.py")
    tmp = _tmp("compile")
    tmp.write_text(json.dumps(draft_px(draft), ensure_ascii=False),
                   encoding="utf-8")
    try:
        normalized = cl.load_draft(tmp)
    finally:
        tmp.unlink(missing_ok=True)
    result = cl.compile_layout(normalized)
    payload = json.dumps(result, ensure_ascii=False, indent=2)
    if normalized.get("prefix"):
        # the reference form is the trigger, then a LITERAL \n (two characters),
        # then the JSON — see verified-examples.md, "Trigger"
        payload = normalized["prefix"] + "\\n" + payload
    return payload


def compile_sections(draft: dict[str, Any]) -> str:
    """A Type B draft -> a sectioned prompt (docs/reference-prompts/B-*).

    The trigger line is first, followed by a **literal** `\\n` (the reference
    samples use the two characters, not a newline). Then the style section, then
    one section per region. No JSON, no boxes.
    """
    artist = str(draft.get("artist") or "fkey").strip()
    style = str(draft.get("style_and_aesthetic", "")).strip()
    parts = [f"<|artist|>{artist}<|/artist|>\\n"]
    parts.append(f"<|style_and_aesthetic|>{style}<|/style_and_aesthetic|>")
    for s in draft.get("sections", []):
        name = str(s.get("name", "")).strip()
        cap = str(s.get("caption", "")).strip()
        if not name:
            continue
        parts.append(f"<|{name}|>{cap}<|/{name}|>")
    return "\n".join(parts)


def _frame_bbox(width: int, height: int, box: Any = None) -> list[int]:
    """The single-frame item's box — the model's, or most of the canvas."""
    if isinstance(box, list) and len(box) == 4:
        return [round(v) for v in box]
    mx, my = width * 0.04, height * 0.04
    return [round(mx), round(my), round(width - mx), round(height - my)]


def _fit_balloon(body: str, vertical: bool, font: float,
                 max_ratio: float = 4.6) -> str:
    """Wrap a line until its box is no more than `max_ratio` long.

    A 12:1 strip is not a balloon. Short lines keep their shape; a long line is
    broken at a space (or a character run for Japanese) until the box is close
    to a balloon's proportion.
    """
    cl = script("compile_layout.py")
    lines = body.split("\n")
    for _ in range(6):
        need_w, need_h = cl.required_box("\n".join(lines), vertical, font)
        if need_w <= 0 or need_h <= 0:
            break
        ratio = (need_h / need_w) if vertical else (need_w / need_h)
        if ratio <= max_ratio:
            break
        i = max(range(len(lines)), key=lambda k: len(lines[k]))
        line = lines[i]
        if len(line) < 6:
            break
        mid = len(line) // 2
        cut = line.rfind(" ", 0, mid + 2)
        if cut <= 0:
            cut = mid
        lines[i:i + 1] = [line[:cut].strip(), line[cut:].strip()]
    return "\n".join(lines)


def _default_text_box(body: str, vertical: bool, width: int, height: int,
                      slot: int, container: list[float] | None = None) -> list[int]:
    """A safe box for a line the scene did not place, inside its own cut."""
    cl = script("compile_layout.py")
    font = max(11.0, height / 70)
    body = _fit_balloon(body, vertical, font)
    need_w, need_h = cl.required_box(body, vertical, font)
    pad = font * 0.6
    if isinstance(container, list) and len(container) == 4:
        cx1, cy1, cx2, cy2 = [float(v) for v in container]
        cw, ch = max(1.0, cx2 - cx1), max(1.0, cy2 - cy1)
        # if the words do not fit the cut, there is no box to force them into
        if need_w + pad * 2 > cw or need_h + pad * 2 > ch:
            return None
        w = min(need_w + pad * 2, cw * 0.9)
        h = min(need_h + pad * 2, ch * 0.45)
        x1 = cx2 - w - pad          # RTL: the carrier hugs the right side
        x1 = max(cx1 + pad, x1)
        y1 = cy1 + pad + (slot % 3) * (h + pad * 0.5)
        y1 = min(y1, cy2 - h - pad)
        return [round(x1), round(y1), round(x1 + w), round(y1 + h)]
    w = min(need_w + pad * 2, width * 0.6)
    h = min(need_h + pad * 2, height * 0.3)
    x1 = width * 0.06 + (slot % 2) * width * 0.28
    y1 = height * 0.06 + (slot // 2) * h
    x1 = min(x1, width - w - 8)
    y1 = min(y1, height - h - 8)
    return [round(x1), round(y1), round(x1 + w), round(y1 + h)]


def compile_single_frame(
    scene: dict[str, Any],
    project: dict[str, Any],
    characters: dict[str, dict],
    lang: str,
    tier_override: str | None = None,
    continuity: str | None = None,
    style_suffix: str | None = None,
) -> dict[str, Any]:
    """A comic scene -> a Type C draft: one still frame plus its lettering.

    A comic page is a single frame (`summary.canvas: "single"`), so there are no
    panel boxes to instantiate — the frame is the whole picture and the scene
    describes what is drawn inside it. Text boxes come from the scene, or are
    placed safely inside the frame.

    **Identity is described, never labelled.** A figure's FULL description appears
    exactly once per page (`reference-prompts/README.md` R-A), and a comic page
    is one frame — so that frame always carries the character's full `descriptor`.
    The `summary.caption` also carries the cast total (`authoring-spec.md` §10.6.7,
    §10.7). A bare `identifier_label` or `ref_id` never stands in for a person.
    """
    tier = tier_override or project.get("canvas", {}).get("tier", "M")
    width, height = tier_size(tier)

    # The scene stores page ratios (0..1): the same composition at every canvas
    # tier. This is the prompt boundary, where a ratio becomes a pixel box.
    def _box(raw: list[float]) -> list[int]:
        return [round(float(raw[0]) * width), round(float(raw[1]) * height),
                round(float(raw[2]) * width), round(float(raw[3]) * height)]

    # the drawing style is the PROJECT's, chosen by the user (a preset or their
    # own sentence) — not something the story model bakes in. The scene's own
    # `style` is only a fallback for a project that has not set one.
    style = str(project.get("art_style_prompt") or "").strip() or str(scene.get("style", "")).strip()
    texts = scene.get("texts", []) or []

    # Who is drawn on this frame, lead first. `characters` is the frame's cast;
    # `anchor_of` names the lead. Falls back to the speakers when neither is
    # given. R-A: EVERY character on the page gets their FULL description once,
    # and R-D: every one of them enters the cast index.
    present: list[str] = []
    for cid in (scene.get("characters") or []):
        if cid and cid not in present:
            present.append(cid)
    anchor = scene.get("anchor_of")
    if anchor and anchor not in present:
        present.insert(0, anchor)
    if not present:
        for t in texts:
            sp = t.get("speaker")
            if sp and sp not in present:
                present.append(sp)
    if anchor in present:
        present.remove(anchor)
        present.insert(0, anchor)
    present = [c for c in present if c in characters] or present

    # the place's colour/light and the count tags go on the style line, the way
    # the reference does (`… deep navy-blue palette with soft bright indoor
    # daylight, crisp … speech bubbles, 1girl, 1boy, …`)
    style_line = style
    if style_suffix:
        style_line = f"{style}, {style_suffix.strip()}".strip(", ")
    index_prose = cast_index_prose(present, characters)
    caption = style_line if not index_prose else f"{style_line}\n{index_prose}"

    scene_text = str(scene.get("scene", "")).strip()
    # each present figure's canonical descriptor, lead first; §9 keeps its
    # `Apparent age group:` head at the head, and the scene/action follows.
    head_parts: list[str] = []
    for c in present:
        d = str(characters.get(c, {}).get("descriptor") or "").strip()
        if not d:
            continue
        # only the first figure keeps its `Apparent age group:` head; stacked
        # copies read as a stutter in one caption
        if head_parts:
            d = re.sub(r"^\s*Apparent age group:\s*[^.]*\.\s*", "", d, count=1, flags=re.I).strip()
        head_parts.append(d)
    head = " ".join(head_parts)
    body_text = f"{head} {scene_text}".strip() if head else scene_text
    # continuity: page N is not a fresh picture — it is the next frame of one
    # running moment. Without this the model invents a new mood each page.
    if continuity:
        body_text = f"{body_text} {continuity.strip()}".strip()
    frame_cap = body_text
    # any figure on the page makes it a `character` frame
    label = "character" if present else (scene.get("label") or "object")

    raw_frame = scene.get("frame_bbox")
    frame_item: dict[str, Any] = {
        "label": label,
        "caption": frame_cap,
        "bbox": _box(raw_frame) if isinstance(raw_frame, list) and len(raw_frame) == 4
        else _frame_bbox(width, height),
    }
    if anchor:
        frame_item["ref_id"] = anchor
    items: list[dict[str, Any]] = [frame_item]

    for t in sorted(texts, key=lambda e: e.get("id", "")):
        body = join_lines(t, lang)
        if not body.strip():
            continue
        vertical = bool(t.get("vertical"))
        bbox = t.get("bbox")
        if not (isinstance(bbox, list) and len(bbox) == 4):
            # no declared box: draw nothing and let the validator report it.
            # The renderer never invents or re-fits a carrier.
            continue
        bbox = _box(bbox)
        caption = text_caption(
            t.get("kind", "dialogue"), t.get("bubble", "round"), vertical, lang,
        )
        if t.get("chain"):
            caption = caption.rstrip(".") + ", joined to the previous balloon of the same speaker."
        item = {
            "label": "text",
            "caption": caption,
            "text": body,
            "bbox": [round(v) for v in bbox],
            "ref_id": t.get("id"),
        }
        if t.get("chain"):
            item["chain"] = str(t["chain"])
        items.append(item)

    draft: dict[str, Any] = {
        "width": width,
        "height": height,
        "bbox_coord_space": "abs",
        "bbox_format": "xyxy",
        "summary": {
            "meta": ["comic", "single", "digital_painting"],
            "canvas": "single",
            "caption": caption.strip(),
        },
        "items": items,
    }
    if str(project.get("art_style", "")).startswith("fkey"):
        draft["prefix"] = FKEY_PREFIX
    return draft


def check_draft(draft: dict[str, Any]) -> list[str]:
    """Validation issues, from load_draft and the geometry report."""
    cl = script("compile_layout.py")
    tmp = _tmp("check")
    tmp.write_text(json.dumps(draft_px(draft), ensure_ascii=False),
                   encoding="utf-8")
    try:
        normalized = cl.load_draft(tmp)
    except ValueError as e:
        return [str(e)]
    finally:
        tmp.unlink(missing_ok=True)
    report = cl.build_report(normalized, "layout")
    return [
        line.strip()[2:]
        for line in report.splitlines()
        if line.strip().startswith("! ")
    ]


def negative(style: str, age: str = "adult") -> str:
    bn = script("build_negative.py")
    texture = bn.TEXTURE_SETS.get(style, bn.TEXTURE_PAINTERLY)
    age_body = bn.AGE_SETS.get(age, bn.AGE_ADULT)
    return "\n".join([
        bn.wrap("texture_and_style_neg", texture),
        bn.wrap("age_and_body_neg", age_body),
        bn.wrap("universal_anatomy_neg", bn.ANATOMY),
    ])


def negative_style(project: dict[str, Any]) -> str:
    return "clean" if str(project.get("art_style", "")).startswith("fkey_clean") else "painterly"


# --------------------------------------------------------------------- temp
def _tmp(tag: str) -> Path:
    import os
    import tempfile

    fd, name = tempfile.mkstemp(prefix=f"cm-{tag}-", suffix=".json")
    os.close(fd)
    return Path(name)
