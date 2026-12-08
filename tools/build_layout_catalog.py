#!/usr/bin/env python3
"""Build the layout catalog: 79 source main + our extensions.

Reads the JP panel-template catalog (the main, read-only), the English edition
(labels/frequency/usage only), our tier + MOSS layouts (the extension pool),
derives the geometry metadata, prunes near-duplicate extensions, and writes:

  layout-catalog.json          the active catalog (main + extensions)
  layout-catalog-pruned.json   retired extensions and why
  layout-catalog-overrides.json  a seed file for usage/frequency curation

No preview images are produced. The picker draws from the polygons.

  python tools/build_layout_catalog.py
"""
from __future__ import annotations

import argparse
import json
from datetime import date
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / ".opencode" / "skills" / "manga-craft" / "templates"
PAGE_W, PAGE_H = 1000.0, 1500.0


# ---------------------------------------------------------------- geometry
def box_of_poly(poly: list[list[float]]) -> list[float]:
    xs = [float(p[0]) for p in poly]
    ys = [float(p[1]) for p in poly]
    return [min(xs), min(ys), max(xs), max(ys)]


def norm_box(b: list[float]) -> list[float]:
    """[x1,y1,x2,y2] in 0..1."""
    if len(b) != 4:
        return [0.0, 0.0, 1.0, 1.0]
    x1, y1, x2, y2 = [float(v) for v in b]
    if x2 < x1:
        x1, x2 = x2, x1
    if y2 < y1:
        y1, y2 = y2, y1
    return [x1, y1, x2, y2]


def area(b: list[float]) -> float:
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def iou(a: list[float], b: list[float]) -> float:
    x1, y1 = max(a[0], b[0]), max(a[1], b[1])
    x2, y2 = min(a[2], b[2]), min(a[3], b[3])
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = area(a) + area(b) - inter
    return inter / union if union > 0 else 0.0


def centre(b: list[float]) -> tuple[float, float]:
    return ((b[0] + b[2]) / 2, (b[1] + b[3]) / 2)


def mean_iou(a: list[list[float]], b: list[list[float]]) -> float:
    if len(a) != len(b) or not a:
        return 0.0
    unused = list(range(len(b)))
    total = 0.0
    for box in a:
        best, best_i = -1.0, -1
        for i in unused:
            v = iou(box, b[i])
            if v > best:
                best, best_i = v, i
        if best_i >= 0:
            total += best
            unused.remove(best_i)
    return total / max(1, len(a))


def rows_of(boxes: list[list[float]], tol: float = 0.02) -> list[list[int]]:
    """Group panel indices by their top edge."""
    order = sorted(range(len(boxes)), key=lambda i: boxes[i][1])
    rows: list[list[int]] = []
    tops: list[float] = []
    for i in order:
        y = boxes[i][1]
        if rows and y - tops[-1] <= tol:
            rows[-1].append(i)
        else:
            rows.append([i])
            tops.append(y)
    return rows


def derive_geometry(panels: list[dict], category: str = "") -> dict:
    boxes = [norm_box(p["bbox"]) for p in panels]
    rows = rows_of(boxes)
    row_heights: list[float] = []
    splits: list[float] = []
    for row in rows:
        y1 = min(boxes[i][1] for i in row)
        y2 = max(boxes[i][3] for i in row)
        row_heights.append(max(0.0, y2 - y1))
        if len(row) > 1:
            ordered = sorted((boxes[i] for i in row), key=lambda q: q[0])
            for a, b in zip(ordered, ordered[1:]):
                boundary = (a[2] + b[0]) / 2
                if 0.02 < boundary < 0.98:
                    splits.append(round(boundary, 3))
    total_h = sum(row_heights) or 1.0
    row_ratios = [round(h / total_h, 3) for h in row_heights]
    splits = sorted({round(x, 3) for x in splits})
    row_counts = [len(r) for r in rows]

    widths: list[float] = []
    for row in rows:
        widths.append(max(boxes[i][2] for i in row) - min(boxes[i][0] for i in row))
    equal = True
    for row in rows:
        ws = [boxes[i][2] - boxes[i][0] for i in row]
        if ws and max(ws) - min(ws) > 0.03:
            equal = False
            break

    vertical_tilt = 0.0
    horizontal_tilt = 0.0
    diagonal = False
    for p in panels:
        poly = p.get("polygon") or []
        for i in range(len(poly)):
            x1, y1 = poly[i]
            x2, y2 = poly[(i + 1) % len(poly)]
            dx, dy = float(x2) - float(x1), float(y2) - float(y1)
            if abs(dx) < 20 and abs(dy) > 50:
                vertical_tilt = max(vertical_tilt, abs(dx) / PAGE_W)
            if abs(dy) < 20 and abs(dx) > 50:
                horizontal_tilt = max(horizontal_tilt, abs(dy) / PAGE_H)
            if abs(dx) > 8 and abs(dy) > 8:
                diagonal = True

    family = "-".join(str(c) for c in row_counts)
    if all(c == 1 for c in row_counts) and len(row_counts) >= 3:
        family = "horizontal-three"
    if len(panels) == 7 and any("時間" in str(p.get("position")) or
                                "Time" in str(p.get("position")) for p in panels):
        family = "time-passage"

    short_wide = any(len(row) == 1 and (boxes[row[0]][3] - boxes[row[0]][1]) < 0.30
                     for row in rows)
    if category and ("斜め" in category or "diagonal" in category.lower()):
        diagonal = True

    return {
        "rows": row_counts,
        "rowHeightRatios": row_ratios,
        "splitPositionsFromLeft": splits,
        "widthPattern": "Equal width" if equal else "Mixed width",
        "shortWidePanel": short_wide,
        "verticalTilt": round(vertical_tilt, 3),
        "horizontalTilt": round(horizontal_tilt, 3),
        "diagonal": diagonal,
        "family": family,
    }


