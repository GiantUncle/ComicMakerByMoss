"""Turn a compiled prompt into a manuscript preview.

The prompt already knows everything: every item has a box, every text item has
its words, and the canvas size is the one it was compiled for. So the preview is
a straight read — no guessing, no model.

    prompt (abs_centralized / yxyx)  ->  shapes in pixel coordinates

The frontend draws the shapes. Keeping this a data transform rather than an SVG
string is what lets a cut be hovered, clicked and retaken.
"""

from __future__ import annotations

from typing import Any

TAG = {"object": "OBJ", "character": "CH", "panel": "PNL", "subject": "SUB"}


def _to_abs(box: list[float], width: int, height: int) -> tuple[float, float, float, float]:
    y1, x1, y2, x2 = box
    return x1 + width / 2, y1 + height / 2, x2 + width / 2, y2 + height / 2


def _text_style(caption: str) -> str:
    """The carrier, read from the caption by role - not by the first keyword.

    A narration caption ends '...no balloon tail', so a plain substring test
    for 'balloon' used to draw it as one. Role words win, and a negated
    'no balloon' is not a balloon.
    """
    c = caption.lower()
    if "thought" in c or "cloud-shaped" in c:
        return "thought"
    if "sound effect" in c or "sfx" in c or "signage" in c or "halo" in c:
        return "plain"
    if "narration" in c or "caption" in c:
        return "rect"
    if "balloon" in c or "bubble" in c:
        return "balloon"
    if "rectangular" in c or "box" in c:
        return "rect"
    return "plain"          # sound effect, floating line, inscription


def build(prompt: dict[str, Any], width: int, height: int) -> dict[str, Any]:
    """Return the drawable model for one page."""
    shapes: list[dict[str, Any]] = []
    panels = 0

    for index, item in enumerate(prompt.get("items", [])):
        x1, y1, x2, y2 = _to_abs(item["bbox"], width, height)
        base = {
            "id": index,
            "x": round(x1, 2),
            "y": round(y1, 2),
            "w": round(x2 - x1, 2),
            "h": round(y2 - y1, 2),
            "caption": item.get("caption", ""),
        }

        if item.get("label") == "text":
            shapes.append({
                **base,
                "kind": "text",
                "style": _text_style(item.get("caption", "")),
                "text": item.get("text", ""),
                "lines": _wrap(item.get("text", "")),
                "chain": item.get("chain"),
                # the conti text this shape was compiled from: the editor marks
                # the balloon red when the validator names that id
                "ref": item.get("ref_id"),
            })
        else:
            panels += 1
            shapes.append({
                **base,
                "kind": "panel",
                "tag": TAG.get(item.get("label", "object"), "OBJ"),
                "n": panels,
            })

    return {
        "width": width,
        "height": height,
        "shape_count": len(shapes),
        "panel_count": panels,
        "text_count": len(shapes) - panels,
        "shapes": shapes,
    }


def _wrap(text: str, per_line: int = 14) -> list[str]:
    """Split on real newlines; leave long lines to the renderer to shrink."""
    return [line for line in text.split("\n")] if text else []


# --------------------------------------------------------- panel meta
# The "grammar" of a page, from the panel-construction literature (Natsume
# Fusanosuke's three functions of koma; the establish -> punch-in rule; the
# misegoma/hikigoma pair). Each tag is a *reading job* the cut does, derived
# from what the conti already records - never invented.

def _purposes(panel: dict, has_text: bool, is_largest: bool, is_last: bool) -> list[str]:
    """What the cut DOES, not what it contains.

    Having a balloon is a fact about a cut, not a role: a cut with dialogue
    is simply a cut that has dialogue. The roles here are the reading jobs -
    the thing the picture shows and what the reader must do with it.
    """
    tags: list[str] = []
    shot = str(panel.get("shot", ""))
    if is_largest:
        tags.append("focus")          # 見せゴマ: the page's dominant cut
    if shot in ("wide", "full") and panel.get("bg"):
        tags.append("establish")      # where are we
    if shot in ("close", "extreme_close", "medium_close"):
        tags.append("reaction")       # a face, a feeling
    if shot == "insert":
        tags.append("insert")         # a detail that carries the beat
    if panel.get("transition") in ("action", "impact"):
        tags.append("action")
    if is_last:
        tags.append("hook")           # 引き: the page-turn question
    return tags


