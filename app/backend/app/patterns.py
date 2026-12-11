"""Cut pattern pool - reusable arrangements distilled from the reference catalog.

Two layers:

- Layout patterns: every arrangement in the active layout catalog (the
  reference manga's cut arrangements), enriched with its reading order and
  dominant cut, so an agent can search by panel count / orientation /
  page type instead of guessing template ids.
- Staging patterns: named entity arrangements inside one cut (who is
  numbered first, where the balloon/object/SFX sit relative to each other),
  distilled from fixes that passed the validator. These are starting
  points to adapt, never templates to copy blindly - the validator still
  judges the result.

This module only reads the catalog the app already ships; it stores no
project data and invents no layouts.
"""

from __future__ import annotations

from .stages import build

STAGING_PATTERNS = [
    {
        "id": "insert-object-narration-first",
        "when": "shot=insert or object_at set (the object is the subject); a narration caption and an SFX of that object share the cut",
        "order": ["narration", "object", "sfx"],
        "arrangement": (
            "Narration opens the cut at its top on the reading-start side; "
            "the object sits centre or to the side (object_at) below it; the "
            "SFX hugs the object on the side the action lands, diagonally "
            "down from the narration. The reading path never crosses itself."
        ),
        "avoid": "numbering the object before the narration while the SFX trails on the far side (the path crosses), or balloon/object boxes overlapping in their corner regions",
    },
    {
        "id": "two-shot-speaker-balloon",
        "when": "two figures face each other; one speaks",
        "order": ["speaker-or-balloon", "the other", "reply balloon"],
        "arrangement": (
            "The speaker anchors the reading-start side, the interlocutor "
            "stands on the far side. The speaker's balloon may be numbered "
            "before or after the speaker and may sit on either side of the "
            "head - but never beyond the interlocutor (flow.balloon-past-other). "
            "Later balloons of the same speaker may continue past."
        ),
        "avoid": "the first balloon crossing over the other person's head; figures mirrored silently from the previous page",
    },
    {
        "id": "closeup-balloon-beside-head",
        "when": "close shot: the head fills most of the cut",
        "order": ["balloon", "speaker"],
        "arrangement": (
            "The balloon sits beside or above the face (its top no lower "
            "than the face bottom), in the empty corner the close-up leaves. "
            "If no beside-head space exists, shrink the shot (crop) or move "
            "the figure slot instead of burying the balloon under the chin."
        ),
        "avoid": "the balloon entirely below the head while the top of the cut is free (flow.balloon-below-speaker)",
    },
    {
        "id": "dialogue-stack-top-down",
        "when": "several balloons in one cut",
        "order": ["first balloon (top)", "second balloon", "third balloon"],
        "arrangement": (
            "Balloons stack from the top of the panel downward in reading "
            "order. A lower balloon is stacking, not hiding: it is allowed "
            "when another balloon already occupies the top, or as a chained "
            "continuation. Split long lines at sentence ends (chain) rather "
            "than lowering a single balloon under the art."
        ),
        "avoid": "dropping every balloon to the bottom to dodge faces; more than 3 spoken balloons in one cut",
    },
    {
        "id": "sfx-with-source",
        "when": "an SFX whose source is visible (object struck, door, paper)",
        "order": ["source-or-sfx", "the other", "next beat"],
        "arrangement": (
            "The effect stays adjacent to its source - numbered just before "
            "or just after it, and physically on the source's side. Nothing "
            "unrelated (a narration box, another head) may sit between the "
            "source and its effect in the reading path."
        ),
        "avoid": "an SFX stranded on the far side of an unrelated entity from its source (flow.sfx-past-other)",
    },
    {
        "id": "depth-by-size",
        "when": "two or more figures share a cut at different depths",
        "order": ["near figure (large)", "far figure (small)"],
        "arrangement": (
            "Depth is size: the near figure gets the larger crop and depth 1, "
            "the far figure a smaller crop and a lower depth, set with the "
            "cut's figures staging (crop/depth per character). The far figure "
            "sits slightly higher in the frame. Angle (high/low) is declared "
            "on the cut itself - the perspective follows from it, no guide "
            "lines are authored. The vanishing point lies on the horizon: "
            "level at frame centre, high angle with the horizon risen toward "
            "the top, low angle with it sunk toward the bottom, dutch with "
            "the horizon tilted - the preview draws exactly that, and only "
            "on establishing/wide cuts where space is actually visible: a "
            "close-up or an insert has no depth structure to converge."
        ),
        "avoid": "two figures at the same size on one line (a flat row); a far figure cropped larger than the near one",
    },
    {
        "id": "panel-breakout",
        "when": "an emphasis moment: action bursting out of the frame, a key entrance, a presence pushed toward the reader",
        "order": ["breakout figure (head inside its own cut)", "the empty neighbouring space it crosses into"],
        "arrangement": (
            "Declare it on the figure (breakout: true in the cut's figures "
            "staging); the direction is never declared - it derives from "
            "where the body crosses the frame, following the action, the "
            "gaze and the reading flow toward the next cut. The head stays "
            "in its own cut; the body crosses into EMPTY neighbouring space "
            "(another cut's empty part, the gutter, the page edge). At most "
            "two breakouts on a page, one is the norm."
        ),
        "avoid": "breaking out over another figure or lettering (character.breakout-invades); a crowded landing over 10% covered (character.breakout-crowded); the head leaving its own cut; more than two on a page (character.breakout-too-many); breaking back over an already-read cut",
    },
]


def _reading_order(row: dict, reading: str) -> list[int]:
    boxes = row.get("bboxes") or []
    if not boxes:
        return list(range(1, int(row.get("panels") or 0) + 1))
    rtl = reading != "ltr"

    def band(b):
        return round(float(b[1]) / 0.2)

    ordered = sorted(boxes, key=lambda b: (band(b), -(float(b[0])) if rtl else float(b[0])))
    return [i + 1 for i in range(len(ordered))]


def layout_patterns(panel_count: int | None = None,
                    orientation: str | None = None,
                    page_type: str | None = None,
                    reading: str = "rtl") -> list[dict]:
    out = []
    for row in build.layout_index():
        if panel_count is not None and int(row.get("panels") or 0) != int(panel_count):
            continue
        if orientation and row.get("orientation") != orientation:
            continue
        if page_type and page_type not in (row.get("page_types") or []):
            continue
        out.append({
            "id": row.get("id"),
            "panels": int(row.get("panels") or 0),
            "orientation": row.get("orientation"),
            "dominant_n": int(row.get("dominant_n") or 0),
            "dominant_share": row.get("dominant_share"),
            "shares": row.get("shares"),
            "equal": bool(row.get("equal")),
            "strip": bool(row.get("strip")),
            "diagonal": bool(row.get("diagonal")),
            "origin": row.get("origin"),
            "page_types": row.get("page_types") or [],
            "reading_order": _reading_order(row, reading),
        })
    return out


def pattern_pool(panel_count: int | None = None,
                 orientation: str | None = None,
                 page_type: str | None = None,
                 reading: str = "rtl") -> dict:
    layouts = layout_patterns(panel_count, orientation, page_type, reading)
    return {
        "layouts_count": len(layouts),
        "layouts": layouts,
        "staging": STAGING_PATTERNS,
        "note": (
            "Layout patterns are the shipped reference catalog arrangements "
            "(searchable here by count/orientation/page type); staging "
            "patterns are distilled entity arrangements to adapt, not to "
            "copy blindly - the validator still judges the result."
        ),
    }
