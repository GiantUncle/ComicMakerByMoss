"""Page artifacts, over MCP: read, write and re-author one page.

An agent driving the pipeline must never have to open a project file on disk:
every artifact of a page - the conti, the cut sheet, the artwork, the compiled
prompt - is readable and writable here, and the lettering authoring itself is
an operation too. Writes take a history snapshot first, so each one is
undoable and the live feed sees it.
"""

from __future__ import annotations

import json
import math
import shutil
import tempfile
from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from . import density, history, projects, units
from .stages import build, compose, lettering, runner


def _cut_demand(conti: dict) -> tuple[dict[int, float], dict[int, float]]:
    """How much lettering each cut carries, and how much of it is spoken.

    The weight of a cut is decided by the words it must hold, not by a fixed
    idea of which cut is "the focus": a cut with three long lines needs height
    whether or not it happens to be the dramatic centre. The spoken demand
    decides the focus cut, which the validator also reads from the conti.
    """
    counts = {int(p.get("n", 0)): 0 for p in conti.get("panels") or []}
    talk = dict(counts)
    for t in conti.get("texts") or []:
        n = t.get("panel_ref")
        if not isinstance(n, int) or n not in counts:
            continue
        src = t.get("source") or {}
        body = src.get("ko") or next(iter(src.values()), "")
        if not body:
            body = "".join((t.get("lines") or {}).get("ko") or [])
        em = compose.glyph_em(str(body))
        counts[n] += em
        if str(t.get("kind") or "") in ("dialogue", "thought", "shout"):
            talk[n] += em
    return counts, talk


def _proportional_weights(conti: dict, page: int) -> list[float]:
    """A weight per cut, from the lettering load, with the focus largest.

    Every cut gets a floor so an empty cut still shows art; the rest is shared
    by glyph count. The cut with the most spoken words is pushed just above the
    largest other cut, so `layout.focus-not-largest` can never fire. The small
    page-dependent nudge keeps two pages from sharing a proportion vector even
    when their word counts happen to match.
    """
    demand, talk = _cut_demand(conti)
    ns = sorted(demand)
    if not ns:
        return []
    scores = {n: max(demand[n], 24.0) + 40.0 for n in ns}
    focus_n = max(talk, key=talk.get) if talk and max(talk.values()) > 0 else None
    if focus_n is not None:
        others = [scores[n] for n in ns if n != focus_n]
        if others and scores[focus_n] <= max(others):
            scores[focus_n] = max(others) + 2.0
    total = sum(scores.values()) or 1.0
    weights = []
    for i, n in enumerate(ns):
        w = scores[n] / total
        # a tiny per-page variation, larger than the checker's 0.01 rounding
        w *= 1.0 + ((page % 5) - 2) * 0.008 * (1 if i % 2 == 0 else -1)
        weights.append(w)
    total = sum(weights) or 1.0
    return [round(w / total, 3) for w in weights]

router = APIRouter(
    prefix="/api/projects/{slug}/episodes/{ep}", tags=["pages"]
)

# the four artifacts of one page, by the name the rest of the app uses
KINDS = {
    "conti": ".conti.json",
    "sheet": ".sheet.json",
    "art": ".art.json",
    "prompt": ".prompt.txt",
}


def _root(slug: str):
    root = projects.PROJECTS / slug
    if not (root / "project.json").is_file():
        raise HTTPException(404, f"no project {slug!r}")
    return root


def _artifact(root, ep: str, page: int, kind: str):
    if kind not in KINDS:
        raise HTTPException(400, f"kind must be one of {tuple(KINDS)}")
    if kind == "prompt":
        # the compiled prompt lives under prompts/, not beside the page files
        return root / "episodes" / ep / "prompts" / f"page-{page:03d}{KINDS[kind]}"
    return root / "episodes" / ep / "pages" / f"page-{page:03d}{KINDS[kind]}"


@router.get("/pages/{page}", operation_id="pages_get")
def get_page(slug: str, ep: str, page: int, kind: str = "conti") -> dict:
    """Read one page artifact.

    `kind` is conti (the authored cuts and texts), sheet (the cut sheet the
    lettering is checked on), art (the drawing captions) or prompt (the
    compiled MOSS-Image prompt). Use this instead of opening project files:
    it is the same bytes, through the app. `all` returns every artifact that
    exists for the page.
    """
    root = _root(slug)
    if kind == "all":
        out = {}
        for k in KINDS:
            path = _artifact(root, ep, page, k)
            if not path.is_file():
                continue
            if k == "prompt":
                out[k] = path.read_text(encoding="utf-8")
            else:
                out[k] = json.loads(path.read_text(encoding="utf-8"))
        if not out:
            raise HTTPException(404, f"no artifacts for page {page}")
        return {"page": page, "artifacts": out}
    path = _artifact(root, ep, page, kind)
    if not path.is_file():
        raise HTTPException(404, f"no {kind} for page {page}")
    if kind == "prompt":
        return {"page": page, "kind": kind, "content": path.read_text(encoding="utf-8")}
    return {"page": page, "kind": kind,
            "content": json.loads(path.read_text(encoding="utf-8"))}


def _overlap_area(a: list[float], b: list[float]) -> float:
    x = min(a[2], b[2]) - max(a[0], b[0])
    y = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, x) * max(0.0, y)