def _figure_boxes(cut: dict, box: list[float], width: float, height: float,
                  reading: str = "rtl") -> list[dict]:
    """Who stands where in the cut - from the cut's own shot and eyeline.

    `compose.figure_slots` works in page ratios; the preview is pixels, so the
    cut is converted in and the slots are converted back out.
    """
    from ..stages import compose

    w = float(width) or 1.0
    h = float(height) or 1.0
    rbox = [float(box[0]) / w, float(box[1]) / h,
            float(box[2]) / w, float(box[3]) / h]
    slots = compose.figure_slots(cut, rbox, reading)
    out: list[dict] = []
    for s in slots:
        q = dict(s)
        q["x"] = float(s["x"]) * w
        q["y"] = float(s["y"]) * h
        q["w"] = float(s["w"]) * w
        q["h"] = float(s["h"]) * h
        out.append(q)
    return out


def panel_meta(model: dict[str, Any], conti: dict[str, Any],
               reading: str | None = None) -> list[dict[str, Any]]:
    """Pair the drawn panel boxes with the conti's cuts, cut by cut."""
    shapes = [s for s in model.get("shapes", []) if s.get("kind") == "panel"]
    by_n = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    canvas_area = float(model.get("width", 1) * model.get("height", 1)) or 1.0
    areas = [s["w"] * s["h"] for s in shapes]
    # a panel covering most of the page is the inset background frame, not a
    # 見せゴマ: the reader's eye rests on the floating cuts inside it
    background = [a / canvas_area >= 0.8 for a in areas]
    candidates = [i for i in range(len(shapes)) if not background[i]]
    largest = max(candidates, key=lambda i: areas[i]) if candidates else -1

    out: list[dict[str, Any]] = []
    for i, shape in enumerate(shapes):
        n = int(shape.get("n", i + 1))
        cut = by_n.get(n, {})
        chars = [str(c) for c in cut.get("characters", []) if isinstance(c, str)]
        has_text = bool(cut.get("dialogue"))
        tags = _purposes(cut, has_text, i == largest, i == len(shapes) - 1)
        if background[i]:
            tags.insert(0, "background")
        bbox = [shape["x"], shape["y"], shape["x"] + shape["w"], shape["y"] + shape["h"]]
        out.append({
            "n": n,
            "bbox": bbox,
            "shot": cut.get("shot"),
            "angle": cut.get("angle"),
            "transition": cut.get("transition"),
            "anchor_of": cut.get("anchor_of"),
            "characters": chars,
            "dialogue": [str(x) for x in cut.get("dialogue") or [] if isinstance(x, str)],
            "ref_ids": [str(r) for r in cut.get("ref_ids") or [] if isinstance(r, str)],
            "beat": cut.get("beat", ""),
            "bg": cut.get("bg", ""),
            "object_at": cut.get("object_at", ""),
            "object_scale": cut.get("object_scale") or 1,
            "purposes": tags,
            "eyeline": cut.get("eyeline") or {},
            "figures": _figure_boxes(
                cut, bbox,
                float(model.get("width") or 1),
                float(model.get("height") or 1),
                str(reading or (conti.get("layout") or {}).get("reading") or "rtl"),
            ),
            # the cut's own order of what the reader meets: a figure id, or
            # "text" for the next lettering item in its stored order
            "beats": [str(b) for b in cut.get("beats") or [] if isinstance(b, str)],
        })
    return out
