"""Channel-separated page density - evidence, never a verdict.

A page carries two kinds of ink: the drawing (figures and planned objects)
and the lettering (balloons, narration, sound effects). Judging their balance
needs the channels apart: a page can be balanced overall while every balloon
hugs one corner, or while the figures alone pile into one band. This module
measures, for each channel, the EXACT union area it covers in every cell of a
plain 3x3 partition of the page (page ratios, so the numbers are the same at
every canvas tier), plus the spread of that mass.

It is a measuring aid for the fix loop, not a new rule: no threshold here
fails a page. The hex overlay in the editor draws the same idea; the numbers
come from rectangle unions, not from sampling a lattice, so they do not move
when a display grid shifts.
"""

from __future__ import annotations

import math

from . import units
from .stages import build, compose


def _ratio(box, width: float, height: float) -> list[float]:
    return units.to_ratio([float(v) for v in box], width, height)


def _clip(box: list[float], cell: list[float]) -> list[float] | None:
    x1 = max(box[0], cell[0])
    y1 = max(box[1], cell[1])
    x2 = min(box[2], cell[2])
    y2 = min(box[3], cell[3])
    if x2 <= x1 or y2 <= y1:
        return None
    return [x1, y1, x2, y2]


def _union_area(rects: list[list[float]], cell: list[float]) -> float:
    """Exact union area of `rects` inside `cell` by coordinate compression."""
    clipped = [c for c in (_clip(r, cell) for r in rects) if c]
    if not clipped:
        return 0.0
    xs = sorted({cell[0], cell[2]} | {r[0] for r in clipped} | {r[2] for r in clipped})
    ys = sorted({cell[1], cell[3]} | {r[1] for r in clipped} | {r[3] for r in clipped})
    total = 0.0
    for i in range(len(xs) - 1):
        for j in range(len(ys) - 1):
            cx0, cx1, cy0, cy1 = xs[i], xs[i + 1], ys[j], ys[j + 1]
            if cx1 <= cx0 or cy1 <= cy0:
                continue
            mx, my = (cx0 + cx1) / 2, (cy0 + cy1) / 2
            if any(r[0] <= mx <= r[2] and r[1] <= my <= r[3] for r in clipped):
                total += (cx1 - cx0) * (cy1 - cy0)
    return total


def _round6(v: float) -> float:
    return round(float(v), 6)


def channel_metrics(rects: list[list[float]], grid: int = 3) -> dict:
    """One channel's mass over the page partition: shares, centre, spread."""
    grid = max(1, min(6, int(grid or 3)))
    edges = [i / grid for i in range(grid + 1)]
    cell_area = 1.0 / (grid * grid)
    areas: list[float] = []
    for row in range(grid):
        for col in range(grid):
            cell = [edges[col], edges[row], edges[col + 1], edges[row + 1]]
            areas.append(_union_area(rects, cell))
    total = sum(areas)
    cells = []
    for idx, area in enumerate(areas):
        row, col = divmod(idx, grid)
        cells.append({
            "row": row, "col": col,
            "share": _round6(area / total) if total > 0 else 0.0,
            "coverage": _round6(area / cell_area),
            "area": _round6(area),
        })
    if total > 0:
        shares = [a / total for a in areas]
        entropy = -sum(p * math.log(p) for p in shares if p > 0)
        cx = sum(p * (edges[col] + edges[col + 1]) / 2
                 for p, (_, col) in zip(shares, [(c["row"], c["col"]) for c in cells]))
        cy = sum(p * (edges[row] + edges[row + 1]) / 2
                 for p, (row, _) in zip(shares, [(c["row"], c["col"]) for c in cells]))
        sx = math.sqrt(sum(p * (((edges[col] + edges[col + 1]) / 2) - cx) ** 2
                           for p, (_, col) in zip(shares, [(c["row"], c["col"]) for c in cells])))
        sy = math.sqrt(sum(p * (((edges[row] + edges[row + 1]) / 2) - cy) ** 2
                           for p, (row, _) in zip(shares, [(c["row"], c["col"]) for c in cells])))
    else:
        entropy, cx, cy, sx, sy = 0.0, 0.5, 0.5, 0.0, 0.0
    return {
        "boxes": len(rects),
        "union_area": _round6(total),
        "cells": cells,
        "centroid": [_round6(cx), _round6(cy)],
        "spread": [_round6(sx), _round6(sy)],
        "entropy": _round6(entropy),
        "effective_cells": _round6(math.exp(entropy)) if total > 0 else 0.0,
        "max_share": _round6(max((c["share"] for c in cells), default=0.0)),
        "max_coverage": _round6(max((c["coverage"] for c in cells), default=0.0)),
        "empty_cells": sum(1 for c in cells if c["coverage"] <= 1e-9),
        "low_cells": sum(1 for c in cells if c["coverage"] < 0.01),
    }


def page_rects(conti: dict, project: dict) -> dict[str, list[list[float]]]:
    """The page's rectangles per channel, in page ratios.

    Image = figure bodies the checker draws plus each object cut's planned
    object box. Text = every carrier; lettering = carriers except sound
    effects (drawn on the art); sfx = sound effects alone. `all` is the union
    of image and text, computed by the metrics, never by adding areas.
    """
    from .validation.composition import _object_box

    mapping = build.assign_panels(conti, project)
    width = float(mapping.get("width") or 1.0)
    height = float(mapping.get("height") or 1.0)
    reading = mapping.get("reading") or (conti.get("layout") or {}).get("reading") \
        or project.get("reading_direction", "rtl")
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels") or []}

    image: list[list[float]] = []
    for n, lp in mapping["assigned"].items():
        cut = cuts.get(n, {})
        base = lp.get("content_bbox") or lp.get("bbox") or [0, 0, width, height]
        for f in compose.figure_slots(cut, base, reading):
            image.append(_ratio([f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]],
                                width, height))
        is_object = (cut.get("object_at") not in (None, "", "outside")
                     or (str(cut.get("shot")) == "insert" and not cut.get("characters")))
        if is_object:
            ob = _object_box(cut, [float(v) for v in base])
            if ob:
                image.append(_ratio(ob, width, height))

    text: list[list[float]] = []
    lettering: list[list[float]] = []
    sfx: list[list[float]] = []
    for t in conti.get("texts") or []:
        b = t.get("bbox")
        if not (isinstance(b, list) and len(b) == 4):
            continue
        box = _ratio(b, width, height)
        text.append(box)
        if str(t.get("kind") or "").lower() == "sfx":
            sfx.append(box)
        else:
            lettering.append(box)
    return {"image": image, "text": text, "lettering": lettering, "sfx": sfx,
            "all": image + text}


def page_density(conti: dict, project: dict, grid: int = 3) -> dict:
    """Channel-separated density evidence for one page. No pass/fail here."""
    reading = (conti.get("layout") or {}).get("reading") \
        or project.get("reading_direction", "rtl")
    rects = page_rects(conti, project)
    return {
        "page": conti.get("page"),
        "units": "ratio",
        "reading": reading,
        "grid": max(1, min(6, int(grid or 3))),
        "channels": {name: channel_metrics(boxes, grid)
                     for name, boxes in rects.items()},
    }