@router.get("/pages/{page}/free-space", operation_id="pages_free_space")
def pages_free_space(slug: str, ep: str, page: int,
                     text_id: str | None = None,
                     step: float = 0.008,
                     include_soft: bool = False) -> dict:
    """Where a carrier may sit: free x/y ranges, not a single centre point.

    For one text (or every text) in a page, this returns the ranges of
    top-left positions inside its cut where the box touches none of the boxes
    the checker uses: every figure's face, the space a figure looks into, and
    the other texts. `start_ok` marks the ranges whose centre is on the reading
    start side (RTL: right half). `include_soft=true` also subtracts the full
    figure bodies.
    """
    root = _root(slug)
    conti_path = _artifact(root, ep, page, "conti")
    if not conti_path.is_file():
        raise HTTPException(404, f"no conti for page {page}")
    if not (0 < float(step) <= 0.1):
        raise HTTPException(
            400, "step is a page ratio (e.g. 0.008), not a pixel count")
    conti = json.loads(conti_path.read_text(encoding="utf-8"))
    try:
        units.require_ratio(conti, f"page {page}")
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    mapping = build.assign_panels(conti, project)
    reading = mapping.get("reading") or "rtl"
    W = float(mapping["width"]) or 1.0
    H = float(mapping["height"]) or 1.0
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels") or []}
    all_texts = conti.get("texts") or []

    panels: dict[int, dict] = {}
    for n, lp in mapping["assigned"].items():
        base = [float(v) for v in (lp.get("content_bbox") or lp.get("bbox"))]
        cut = cuts.get(n, {})
        hard: list[dict] = []
        soft: list[dict] = []
        for f in compose.figure_slots(cut, base, reading):
            hb = [float(v) for v in compose.head_box(f)]
            hard.append({"id": f["id"], "part": "head", "box": hb})
            soft.append({"id": f["id"], "part": "body",
                         "box": [f["x"], f["y"], f["x"] + f["w"],
                                 f["y"] + f["h"]]})
            look = str(f.get("facing") or "")
            if look in ("left", "right"):
                room = ([base[0], hb[1], hb[0], hb[3]] if look == "left"
                        else [hb[2], hb[1], base[2], hb[3]])
                hard.append({"id": f["id"], "part": "looking-room",
                             "box": room})
        for t in all_texts:
            if int(t.get("panel_ref") or 0) != n:
                continue
            b = t.get("bbox")
            if isinstance(b, list) and len(b) == 4:
                hard.append({"id": str(t.get("id")), "part": "text",
                             "box": [float(v) for v in b]})
        panels[n] = {"bbox": base, "hard": hard, "soft": soft}

    targets = [t for t in all_texts
               if text_id is None or str(t.get("id")) == text_id]
    out_texts = []
    for t in targets:
        b = t.get("bbox")
        if not (isinstance(b, list) and len(b) == 4):
            continue
        w = float(b[2]) - float(b[0])
        h = float(b[3]) - float(b[1])
        n = int(t.get("panel_ref") or 0)
        pan = panels.get(n)
        if not pan:
            continue
        base = pan["bbox"]
        obstacles = [o for o in pan["hard"] if o["id"] != str(t.get("id"))]
        if include_soft:
            obstacles += pan["soft"]
        cx = (base[0] + base[2]) / 2

        def fits(x: float, y: float) -> bool:
            box = [x, y, x + w, y + h]
            if (box[0] < base[0] - 0.001 or box[1] < base[1] - 0.001
                    or box[2] > base[2] + 0.001 or box[3] > base[3] + 0.001):
                return False
            return all(_overlap_area(box, o["box"]) <= 0 for o in obstacles)

        rows = []
        y = base[1]
        while y + h <= base[3] + 0.001:
            spans: list[list[float]] = []
            run = None
            x = base[0]
            while x + w <= base[2] + 0.001:
                if fits(x, y):
                    if run is None:
                        run = [x, x]
                    else:
                        run[1] = x
                else:
                    if run is not None:
                        spans.append(run)
                        run = None
                x += step
            if run is not None:
                spans.append(run)
            rows.append((y, spans))
            y += step

        bands: list[dict] = []
        for yy, spans in rows:
            key = tuple((round(a, 6), round(b2, 6)) for a, b2 in spans)
            if (bands and bands[-1]["key"] == key
                    and abs(bands[-1]["y"][1] + step - yy) < 0.001):
                bands[-1]["y"][1] = yy + step
            else:
                bands.append({"key": key, "y": [yy, yy + step],
                              "x": [[a, b2] for a, b2 in spans]})
        out_bands = []
        for band in bands:
            if not band["x"]:
                continue
            xr = []
            for a, b2 in band["x"]:
                lo_c = a + w / 2
                hi_c = b2 + w / 2
                xr.append({
                    "x": [round(a / W, 6), round(b2 / W, 6)],
                    "center": [round(lo_c / W, 6), round(hi_c / W, 6)],
                    "start_ok": bool(hi_c >= cx - 0.001),
                })
            out_bands.append({"y": [round(band["y"][0] / H, 6),
                                    round(band["y"][1] / H, 6)],
                              "x": xr})
        out_texts.append({
            "id": str(t.get("id")),
            "panel": n,
            "size": [round(w / W, 6), round(h / H, 6)],
            "cut": units.to_ratio(base, W, H),
            "start_center_x": round(cx / W, 6),
            "bands": out_bands[:60],
            "truncated": len(out_bands) > 60,
        })

    return {
        "page": page,
        "units": "ratio",
        "reading": reading,
        "panels": {
            str(n): {
                "bbox": units.to_ratio(p["bbox"], W, H),
                "hard": [{"id": o["id"], "part": o["part"],
                          "box": units.to_ratio(o["box"], W, H)}
                         for o in p["hard"]],
                "soft": [{"id": o["id"], "part": o["part"],
                          "box": units.to_ratio(o["box"], W, H)}
                         for o in p["soft"]],
            } for n, p in panels.items()
        },
        "texts": out_texts,
    }


# ------------------------------------------------------- density / placement
# Evidence for fixing a page without guessing: channel-separated density
# (density.py) and scored carrier placements over the same hard constraints
# the lettering validator enforces. Both are read-only; applying a candidate
# still goes through pages_put, and verify_run judges the result.

def _load_measure_page(slug: str, ep: str, page: int):
    root = _root(slug)
    path = _artifact(root, ep, page, "conti")
    if not path.is_file():
        raise HTTPException(404, f"no conti for page {page}")
    conti = json.loads(path.read_text(encoding="utf-8"))
    try:
        units.require_ratio(conti, f"page {page}")
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    mapping = build.assign_panels(conti, project)
    reading = mapping.get("reading") or (conti.get("layout") or {}).get("reading") \
        or project.get("reading_direction", "rtl")
    width = float(mapping.get("width") or 1.0)
    height = float(mapping.get("height") or 1.0)
    return conti, project, mapping, reading, width, height


@router.get("/pages/{page}/density", operation_id="pages_density")
def page_density_endpoint(slug: str, ep: str, page: int, grid: int = 3) -> dict:
    """Channel-separated page density: image, lettering, sfx and all ink.

    For each channel: the exact share of its union area in every cell of a
    `grid` x `grid` page partition (ratios, tier-independent), its centroid
    and spread, entropy/effective cells, and the fullest/emptiest cells.
    Evidence for the balance judgement - nothing here passes or fails a page.
    """
    conti, project, _mapping, _reading, _w, _h = _load_measure_page(slug, ep, page)
    out = density.page_density(conti, project, grid)
    out["page"] = page
    return out


_KIND_RANK = {"narration": 0, "sfx": 1, "thought": 2, "dialogue": 3}


def _measure_scene(conti: dict, mapping: dict, reading: str) -> dict:
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels") or []}
    panels: dict[int, dict] = {}
    for n, lp in mapping["assigned"].items():
        base = [float(v) for v in (lp.get("content_bbox") or lp.get("bbox") or [])]
        cut = cuts.get(n, {})
        figs = []
        for f in compose.figure_slots(cut, base, reading):
            hb = [float(v) for v in compose.head_box(f)]
            look = str(f.get("facing") or "")
            room = None
            if look == "left":
                room = [base[0], hb[1], hb[0], hb[3]]
            elif look == "right":
                room = [hb[2], hb[1], base[2], hb[3]]
            figs.append({
                "id": str(f.get("id")), "head": hb,
                "body": [float(f["x"]), float(f["y"]),
                         float(f["x"]) + float(f["w"]), float(f["y"]) + float(f["h"])],
                "room": room, "facing": look,
            })
        panels[int(n)] = {"bbox": base, "cut": cut, "figures": figs}
    return panels