def position_of(box: list[float]) -> str:
    b = norm_box(box)
    w = b[2] - b[0]
    cx = (b[0] + b[2]) / 2
    if w >= 0.90:
        return "Full width"
    if cx < 0.35:
        return "Left"
    if cx > 0.65:
        return "Right"
    return "Center"


def focus_of(panels: list[dict]) -> dict:
    areas = [area(norm_box(p["bbox"])) for p in panels]
    if not areas:
        return {"n": 1, "share": 0.0, "position": ""}
    i = max(range(len(areas)), key=lambda k: areas[k])
    total = sum(areas) or 1.0
    return {
        "n": panels[i].get("order", i + 1),
        "share": round(areas[i] / total, 3),
        "position": f"row {panels[i].get('row', 1)}",
    }


# ---------------------------------------------------------------- sources
def load(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def list_of(data: Any) -> list[dict]:
    if isinstance(data, list):
        return data
    for key in ("templates", "layouts", "items"):
        if isinstance(data.get(key), list):
            return data[key]
    return []


POS_JA = {"右": "Right", "左": "Left", "全幅": "Full width",
          "中央": "Center", "時間経過": "Time passage"}
ROLE_JA = {"基本": "Standard", "演出白コマ": "White timing panel"}
FREQ_JA = {"通常": "Standard", "少なめ": "Use sparingly",
           "回数制限": "Frequency limited", "主力": "Core layout",
           "例外": "Special use"}


def main_template(jp: dict, en: dict | None) -> dict:
    eng = en or {}
    panels = []
    for p in jp.get("panels", []):
        poly = [[float(x), float(y)] for x, y in p.get("polygon", [])]
        box = box_of_poly(poly) if poly else [0, 0, PAGE_W, PAGE_H]
        nb = [box[0] / PAGE_W, box[1] / PAGE_H, box[2] / PAGE_W, box[3] / PAGE_H]
        panels.append({
            "id": p.get("id", ""),
            "order": int(p.get("order", len(panels) + 1)),
            "row": int(p.get("row", 1)),
            "position": POS_JA.get(str(p.get("position")), str(p.get("position", ""))),
            "role": ROLE_JA.get(str(p.get("role")), str(p.get("role", "Standard"))),
            "polygon": poly,
            "bbox": norm_box(nb),
            "content_bbox": norm_box(nb),
        })
    panels.sort(key=lambda p: p["order"])
    geometry = {
        "rows": jp.get("rows", []),
        "rowHeightRatios": jp.get("rowHeightRatios", []),
        "splitPositionsFromLeft": norm_splits(jp.get("splitPositionsFromLeft", []),
                                                 jp.get("rows", [])),
        "widthPattern": eng.get("widthPattern", jp.get("widthPattern", "")),
        "shortWidePanel": bool(jp.get("shortWidePanel", False)),
        "verticalTilt": jp.get("verticalTilt", 0),
        "horizontalTilt": jp.get("horizontalTilt", 0),
        "diagonal": bool(jp.get("diagonal", False)),
        "family": jp.get("family", ""),
    }
    return {
        "id": jp["id"],
        "origin": "source",
        "catalogRole": "main",
        "editable": False,
        "name": eng.get("name") or jp.get("name", jp["id"]),
        "name_ja": jp.get("name", ""),
        "summary": eng.get("summary") or jp.get("summary", ""),
        "panelCount": int(jp.get("panelCount", len(panels))),
        **geometry,
        "frequency": eng.get("frequency") or FREQ_JA.get(jp.get("frequency", ""), jp.get("frequency", "Standard")),
        "usage": eng.get("usage") or jp.get("usage", []),
        "usage_source": jp.get("usage", []),
        "extra": bool(jp.get("extra", False)),
        "restrictionGroup": jp.get("restrictionGroup"),
        "readingDirection": "Right to left, then top to bottom",
        "readingDirection_source": jp.get("readingDirection", ""),
        "reading": "rtl",
        "panels": panels,
        "modifiers": jp.get("modifiers", []),
        "baseTemplateId": jp.get("baseTemplateId"),
        "coordinateSystem": {"width": 1000, "height": 1500, "origin": "Top left",
                             "unit": "SVG user units"},
        "assets": {},
        "focus": focus_of(panels),
        "our": {"source": "panel-templates", "source_id": jp["id"]},
    }


def tier_panels(lay: dict) -> list[dict]:
    tiers = lay.get("tiers") or []
    if not tiers:
        return []
    total_w = sum(max(0.0, float(t.get("weight", 1))) for t in tiers) or 1.0
    x0, x1 = 60.0, 940.0
    y0, y1 = 60.0, 1440.0
    height = y1 - y0
    panels: list[dict] = []
    order = 1
    cy = y0
    for r, tier in enumerate(tiers):
        th = height * max(0.0, float(tier.get("weight", 1))) / total_w
        widths = [max(0.01, float(w)) for w in (tier.get("panels") or [1])]
        sw = sum(widths)
        rects = []
        cx = x0
        for w in widths:
            pw = (x1 - x0) * w / sw
            rects.append((cx, cy, cx + pw, cy + th))
            cx += pw
        for rect in sorted(rects, key=lambda q: -q[0]):  # RTL within the tier
            poly = [[rect[0], rect[1]], [rect[2], rect[1]],
                    [rect[2], rect[3]], [rect[0], rect[3]]]
            panels.append({
                "id": f"panel-{order:02d}",
                "order": order,
                "row": r + 1,
                "position": position_of([rect[0] / PAGE_W, rect[1] / PAGE_H,
                                         rect[2] / PAGE_W, rect[3] / PAGE_H]),
                "role": "Standard",
                "polygon": poly,
                "bbox": [rect[0] / PAGE_W, rect[1] / PAGE_H,
                         rect[2] / PAGE_W, rect[3] / PAGE_H],
                "content_bbox": [rect[0] / PAGE_W, rect[1] / PAGE_H,
                                 rect[2] / PAGE_W, rect[3] / PAGE_H],
            })
            order += 1
        cy += th
    return panels


def moss_panels(lay: dict) -> list[dict]:
    panels = []
    for p in sorted(lay.get("panels", []), key=lambda x: x.get("n", 0)):
        poly = [[float(x) * PAGE_W, float(y) * PAGE_H]
                for x, y in (p.get("polygon") or [])]
        if not poly:
            b = norm_box(p.get("bbox", [0, 0, 1, 1]))
            poly = [[b[0] * PAGE_W, b[1] * PAGE_H], [b[2] * PAGE_W, b[1] * PAGE_H],
                    [b[2] * PAGE_W, b[3] * PAGE_H], [b[0] * PAGE_W, b[3] * PAGE_H]]
        b = p.get("bbox") or [x / PAGE_W if i % 2 == 0 else x / PAGE_H
                              for i, x in enumerate(box_of_poly(poly))]
        panels.append({
            "id": f"panel-{int(p.get('n', len(panels) + 1)):02d}",
            "order": int(p.get("n", len(panels) + 1)),
            "row": 1,
            "position": position_of(norm_box(b)),
            "role": "Standard",
            "polygon": poly,
            "bbox": norm_box(b),
            "content_bbox": norm_box(p.get("content_bbox") or b),
        })
    panels.sort(key=lambda p: p["order"])
    rows = rows_of([p["bbox"] for p in panels])
    for r, row in enumerate(rows):
        for i in row:
            panels[i]["row"] = r + 1
    return panels


def frequency_seed(t: dict) -> str:
    if t["panelCount"] == 1:
        return "Special use"
    if t["panelCount"] == 2:
        return "Special use"
    if t["panelCount"] == 3:
        return "Use sparingly"
    if t.get("diagonal"):
        return "Use sparingly"
    if t.get("family") == "horizontal-three":
        return "Frequency limited"
    return "Standard"


def usage_seed(t: dict) -> list[str]:
    n = t["panelCount"]
    if n >= 6:
        base = ["Everyday scene", "Time passage", "Small movements"]
    elif n == 5:
        base = ["Dialogue", "Key beat", "Tension"]
    elif n == 4:
        base = ["Dialogue", "Everyday scene", "Action and reaction"]
    elif n == 3:
        base = ["Opening", "Key beat", "Sudden turn"]
    elif n == 2:
        base = ["Opening", "Afterbeat", "Quiet reaction"]
    else:
        base = ["Key beat", "Character entrance", "Major reveal"]
    if t.get("diagonal") and "Tension" not in base:
        base = base + ["Tension"]
    return base


def restriction_seed(t: dict) -> str | None:
    if t.get("family") == "horizontal-three":
        return "horizontal-three"
    if t.get("diagonal"):
        return f"diagonal-{t['panelCount']}"
    return None


def extension_template(lay: dict, panels: list[dict], source: str,
                       category: str, name: str, summary: str,
                       page_type: str | None = None) -> dict:
    geometry = derive_geometry(panels, category)
    t = {
        "id": lay["id"],
        "origin": "extension",
        "catalogRole": "extension",
        "editable": True,
        "name": name,
        "summary": summary,
        "panelCount": len(panels),
        **geometry,
        "frequency": "",
        "usage": [],
        "usage_source": [],
        "extra": False,
        "restrictionGroup": None,
        "readingDirection": "Right to left, then top to bottom",
        "reading": "rtl",
        "panels": panels,
        "modifiers": [],
        "baseTemplateId": None,
        "coordinateSystem": {"width": 1000, "height": 1500, "origin": "Top left",
                             "unit": "SVG user units"},
        "assets": {},
        "focus": focus_of(panels),
        "our": {"source": source, "category": category,
                "page_type": page_type or ""},
    }
    t["frequency"] = frequency_seed(t)
    t["usage"] = usage_seed(t)
    t["restrictionGroup"] = restriction_seed(t)
    return t


# ---------------------------------------------------------------- similarity
def norm_splits(splits: list, rows: list) -> list[float]:
    if all(int(n) == 1 for n in (rows or [])):
        return []
    return sorted({round(float(x), 3) for x in (splits or [])})


def pattern_ok(a: dict, b: dict) -> bool:
    if list(a.get("rows", [])) != list(b.get("rows", [])):
        return False
    rows = a.get("rows", [])
    if all(int(n) == 1 for n in rows):
        return True
    sa = sorted({round(float(x), 3) for x in a.get("splitPositionsFromLeft", [])})
    sb = sorted({round(float(x), 3) for x in b.get("splitPositionsFromLeft", [])})
    if len(sa) != len(sb):
        return False
    return all(abs(x - y) <= 0.05 for x, y in zip(sa, sb))


def same_shape(a: dict, b: dict) -> bool:
    """Diagonal/lean variants with the same bbox are not duplicates."""
    if bool(a.get("diagonal")) != bool(b.get("diagonal")):
        return False
    va, vb = float(a.get("verticalTilt", 0)), float(b.get("verticalTilt", 0))
    ha, hb = float(a.get("horizontalTilt", 0)), float(b.get("horizontalTilt", 0))
    if abs(va - vb) > 0.02 or abs(ha - hb) > 0.02:
        return False
    # opposite lean directions are different templates
    if va * vb < 0 or ha * hb < 0:
        return False
    return True


# Two layouts are the same composition when every cut ends up within 3.5% of
# the page of its counterpart. This compares the boxes the renderer actually
# draws (bbox only — tilt, lean and diagonal flags never reach a panel), so a
# "lean-left" and "lean-right" pair with the same bbox is one layout, not two.
DUP_DELTA = 0.035


def _ordered_boxes(t: dict) -> list[list[float]]:
    return [norm_box(p["bbox"]) for p in
            sorted(t["panels"], key=lambda q: int(q.get("order", 0)))]


def box_delta(a: dict, b: dict) -> float:
    boxes_a, boxes_b = _ordered_boxes(a), _ordered_boxes(b)
    if len(boxes_a) != len(boxes_b) or not boxes_a:
        return 9.0
    total = 0.0
    for pa, pb in zip(boxes_a, boxes_b):
        total += sum(abs(x - y) for x, y in zip(pa, pb))
    return total / (4 * len(boxes_a))


def duplicate_score(a: dict, b: dict) -> float:
    if a["panelCount"] != b["panelCount"]:
        return 0.0
    d = box_delta(a, b)
    if d < DUP_DELTA:
        return 1.0 - d
    return 0.0


def priority(t: dict) -> tuple:
    return (float(t.get("focus", {}).get("share", 0)),
            -len(t.get("rows", [])), -int(t.get("panelCount", 0)), str(t["id"]))


# ---------------------------------------------------------------- build
def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--main", default=str(SKILL / "panel-templates-main.json"))
    ap.add_argument("--main-en", default=str(SKILL / "panel-templates-main-en.json"))
    ap.add_argument("--tier", default=str(SKILL / "layouts.json"))
    ap.add_argument("--moss", default=str(SKILL / "moss-layouts.json"))
    ap.add_argument("--overrides", default=str(SKILL / "layout-catalog-overrides.json"))
    ap.add_argument("--pruned", default=str(SKILL / "layout-catalog-pruned.json"))
    ap.add_argument("--out", default=str(SKILL / "layout-catalog.json"))
    ap.add_argument("--front", default=str(ROOT / "app" / "frontend" / "public" / "layout-catalog.json"))
    ap.add_argument("--policy", default=str(SKILL / "panel-layout-policy.json"))
    args = ap.parse_args()

    main_raw = load(Path(args.main))
    en_raw = load(Path(args.main_en))
    en_by_id = {t["id"]: t for t in list_of(en_raw)}
    main = [main_template(t, en_by_id.get(t["id"])) for t in list_of(main_raw)]

    tier_raw = load(Path(args.tier))
    moss_raw = load(Path(args.moss))
    ext: list[dict] = []
    for lay in list_of(tier_raw):
        panels = tier_panels(lay)
        if not panels:
            continue
        ext.append(extension_template(
            lay, panels, "tier", "tier",
            lay.get("name_en") or lay.get("name_ja") or lay["id"],
            lay.get("note_ja", ""),
        ))
    for lay in list_of(moss_raw):
        panels = moss_panels(lay)
        if not panels:
            continue
        ext.append(extension_template(
            lay, panels, "moss", lay.get("category", ""),
            lay.get("name_en") or lay.get("name") or lay["id"],
            lay.get("description", ""),
        ))

    # capacity check for the source-derived extensions
    for e in ext:
        if e["panelCount"] != len(e["panels"]):
            e["panelCount"] = len(e["panels"])

    # prune extensions: main first, then extension-vs-extension
    pruned: list[dict] = []
    active_ext: list[dict] = []
    for e in ext:
        dup = None
        for m in main:
            score = duplicate_score(e, m)
            if score:
                dup = (m, score, "main")
                break
        if dup:
            pruned.append({"id": e["id"], "similar_to": dup[0]["id"],
                           "score": round(dup[1], 3), "reason": "duplicate of main"})
            continue
        winner = e
        for a in list(active_ext):
            score = duplicate_score(e, a)
            if not score:
                continue
            if priority(e) > priority(a):
                pruned.append({"id": a["id"], "similar_to": e["id"],
                               "score": round(score, 3),
                               "reason": "duplicate extension"})
                active_ext.remove(a)
            else:
                pruned.append({"id": e["id"], "similar_to": a["id"],
                               "score": round(score, 3),
                               "reason": "duplicate extension"})
                winner = None
                break
        if winner is not None:
            active_ext.append(e)

    # Final pass: the active catalog must not hold two layouts the renderer
    # draws the same. The source catalog repeats lean/straight variants whose
    # bboxes are identical once instantiated, so main-vs-main is pruned here
    # too. Source entries win over extensions; the retired one is recorded.
    kept: list[dict] = []
    for t in sorted(main + active_ext,
                    key=lambda q: (q.get("origin") != "source", q["id"])):
        twin = next((u for u in kept
                     if u["panelCount"] == t["panelCount"]
                     and duplicate_score(t, u)), None)
        if twin is not None:
            pruned.append({
                "id": t["id"], "similar_to": twin["id"],
                "score": round(duplicate_score(t, twin), 3),
                "reason": "duplicate composition",
            })
        else:
            kept.append(t)
    main = [t for t in kept if t.get("origin") == "source"]
    active_ext = [t for t in kept if t.get("origin") != "source"]

    # base template: closest main by panel count and IoU
    for e in active_ext:
        candidates = [m for m in main if m["panelCount"] == e["panelCount"]]
        if not candidates:
            candidates = sorted(main, key=lambda m: abs(m["panelCount"] - e["panelCount"]))[:8]
        best = max(candidates, key=lambda m: duplicate_score(e, m) or
                   mean_iou([p["bbox"] for p in e["panels"]],
                            [p["bbox"] for p in m["panels"]]))
        e["baseTemplateId"] = best["id"]

    # apply overrides (usage/frequency/restriction/base)
    overrides_path = Path(args.overrides)
    overrides = load(overrides_path) if overrides_path.is_file() else {}
    for e in active_ext:
        ov = overrides.get(e["id"]) or {}
        for key in ("usage", "frequency", "restrictionGroup", "baseTemplateId"):
            if key in ov:
                e[key] = ov[key]

    # keep the curation file in sync with the active extensions
    merged = {
        e["id"]: {
            "usage": e["usage"],
            "frequency": e["frequency"],
            "restrictionGroup": e["restrictionGroup"],
            "baseTemplateId": e["baseTemplateId"],
        }
        for e in active_ext
    }
    overrides_path.write_text(
        json.dumps(merged, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    active = main + active_ext
    catalog = {
        "schemaVersion": 1,
        "name": "Comic panel layout library",
        "date": str(date.today()),
        "locale": "ko-KR",
        "main": {"source": "MangaAgentsStudio-A", "count": len(main), "reading": "rtl"},
        "extensions": {"source": "our tier + MOSS", "count": len(active_ext)},
        "canvas": {
            "width": int(PAGE_W), "height": int(PAGE_H),
            "coordinateUnit": "SVG user units", "origin": "Top left",
            "xDirection": "Right", "yDirection": "Down",
            "frameInset": 60, "frameStroke": 5,
        },
        "readingDirection": "Right to left, then top to bottom",
        "tiltDefinition": "A right-leaning divider has its bottom farther right.",
        "policyPath": str(Path(args.policy).name),
        "templateCount": len(active),
        "templates": active,
    }
    Path(args.out).write_text(
        json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # the frontend catalog: geometry + metadata; the picker draws the polygons
    front = []
    for t in active:
        boxes = [p["bbox"] for p in t["panels"]]
        areas = [max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1]) for b in boxes]
        total = sum(areas) or 1.0
        shares = [a / total for a in areas]
        mn = min(shares) if shares else 0.0
        equal = bool(shares) and mn > 0 and max(shares) / mn <= 1.1
        front.append({
            "id": t["id"],
            "name": t.get("name", ""),
            "nameEn": t.get("name", ""),
            "nameJa": t.get("name_ja", ""),
            "panels": t["panelCount"],
            "detail": t["panelCount"] >= 5,
            "pageType": "even" if equal else "single",
            "origin": t.get("origin"),
            "frequency": t.get("frequency"),
            "usage": t.get("usage") or [],
            "diagonal": bool(t.get("diagonal")),
            "family": t.get("family"),
            "focus": t.get("focus"),
            "boxes": [{"n": p["order"], "x": p["bbox"][0], "y": p["bbox"][1],
                       "w": p["bbox"][2] - p["bbox"][0],
                       "h": p["bbox"][3] - p["bbox"][1]} for p in t["panels"]],
            "polygons": [p.get("polygon") for p in t["panels"]],
        })
    Path(args.front).write_text(
        json.dumps(front, ensure_ascii=False) + "\n", encoding="utf-8")
    pruned_doc = {
        "schemaVersion": 1,
        "date": str(date.today()),
        "count": len(pruned),
        "pruned": pruned,
    }
    Path(args.pruned).write_text(
        json.dumps(pruned_doc, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    by_count: dict[int, int] = {}
    for t in active:
        by_count[t["panelCount"]] = by_count.get(t["panelCount"], 0) + 1
    print(f"main={len(main)} extensions={len(active_ext)} pruned={len(pruned)} total={len(active)}")
    print("panels:", dict(sorted(by_count.items())))
    print("pruned sample:", [p["id"] for p in pruned[:12]])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