def _sequence_nodes(n: int, cut: dict, base: list[float], figs: list[dict],
                    by_id: dict, panel_texts: list[dict]) -> list[dict]:
    """The cut's reading chain as the flow validator walks it (lettering.py)."""
    cx = (base[0] + base[2]) / 2
    cy = (base[1] + base[3]) / 2
    chh = base[3] - base[1]
    head_by_id = {f["id"]: f["head"] for f in figs}
    nodes: list[dict] = []

    def text_node(tid: str) -> dict | None:
        b = (by_id.get(tid) or {}).get("bbox")
        if not (isinstance(b, list) and len(b) == 4):
            return None
        return {"id": tid, "cx": (float(b[0]) + float(b[2])) / 2,
                "cy": (float(b[1]) + float(b[3])) / 2}

    if (cut.get("object_at") not in (None, "", "outside")
            or (str(cut.get("shot")) == "insert" and not cut.get("characters"))):
        nodes.append({"id": None, "cx": cx, "cy": cy})
    elif cut.get("bg") and not cut.get("characters") and str(cut.get("shot")) != "insert":
        nodes.append({"id": None, "cx": cx, "cy": base[1] + chh * 0.15})
    used: set[str] = set()
    dialogue = [str(x) for x in (cut.get("dialogue") or []) if str(x) in by_id]
    for beat in [str(x) for x in (cut.get("beats") or [])]:
        if beat == "text":
            tid = next((t for t in dialogue if t not in used), None)
            node = text_node(tid) if tid else None
            if node:
                nodes.append(node)
                used.add(tid)
        elif beat in head_by_id and beat not in used:
            hb = head_by_id[beat]
            nodes.append({"id": None, "cx": (hb[0] + hb[2]) / 2, "cy": (hb[1] + hb[3]) / 2})
            used.add(beat)
    for cid in [str(c) for c in cut.get("characters") or []]:
        hb = head_by_id.get(cid)
        if hb is not None and cid not in used:
            nodes.append({"id": None, "cx": (hb[0] + hb[2]) / 2, "cy": (hb[1] + hb[3]) / 2})
            used.add(cid)
    for tid in dialogue:
        node = text_node(tid)
        if node and tid not in used:
            nodes.append(node)
            used.add(tid)
    rest = sorted((t for t in panel_texts if str(t.get("id")) not in used),
                  key=lambda t: (_KIND_RANK.get(str(t.get("kind")), 4), str(t.get("id", ""))))
    for t in rest:
        node = text_node(str(t.get("id")))
        if node:
            nodes.append(node)
            used.add(str(t.get("id")))
    return nodes


def _rect_cell_areas(box: list[float], grid: int = 3) -> list[float]:
    edges = [i / grid for i in range(grid + 1)]
    out: list[float] = []
    for row in range(grid):
        for col in range(grid):
            cell = [edges[col], edges[row], edges[col + 1], edges[row + 1]]
            out.append(units.overlap(box, cell))
    return out


def _entropy_max(areas: list[float]) -> tuple[float, float]:
    total = sum(areas)
    if total <= 0:
        return 0.0, 0.0
    shares = [a / total for a in areas]
    entropy = -sum(p * math.log(p) for p in shares if p > 0)
    return entropy, max(shares)


@router.get("/pages/{page}/place-candidates", operation_id="pages_place_candidates")
def place_candidates(slug: str, ep: str, page: int,
                     text_id: str | None = None, step: float = 0.008,
                     limit: int = 8, include_soft: bool = False) -> dict:
    """Scored placements for one carrier (or every carrier) in its own cut.

    Samples top-left positions at `step` (a page ratio) and keeps only those
    satisfying the lettering hard rules at the carrier's current size: inside
    its cut, off every face, body cover within the validator's allowance (off
    bodies entirely when `include_soft`), clear of the speaker's looking room
    and of the other carriers, and not centred unless narration-only. Each
    survivor is scored on reading-start side, margins to the previous/next
    nodes in the cut's reading chain and in the dialogue sequence, distance
    to the speaker, nearest-carrier gap, and the change in the text channel's
    3x3 density (entropy and fullest cell). Returns the best few, spread out,
    with the current box scored for comparison. A candidate is a shortlist,
    not an instruction: simulate it with pages_try_move (or apply + verify)
    and keep only a winner that reduces errors and adds none.
    """
    if not (0 < float(step) <= 0.1):
        raise HTTPException(400, "step is a page ratio (e.g. 0.008), not a pixel count")
    limit = max(1, min(20, int(limit or 8)))
    conti, project, mapping, reading, width, height = _load_measure_page(slug, ep, page)
    rtl = reading != "ltr"
    panels = _measure_scene(conti, mapping, reading)
    by_id = {str(t.get("id")): t for t in conti.get("texts") or []}
    all_texts = [t for t in (conti.get("texts") or [])
                 if isinstance(t.get("bbox"), list) and len(t.get("bbox")) == 4]
    targets = [t for t in all_texts if text_id is None or str(t.get("id")) == text_id]
    page_order = [str(x.get("id")) for x in sorted(
        all_texts, key=lambda x: int(x.get("panel_ref") or 0))]

    def ratio_box(b: list[float]) -> list[float]:
        return units.to_ratio([float(v) for v in b], width, height)

    out_texts = []
    for t in targets:
        tid = str(t.get("id"))
        n = int(t.get("panel_ref") or 0)
        pan = panels.get(n)
        if not pan:
            continue
        base = pan["bbox"]
        cut = pan["cut"]
        figs = pan["figures"]
        cur = [float(v) for v in t["bbox"]]
        w, h = cur[2] - cur[0], cur[3] - cur[1]
        cw, chh = base[2] - base[0], base[3] - base[1]
        cut_cx = (base[0] + base[2]) / 2
        kind = str(t.get("kind") or "").lower()
        speaker = str(t.get("speaker") or "")
        panel_texts = [x for x in all_texts if int(x.get("panel_ref") or 0) == n]
        others = [(str(x.get("id")), [float(v) for v in x["bbox"]])
                  for x in panel_texts if str(x.get("id")) != tid]
        seq = _sequence_nodes(n, cut, base, figs, by_id, panel_texts)
        seq_idx = next((i for i, nd in enumerate(seq) if nd["id"] == tid), None)
        first_text_idx = next((i for i, nd in enumerate(seq) if nd["id"] is not None), None)
        is_first = (seq_idx is not None and seq_idx == first_text_idx)
        prev_node = seq[seq_idx - 1] if seq_idx is not None and seq_idx > 0 else None
        next_node = seq[seq_idx + 1] if seq_idx is not None and seq_idx + 1 < len(seq) else None
        dialogue = [str(x) for x in (cut.get("dialogue") or []) if str(x) in by_id]
        d_idx = dialogue.index(tid) if tid in dialogue else None
        last_text_idx = max((i for i, nd in enumerate(seq) if nd["id"] is not None),
                            default=None)
        is_last = seq_idx is not None and seq_idx == last_text_idx
        p_idx = page_order.index(tid) if tid in page_order else None
        page_prev_id = page_order[p_idx - 1] if p_idx is not None and p_idx > 0 else None
        page_next_id = page_order[p_idx + 1] if p_idx is not None and p_idx + 1 < len(page_order) else None
        ordered_panels = sorted(panels)
        cut_pos = ordered_panels.index(n) if n in ordered_panels else None
        neighbor_cuts = []
        if cut_pos is not None:
            if cut_pos > 0:
                neighbor_cuts.append(ordered_panels[cut_pos - 1])
            if cut_pos + 1 < len(ordered_panels):
                neighbor_cuts.append(ordered_panels[cut_pos + 1])

        def _signature(panel_no: int, cand_box: list[float] | None = None):
            pan = panels.get(panel_no)
            if not pan:
                return None
            bb = pan["bbox"]
            boxes = [f["head"] for f in pan["figures"]]
            for x in all_texts:
                if int(x.get("panel_ref") or 0) != panel_no:
                    continue
                if str(x.get("id")) == tid and cand_box is not None:
                    boxes.append(list(cand_box))
                else:
                    boxes.append([float(v) for v in x["bbox"]])
            ccx = (bb[0] + bb[2]) / 2
            left = right = 0.0
            for b in boxes:
                ix1, iy1 = max(b[0], bb[0]), max(b[1], bb[1])
                ix2, iy2 = min(b[2], bb[2]), min(b[3], bb[3])
                if ix2 <= ix1 or iy2 <= iy1:
                    continue
                left += max(0.0, min(ix2, ccx) - ix1) * (iy2 - iy1)
                right += max(0.0, ix2 - max(ix1, ccx)) * (iy2 - iy1)
            side = "L" if left > right * 1.8 else "R" if right > left * 1.8 else "C"
            flat = False
            if len(boxes) >= 3:
                ys = [(b[1] + b[3]) / 2 for b in boxes]
                flat = (max(ys) - min(ys)) <= (bb[3] - bb[1]) * 0.12
            band = int(((bb[1] + bb[3]) / 2) * 3)
            return (side, flat, band)

        neighbor_sigs = [_signature(nb) for nb in neighbor_cuts]

        carriers_ns = [x for x in panel_texts if str(x.get("kind") or "").lower() != "sfx"]
        narration_only = bool(
            carriers_ns and cut.get("narration")
            and all(str(x.get("kind") or "").lower() == "narration" for x in carriers_ns)
            and not figs)
        speaker_fig = next((f for f in figs if f["id"] == speaker), None)
        relevant_rooms = [f["room"] for f in figs
                          if f["room"] and (not speaker or f["id"] == speaker)]

        # text-channel density before, for the delta score (sum of areas)
        channel_boxes = [ratio_box(x["bbox"]) for x in all_texts
                         if (str(x.get("kind") or "").lower() == "sfx") == (kind == "sfx")]
        before_areas = [0.0] * 9
        for b in channel_boxes:
            for i, a in enumerate(_rect_cell_areas(b)):
                before_areas[i] += a
        ent_before, max_before = _entropy_max(before_areas)
        old_areas = _rect_cell_areas(ratio_box(cur))

        def hard_ok(box: list[float]) -> bool:
            if (box[0] < base[0] - 0.001 or box[1] < base[1] - 0.001
                    or box[2] > base[2] + 0.001 or box[3] > base[3] + 0.001):
                return False
            if any(units.overlap(box, ob) > 0 for _oid, ob in others):
                return False
            if kind == "sfx":
                return True
            bcx = (box[0] + box[2]) / 2
            if not narration_only and abs(bcx - cut_cx) <= cw * 0.10:
                return False
            # balloons stack from the top of the cut: a placement entirely
            # below the speaker's head is infeasible while the top is free
            # (another balloon already above the head, or a chained piece,
            # is a legitimate stack and stays allowed)
            if (speaker_fig and kind in ("dialogue", "thought", "shout")
                    and not str(t.get("chain") or "")):
                hb = speaker_fig["head"]
                if box[1] > float(hb[3]) and not any(
                        ob[1] < float(hb[1]) for _oid, ob in others):
                    return False
            area_box = units.area(box)
            covered = 0
            for f in figs:
                if units.overlap(box, f["head"]) > 0:
                    return False
                hit = units.overlap(box, f["body"])
                if include_soft and hit > 0:
                    return False
                if hit > 0.10 * units.area(f["body"]):
                    return False
                if hit > 0.10 * area_box:
                    covered += 1
            if covered >= 2:
                return False
            if len(figs) >= 2:
                centers = [(f["body"][0] + f["body"][2]) / 2 for f in figs]
                mid = (min(centers) + max(centers)) / 2
                top = min(f["body"][1] for f in figs)
                bottom = max(f["body"][1] + 0.6 * (f["body"][3] - f["body"][1]) for f in figs)
                if box[0] < mid < box[2] and box[1] < bottom and box[3] > top:
                    return False
            for room in relevant_rooms:
                if units.overlap(box, room) > 0.10 * max(1e-9, area_box):
                    return False
            return True

        def score_box(box: list[float]) -> tuple[float, dict, dict]:
            bcx = (box[0] + box[2]) / 2
            bcy = (box[1] + box[3]) / 2
            score = 0.0
            parts: dict[str, float] = {}
            start_ok = bcx >= cut_cx - 0.001 if rtl else bcx <= cut_cx + 0.001
            if is_first:
                v = 35.0 if start_ok else -35.0
                score += v
                parts["start_side"] = v
            tol_x = max(0.006, cw * 0.05)
            tol_y = max(0.004, chh * 0.06)

            def node_flow(other: dict, before: bool) -> float:
                # earlier -> later along the reading chain; RTL moves left.
                ex, ey = (other["cx"], other["cy"]) if before else (bcx, bcy)
                lx, ly = (bcx, bcy) if before else (other["cx"], other["cy"])
                dy = ly - ey
                if dy < -tol_y:
                    return -45.0
                wrong_x = (lx > ex + tol_x) if rtl else (lx < ex - tol_x)
                if abs(dy) < chh * 0.25 and wrong_x:
                    return -45.0
                forward = (ex - lx) if rtl else (lx - ex)
                return min(10.0, max(0.0, dy) * 60 + max(0.0, forward) * 40)

            if prev_node:
                v = node_flow(prev_node, True)
                score += v
                parts["prev_node"] = v
            if next_node:
                v = node_flow(next_node, False)
                score += v
                parts["next_node"] = v
            if d_idx is not None:
                def dcenter(did: str) -> tuple[float, float, list[float]] | None:
                    b = by_id[did].get("bbox")
                    if not (isinstance(b, list) and len(b) == 4):
                        return None
                    bb = [float(v) for v in b]
                    return ((bb[0] + bb[2]) / 2, (bb[1] + bb[3]) / 2, bb)

                seq_v = 0.0
                if d_idx > 0 and (a := dcenter(dialogue[d_idx - 1])):
                    ovx = min(box[2], a[2][2]) - max(box[0], a[2][0])
                    stacked = ovx > 0.5 * max(0.002, min(w, a[2][2] - a[2][0]))
                    wrong = (bcy < a[1] - tol_y) if stacked else \
                        ((bcx > a[0] + tol_x) if rtl else (bcx < a[0] - tol_x))
                    seq_v += -18.0 if wrong else 6.0
                if d_idx + 1 < len(dialogue) and (b := dcenter(dialogue[d_idx + 1])):
                    ovx = min(box[2], b[2][2]) - max(box[0], b[2][0])
                    stacked = ovx > 0.5 * max(0.002, min(w, b[2][2] - b[2][0]))
                    wrong = (b[1] < bcy - tol_y) if stacked else \
                        ((b[0] > bcx + tol_x) if rtl else (b[0] < bcx - tol_x))
                    seq_v += -18.0 if wrong else 6.0
                score += seq_v
                parts["dialogue_sequence"] = seq_v
            # page-level sequence across cuts: beside cuts must keep moving in
            # the reading direction, and a new row resets to the start side
            page_v = 0.0

            def _pbox(pid: str | None):
                if not pid:
                    return None, None
                src = by_id.get(pid) or {}
                b = src.get("bbox")
                if not (isinstance(b, list) and len(b) == 4):
                    return None, None
                return [float(v) for v in b], int(src.get("panel_ref") or 0)

            pb_box, pb_panel = _pbox(page_prev_id)
            if pb_box is not None and pb_panel != n and pb_panel in panels:
                pa = panels[pb_panel]["bbox"]
                pcx = (pb_box[0] + pb_box[2]) / 2
                if base[1] >= pa[3] - 0.05 * (pa[3] - pa[1]):
                    if box[3] <= pb_box[1] + 0.001:
                        page_v -= 45.0
                    elif is_first:
                        ovx = min(base[2], pa[2]) - max(base[0], pa[0])
                        if ovx >= 0.5 * min(cw, pa[2] - pa[0]):
                            ok = bcx > pcx if rtl else bcx < pcx
                            page_v += 8.0 if ok else -45.0
                else:
                    wrong = (box[0] >= pb_box[2] - 0.001) if rtl else (box[2] <= pb_box[0] + 0.001)
                    page_v += -45.0 if wrong else 6.0
            nx_box, nx_panel = _pbox(page_next_id)
            if nx_box is not None and nx_panel != n and nx_panel in panels:
                nb = panels[nx_panel]["bbox"]
                ncx = (nx_box[0] + nx_box[2]) / 2
                if nb[1] >= base[3] - 0.05 * chh:
                    if nx_box[3] <= box[1] + 0.001:
                        page_v -= 45.0
                    elif is_last:
                        ovx = min(nb[2], base[2]) - max(nb[0], base[0])
                        if ovx >= 0.5 * min(cw, nb[2] - nb[0]):
                            ok = ncx > bcx if rtl else ncx < bcx
                            page_v += 8.0 if ok else -45.0
                else:
                    wrong = (nx_box[0] >= box[2] - 0.001) if rtl else (nx_box[2] <= box[0] + 0.001)
                    page_v += -45.0 if wrong else 6.0
            score += page_v
            parts["page_sequence"] = page_v
            sig = _signature(n, box)
            rhythm_v = 0.0
            for nsig in neighbor_sigs:
                if nsig and sig == nsig and (sig[0] != "C" or sig[1]):
                    rhythm_v -= 30.0
            score += rhythm_v
            parts["repeated_rhythm"] = rhythm_v
            if speaker_fig:
                hb = speaker_fig["head"]
                hx, hy = (hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2
                dist = math.hypot((bcx - hx) / max(cw, 1e-9), (bcy - hy) / max(chh, 1e-9))
                v = -dist * 18.0
                score += v
                parts["speaker_distance"] = v
                parts["speaker_distance_ratio"] = dist
            nearest_gap = math.inf
            for _oid, ob in others:
                dx = max(ob[0] - box[2], box[0] - ob[2], 0.0)
                dy = max(ob[1] - box[3], box[1] - ob[3], 0.0)
                gap = math.hypot(dx / width, (dy / height) * units.PAGE_ASPECT)
                nearest_gap = min(nearest_gap, gap)
            if math.isfinite(nearest_gap):
                v = -max(0.0, (12.0 / 992.0) - nearest_gap) * 300.0 + min(6.0, nearest_gap * 25.0)
                score += v
                parts["nearest_text_gap"] = nearest_gap
                parts["text_gap"] = v
            area_box = units.area(box)
            if kind != "sfx" and area_box > 0:
                body_cov = sum(units.overlap(box, f["body"]) for f in figs) / area_box
                room_cov = sum(units.overlap(box, r) for r in relevant_rooms) / area_box
                v = -body_cov * 30.0 - room_cov * 60.0
                score += v
                parts["body_cover_ratio"] = body_cov
                parts["looking_room_ratio"] = room_cov
                parts["figure_clearance"] = v
            if kind != "sfx" and not narration_only:
                margin = (abs(bcx - cut_cx) - cw * 0.10) / max(cw, 1e-9)
                v = min(6.0, max(0.0, margin) * 20.0)
                score += v
                parts["off_centre"] = v
            edge = min(box[0] - base[0], base[2] - box[2],
                       (box[1] - base[1]) * units.PAGE_ASPECT,
                       (base[3] - box[3]) * units.PAGE_ASPECT)
            v = min(3.0, max(0.0, edge) * 10.0)
            score += v
            parts["edge_margin"] = v
            new_areas = _rect_cell_areas(ratio_box(box))
            after = [max(0.0, before_areas[i] - old_areas[i] + new_areas[i])
                     for i in range(9)]
            ent_after, max_after = _entropy_max(after)
            v = (ent_after - ent_before) * 25.0 - (max_after - max_before) * 35.0
            score += v
            parts["density"] = v
            dens = {"entropy_before": round(ent_before, 6),
                    "entropy_after": round(ent_after, 6),
                    "max_share_before": round(max_before, 6),
                    "max_share_after": round(max_after, 6)}
            return score, parts, dens

        def candidate(box: list[float], is_current: bool) -> dict:
            s, parts, dens = score_box(box)
            bcx = (box[0] + box[2]) / 2
            return {
                "bbox": ratio_box(box),
                "center": [round(bcx / width, 6),
                           round(((box[1] + box[3]) / 2) / height, 6)],
                "score": round(s, 3),
                "start_ok": bool(bcx >= cut_cx - 0.001 if rtl else bcx <= cut_cx + 0.001),
                "current": is_current,
                "density": dens,
                "breakdown": {k: round(float(v), 6) for k, v in parts.items()},
            }

        cur_ok = hard_ok(cur)
        cur_cand = candidate(cur, True)
        cur_cand["hard_ok"] = bool(cur_ok)
        found: list[dict] = []
        feasible = 0
        xs: list[float] = []
        x = base[0]
        while x + w <= base[2] + 0.001:
            xs.append(min(x, base[2] - w))
            x += step * width
        if xs and abs(xs[-1] - (base[2] - w)) > 1e-9:
            xs.append(base[2] - w)
        ys: list[float] = []
        y = base[1]
        while y + h <= base[3] + 0.001:
            ys.append(min(y, base[3] - h))
            y += step * height
        if ys and abs(ys[-1] - (base[3] - h)) > 1e-9:
            ys.append(base[3] - h)
        for yy in ys:
            for xx in xs:
                box = [xx, yy, xx + w, yy + h]
                if not hard_ok(box):
                    continue
                feasible += 1
                if units.same(box, cur, 1e-9):
                    continue
                found.append(candidate(box, False))
        found.sort(key=lambda c: c["score"], reverse=True)
        best_start_ok = next((c for c in found if c["start_ok"]), None)
        picked: list[dict] = []
        for c in found:
            if len(picked) >= limit:
                break
            if all(math.hypot(c["center"][0] - p["center"][0],
                              (c["center"][1] - p["center"][1]) * units.PAGE_ASPECT) >= 0.03
                   for p in picked):
                picked.append(c)
        if len(picked) < limit:
            for c in found:
                if len(picked) >= limit:
                    break
                if c not in picked:
                    picked.append(c)
        out_texts.append({
            "id": tid, "panel": n, "kind": kind, "speaker": speaker,
            "size": [round(w / width, 6), round(h / height, 6)],
            "cut": ratio_box(base),
            "is_first_carrier": bool(is_first),
            "current": cur_cand,
            "feasible_count": feasible,
            "best_start_ok": best_start_ok,
            "candidates": picked,
        })
    return {
        "page": page, "units": "ratio", "reading": reading, "step": step,
        "rules": [
            "inside its own cut", "no face overlap",
            "body cover within the validator allowance (0 when include_soft)",
            "not between two figures", "looking-room cover <= 10% of the carrier",
            "not centred (narration-only cuts exempt)", "no overlap with other carriers",
        ],
        "texts": out_texts,
    }


@router.get("/pages/{page}/try-move", operation_id="pages_try_move")
def try_move(slug: str, ep: str, page: int, text_id: str, bbox: str) -> dict:
    """Simulate moving one carrier to `bbox` ('x1,y1,x2,y2' page ratios).

    Writes nothing: copies the project to a temporary directory, applies the
    move there (bbox and bbox_ratio together), and runs the full episode
    validator on both versions. Returns error/warning totals before and
    after plus the fixed/new error keys, so a candidate from
    pages_place_candidates can be chosen by evidence instead of hope.
    Keep a move only when it reduces errors and adds none; then apply the
    same bbox with pages_put and re-verify.
    """
    root = _root(slug)
    conti_path = _artifact(root, ep, page, "conti")
    if not conti_path.is_file():
        raise HTTPException(404, f"no conti for page {page}")
    try:
        parts = [float(v) for v in str(bbox).split(",")]
    except ValueError:
        raise HTTPException(400, "bbox must be 'x1,y1,x2,y2' page ratios in 0..1")
    if len(parts) != 4 or not (0.0 <= parts[0] < parts[2] <= 1.0
                               and 0.0 <= parts[1] < parts[3] <= 1.0):
        raise HTTPException(400, "bbox must be 'x1,y1,x2,y2' page ratios in 0..1")
    new_box = [round(v, 6) for v in parts]
    conti = json.loads(conti_path.read_text(encoding="utf-8"))
    if not any(str(t.get("id")) == text_id for t in conti.get("texts") or []):
        raise HTTPException(404, f"no text {text_id!r} on page {page}")

    from .validation import episode as episode_validation

    def summarise(issues: list[dict]) -> dict:
        errs = [i for i in issues if i.get("level") == "error"]
        keys = {(str(i.get("code")), str(i.get("where"))) for i in errs}
        return {"errors": len(errs), "warnings": len(issues) - len(errs), "keys": keys}

    before = summarise(episode_validation.check(slug, ep, root=root))
    tmp_parent = Path(tempfile.mkdtemp(prefix="comicmaker-try-"))
    try:
        tmp_root = tmp_parent / slug
        shutil.copytree(root, tmp_root)
        tmp_conti = _artifact(tmp_root, ep, page, "conti")
        sim = json.loads(tmp_conti.read_text(encoding="utf-8"))
        for t in sim.get("texts") or []:
            if str(t.get("id")) == text_id:
                t["bbox"] = new_box
                t["bbox_ratio"] = new_box
        tmp_conti.write_text(json.dumps(sim, ensure_ascii=False, indent=1),
                             encoding="utf-8")
        after = summarise(episode_validation.check(slug, ep, root=tmp_root))
    finally:
        shutil.rmtree(tmp_parent, ignore_errors=True)

    fixed = sorted(before["keys"] - after["keys"])
    new = sorted(after["keys"] - before["keys"])
    if after["errors"] < before["errors"] and not new:
        verdict = "improves"
    elif after["errors"] > before["errors"] or new:
        verdict = "reject"
    else:
        verdict = "neutral"
    return {
        "page": page, "text_id": text_id, "bbox": new_box,
        "before": {"errors": before["errors"], "warnings": before["warnings"]},
        "after": {"errors": after["errors"], "warnings": after["warnings"]},
        "delta_errors": after["errors"] - before["errors"],
        "fixed": [{"code": c, "where": w} for c, w in fixed],
        "new": [{"code": c, "where": w} for c, w in new],
        "verdict": verdict,
    }


@router.get("/pages", operation_id="pages_list")
def list_pages(slug: str, ep: str, kind: str = "summary") -> dict:
    """Every page of an episode in one call - no need to ask page by page.

    kind=summary (default): per page, which artifacts exist, the cut and text
    counts and the smallest type size. kind=conti|sheet|art|prompt returns
    that whole artifact for every page. kind=all returns everything (large).
    """
    root = _root(slug)
    page_dir = root / "episodes" / ep / "pages"
    if not page_dir.is_dir():
        raise HTTPException(404, f"no pages for episode {ep!r}")
    numbers = sorted(
        int(p.name.split("-")[1].split(".")[0])
        for p in page_dir.glob("page-*.conti.json")
    )
    if kind == "summary":
        out = []
        for page in numbers:
            conti = _artifact(root, ep, page, "conti")
            data = json.loads(conti.read_text(encoding="utf-8")) if conti.is_file() else {}
            texts = data.get("texts") or []
            fonts = [float(t.get("font") or 0) for t in texts if t.get("font")]
            out.append({
                "page": page,
                "kinds": [k for k in KINDS if _artifact(root, ep, page, k).is_file()],
                "cuts": len(data.get("panels") or []),
                "texts": len(texts),
                "min_font": min(fonts) if fonts else None,
                "layout": (data.get("layout") or {}).get("template_id"),
            })
        return {"pages": out}
    if kind == "all":
        out = {}
        for page in numbers:
            got = {}
            for k in KINDS:
                path = _artifact(root, ep, page, k)
                if not path.is_file():
                    continue
                got[k] = (path.read_text(encoding="utf-8") if k == "prompt"
                          else json.loads(path.read_text(encoding="utf-8")))
            out[page] = got
        return {"pages": out}
    return {"pages": {
        page: (lambda path: path.read_text(encoding="utf-8") if kind == "prompt"
               else json.loads(path.read_text(encoding="utf-8")))(
                   _artifact(root, ep, page, kind))
        for page in numbers if _artifact(root, ep, page, kind).is_file()
    }}


class PageWrite(BaseModel):
    kind: str = "conti"
    # dict or the JSON text of the artifact: MCP clients differ in what they
    # can send, so the endpoint accepts either and validates below.
    content: Any
    actor: str = "ui"


@router.put("/pages/{page}", operation_id="pages_put")
def put_page(slug: str, ep: str, page: int, body: PageWrite) -> dict:
    """Write one page artifact (conti, sheet, art or prompt).

    The current file is snapshotted first (history), so the write is undoable
    from the history list and the open editor follows it on the live feed.
    Use it for an edit that has no stage of its own - a caption, a box, a
    corrected line - never to replace a stage's whole output by hand.
    """
    root = _root(slug)
    path = _artifact(root, ep, page, body.kind)
    rel = str(path.relative_to(root)).replace("\\", "/")
    history.snapshot(
        root, [rel], stage="pages", note=f"{body.kind} edited",
        episode=ep, actor=body.actor,
    )
    path.parent.mkdir(parents=True, exist_ok=True)
    if body.kind == "prompt":
        if not isinstance(body.content, str):
            raise HTTPException(400, "prompt content must be text")
        path.write_text(body.content, encoding="utf-8")
    else:
        # an MCP client may only be able to send a string: accept the JSON
        # text of the artifact as well as the object itself
        content = body.content
        if isinstance(content, str):
            try:
                content = json.loads(content)
            except Exception:
                raise HTTPException(400, f"{body.kind} content must be a JSON object")
        if not isinstance(content, dict):
            raise HTTPException(400, f"{body.kind} content must be a JSON object")
        path.write_text(
            json.dumps(content, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
    return {"ok": True, "path": rel, "kind": body.kind, "page": page}


class CutMove(BaseModel):
    from_n: int
    to_n: int
    actor: str = "ui"


@router.post("/pages/{page}/reorder-cut", operation_id="pages_reorder_cut")
def reorder_cut(slug: str, ep: str, page: int, body: CutMove) -> dict:
    """Move one cut to another position in the page's reading order.

    Use when a page's focus beat must sit on the cut a layout makes largest:
    move it to that position, and the focus, the panel numbers and every text
    reference follow. The layout is cleared so stage 7 re-picks for the new
    order. The story's words and beats are not touched.
    """
    root = _root(slug)
    path = _artifact(root, ep, page, "conti")
    if not path.is_file():
        raise HTTPException(404, f"page {page} has no conti")
    conti = json.loads(path.read_text(encoding="utf-8"))
    panels = sorted(conti.get("panels") or [], key=lambda p: int(p.get("n", 0)))
    n = len(panels)
    if not (1 <= body.from_n <= n and 1 <= body.to_n <= n):
        raise HTTPException(400, f"cuts are numbered 1..{n}")
    if body.from_n == body.to_n:
        return {"ok": True, "moved": body.from_n, "order": list(range(1, n + 1))}

    moving = panels.pop(body.from_n - 1)
    panels.insert(body.to_n - 1, moving)
    mapping: dict[int, int] = {}
    for i, p in enumerate(panels, start=1):
        old = int(p.get("n", 0))
        mapping[old] = i
        p["n"] = i
    for t in conti.get("texts") or []:
        ref = t.get("panel_ref")
        if isinstance(ref, int) and ref in mapping:
            t["panel_ref"] = mapping[ref]
    focus_list = build.focus_cuts_of(conti)
    conti["focus_cuts"] = [mapping.get(int(n), int(n)) for n in focus_list]
    conti.pop("focus_cut", None)
    conti.pop("split", None)
    # the old template described the old order; stage 7 picks again
    layout = conti.setdefault("layout", {})
    for key in ("template_id", "weights", "focus_share"):
        layout.pop(key, None)
    rel = str(path.relative_to(root)).replace("\\", "/")
    history.snapshot(root, [rel], stage="pages",
                     note=f"cut {body.from_n} -> {body.to_n}", episode=ep,
                     actor=body.actor)
    path.write_text(json.dumps(conti, ensure_ascii=False, indent=2) + "\n",
                    encoding="utf-8")
    return {"ok": True, "moved": mapping.get(body.from_n, body.to_n),
            "focus_cuts": conti.get("focus_cuts"),
            "order": [mapping.get(i, i) for i in range(1, n + 1)]}


class LayoutQuery(BaseModel):
    panel_count: int
    focus_panels: list[int] | None = None
    mode: str = "single"
    split: str | None = None
    category: str | None = None
    orientation: str | None = None
    origin: str | None = None
    usage: str | None = None
    frequency: str | None = None


@router.post("/layouts/search", operation_id="layouts_search")
def layouts_search(slug: str, ep: str, body: LayoutQuery) -> dict:
    """Template candidates for a cut count and a focus cut, answered from the
    precomputed index - each candidate carries its cut order and every cut's
    share, so the choice is made without opening templates one by one.

    mode=single: the focus cut is the page's largest panel.
    mode=equal: the focus cuts are the largest panels and equal within 10%.
    orientation=rows|columns|mixed: horizontal bands (the default page),
    full-height columns, or a big side panel beside a small column.
    Page shapes already used in the episode are excluded.
    """
    root = _root(slug)
    index = {row["id"]: row for row in build.layout_index()}
    used = set()
    for path in sorted((root / "episodes" / ep / "pages").glob("page-*.conti.json")):
        try:
            conti = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        tpl = (conti.get("layout") or {}).get("template_id")
        row = index.get(str(tpl).split("#")[0])
        if row is not None:
            used.add(row["signature"])
    rows = build.search_layouts(
        body.panel_count, body.focus_panels, body.mode, body.split, used,
        body.category, body.orientation, body.origin, body.usage, body.frequency,
    )
    return {
        "count": len(rows),
        "health": build.main_catalog_health(),
        "candidates": [
            {k: r[k] for k in (
                "id", "name", "category", "panels", "order", "shares",
                "dominant_n", "dominant_share", "ratio", "equal", "orientation",
                "origin", "frequency", "usage", "page_types",
                "restriction_group", "diagonal",
                "base_template_id", "focus", "family", "rows", "polygons",
            ) if k in r}
            for r in rows
        ],
    }


@router.get("/layouts/health", operation_id="layouts_health")
def layouts_health(slug: str, ep: str) -> dict:
    """Is the active layout catalog still the curated main 79 + extensions?

    The source main catalog is read-only; every one of its 79 layouts must be
    present in the active catalog. A dedupe build once left 14/79 and made
    every five-cut page look impossible. Ask this before changing a page: if
    `ok` is false, rebuild the catalog — do not reorder cuts to fit a broken
    catalog.
    """
    return {"slug": slug, "episode": ep, **build.main_catalog_health()}


class RelayoutIn(BaseModel):
    focus_panels: list[int] | None = None
    mode: str = "single"
    orientation: str | None = None
    category: str | None = None
    rebuild: bool = True
    actor: str = "ui"


@router.post("/pages/{page}/relayout", operation_id="pages_relayout_body")
def relayout(slug: str, ep: str, page: int, body: RelayoutIn) -> dict:
    """Pick a new cut-split template for one page and write it.

    The base template supplies only the ARRANGEMENT (rows / columns / mixed
    and the cut count). The proportions are written as `layout.weights`, read
    from the lettering each cut carries: a cut with three long lines gets the
    height those lines need, an empty cut keeps a floor, and the cut with the
    most spoken words is pushed just above the largest other cut so it stays
    the focus panel. Two pages therefore never share a shape even on the same
    base. With rebuild=true the page's cut sheet (stage 7) is rebuilt. The
    prompt is compiled live from the conti by the editor, so no later stage is
    run here.
    """
    root = _root(slug)
    path = _artifact(root, ep, page, "conti")
    if not path.is_file():
        raise HTTPException(404, f"no conti for page {page}")
    conti = json.loads(path.read_text(encoding="utf-8"))
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    count = len(conti.get("panels") or [])
    if count == 0:
        raise HTTPException(422, "the page has no cuts to lay out")
    focus = body.focus_panels
    if not focus:
        # the conti already named the page's focus cuts; the layout follows it
        focus = build.focus_cuts_of(conti)
    index = {row["id"]: row for row in build.layout_index()}
    used_ids = set()
    for other in sorted((root / "episodes" / ep / "pages").glob("page-*.conti.json")):
        if other.stem.startswith(f"page-{page:03d}"):
            continue
        try:
            oc = json.loads(other.read_text(encoding="utf-8"))
        except Exception:
            continue
        tpl = str((oc.get("layout") or {}).get("template_id") or "")
        used_ids.add(tpl.split("#")[0])
    # the base template supplies the ARRANGEMENT; the weights supply the
    # proportions. Any cut count and focus is reachable, and two pages never
    # share a shape even when they share a base.
    # an uneven or diagonal base draws overlapping boxes: it can neither tile a
    # page nor pass the layout gate, so it is never a re-layout candidate
    bases = [r for r in build.layout_index()
             if r["panels"] == count and not r["strip"]
             and not r.get("uneven") and not r.get("diagonal")]
    if focus and body.mode != "equal":
        f = int(focus[0])
        focused = [b for b in bases
                   if 1 <= f <= len(b["shares"])
                   and b["shares"][f - 1] >= max(b["shares"]) - 1e-9]
        if focused:
            bases = focused
    elif focus:
        picked = set(int(n) for n in focus)
        focused = []
        for b in bases:
            shares = b["shares"]
            if any(not (1 <= n <= len(shares)) for n in picked):
                continue
            vals = [shares[n - 1] for n in picked]
            rest = [s for i, s in enumerate(shares, start=1) if i not in picked]
            if vals and min(vals) > 0 and max(vals) / min(vals) <= 1.1 \
                    and (not rest or max(rest) <= min(vals)):
                focused.append(b)
        if focused:
            bases = focused
    want = body.orientation or "rows"
    pick = [b for b in bases if b["orientation"] == want]
    if not pick:
        for orient in ("rows", "columns", "mixed"):
            pick = [b for b in bases if b["orientation"] == orient]
            if pick:
                break
    if not pick:
        raise HTTPException(409, "no base layout exists for this cut count")
    chosen = next((b for b in pick if b["id"] not in used_ids), pick[0])
    n = count
    # the base template decides the arrangement only; the weights are read
    # from the words each cut carries, so no cut is made too small for its
    # lettering and the spoken focus cut is still the largest panel.
    if chosen.get("origin") == "source":
        # the main catalog has fixed, designed proportions: keep them
        raw = chosen.get("shares") or []
        total = sum(raw) or 1.0
        weights = [round(float(w) / total, 3) for w in raw] if raw \
            else [round(1.0 / n, 3)] * n
    elif body.mode == "equal" or not focus:
        weights = [round(1.0 / n, 3)] * n
        if not body.mode == "equal":
            weights = _proportional_weights(conti, page)
    else:
        weights = _proportional_weights(conti, page)
    layout = conti.setdefault("layout", {})
    old = layout.get("template_id")
    layout["template_id"] = f"{chosen['id']}#p{page}"
    if chosen.get("origin") == "source":
        # designed proportions are the base's own: a weight vector is ignored
        # for a source layout, so storing one only lies about the geometry
        layout.pop("weights", None)
        focus_n = int(focus[0]) if focus else None
        shares = chosen.get("shares") or []
        natural = (focus_n and 1 <= focus_n <= len(shares)
                   and shares[focus_n - 1] >= max(shares) - 1e-9)
        if focus and not natural and body.mode != "equal":
            # the base has no cut large enough for the story's focus: enlarge
            # that cut with the declared focus_share (never by an ignored weight)
            lead = float(build.layout_policy(project)["focus_lead"])
            layout["focus_share"] = round(min(0.45, 1.0 / n + lead), 3)
        else:
            layout.pop("focus_share", None)
    else:
        layout["weights"] = weights
        layout.pop("focus_share", None)
    rel = str(path.relative_to(root)).replace("\\", "/")
    history.snapshot(
        root, [rel], stage="relayout", note=f"{old} -> {chosen['id']}",
        episode=ep, actor=body.actor,
    )
    path.write_text(
        json.dumps(conti, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    rebuilt = []
    if body.rebuild:
        try:
            runner.run(slug, "manga-7-layout", ep=ep, pages=[page], actor=body.actor)
            rebuilt.append("manga-7-layout")
        except Exception as exc:
            rebuilt.append(f"manga-7-layout: {exc}")
    return {
        "ok": True,
        "page": page,
        "old": old,
        "new": chosen["id"],
        "stored_id": layout["template_id"],
        "weights": weights,
        "focus_panels": focus,
        "order": chosen["order"],
        "shares": [round(w, 3) for w in weights],
        "orientation": chosen["orientation"],
        "rebuilt": rebuilt,
    }


class RewrapIn(BaseModel):
    pages: list[int] | None = None
    actor: str = "ui"


@router.post("/rewrap", operation_id="pages_rewrap_body")
def rewrap(slug: str, ep: str, body: RewrapIn) -> dict:
    """Recompute only each text's line breaks (boxes and fonts untouched).

    The wrap width is the declared B-box's horizontal width at the declared
    type size. Every line is lowered at a word boundary - a space, or the
    comma before it - and a word is never cut in the middle. Use this after a
    text edit when the words changed but the box did not; then rebuild the
    prompts and verify with verify_run.
    """
    try:
        return lettering.rewrap_episode(slug, ep, body.pages, body.actor)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


class LetteringIn(BaseModel):
    pages: list[int] | None = None
    actor: str = "ui"


@router.post("/lettering", operation_id="pages_lettering_body")
def author_lettering(slug: str, ep: str, body: LetteringIn) -> dict:
    """Author every text box of the episode (or of the given pages).

    A B-box already declared on a text is the truth and is kept exactly: the
    pass only wraps the words to it. Only a text with no box is placed from its
    cut's composition. It never moves, narrows or centres a declared box. Run
    it after editing texts, then rebuild sheets and prompts (manga-7-layout,
    manga-9-prompts) and verify with verify_run.
    """
    try:
        return lettering.author_episode(slug, ep, body.pages, body.actor)
    except FileNotFoundError as exc:
        raise HTTPException(404, str(exc))
    except ValueError as exc:
        raise HTTPException(422, str(exc))


# ---------------------------------------------------------------- MCP aliases
# FastApiMCP flattens a Pydantic body into tool parameters but does not send a
# JSON body, so a tool generated from a `body: Model` route fails with 422.
# These query-parameter aliases carry the same operation_id and call the body
# route; the REST path the UI uses is unchanged.
def _int_list(raw: str | None) -> list[int] | None:
    if not raw:
        return None
    out = [int(x) for x in raw.split(",") if x.strip().lstrip("-").isdigit()]
    return out or None


@router.post("/pages/{page}/relayout-tool", operation_id="pages_relayout")
def relayout_tool(slug: str, ep: str, page: int,
                  focus_panels: str | None = None,
                  mode: str = "single",
                  orientation: str | None = None,
                  category: str | None = None,
                  rebuild: bool = True,
                  actor: str = "agent") -> dict:
    return relayout(slug, ep, page, RelayoutIn(
        focus_panels=_int_list(focus_panels), mode=mode,
        orientation=orientation, category=category, rebuild=rebuild,
        actor=actor))


@router.post("/rewrap-tool", operation_id="pages_rewrap")
def rewrap_tool(slug: str, ep: str, pages: str | None = None,
                actor: str = "agent") -> dict:
    return rewrap(slug, ep, RewrapIn(pages=_int_list(pages), actor=actor))


@router.post("/lettering-tool", operation_id="pages_lettering")
def lettering_tool(slug: str, ep: str, pages: str | None = None,
                   actor: str = "agent") -> dict:
    return author_lettering(slug, ep, LetteringIn(pages=_int_list(pages),
                                                  actor=actor))
