"""One issue shape for every validator.

The stage validators, the episode checker and the UI all speak this shape:
`level`, `code`, `where`, `message`, plus the derived `page` and `domain`.
The UI never parses `where` again; `verify_run` adds the fields once, on the
way out.
"""

from __future__ import annotations

import re
from typing import Any

DOMAINS = (
    "layout", "lettering", "flow", "composition", "objects", "captions",
    "art", "prompt", "plan", "conti", "system",
)

# Two boxes overlap "for real" only when the intersection is both large enough
# in the space's own area unit and a meaningful share of the smaller box.
# A page-ratio check passes RATIO_OVERLAP; a prompt check (pixels) keeps the
# pixel floor. Shared by every caller so a stage check and an episode check
# cannot disagree.
OVERLAP_ABS = 400.0        # px², prompt items only
RATIO_OVERLAP = 0.0003     # page-area share, conti boxes
OVERLAP_FRACTION = 0.02

_DOMAIN_BY_PREFIX = {
    "layout.": "layout",
    "episode.near-duplicate-layout": "layout",
    "text.": "lettering",
    "flow.": "flow",
    "comp.": "composition",
    "cut.orphan": "objects",
    "caption.": "captions",
    "art.": "art",
    "prompt.": "prompt",
    "plan.": "plan",
    "conti.": "conti",
    "verify.": "system",
}


def issue(level: str, code: str, where: str, message: str,
          page: int | None = None, domain: str | None = None,
          panel: int | None = None, ref: str | None = None,
          data: dict[str, Any] | None = None) -> dict:
    """One rule violation, in the shape every consumer reads."""
    out = {
        "level": level,
        "code": code,
        "where": where,
        "message": message,
        "page": page if page is not None else page_of(where),
        "domain": domain or domain_of(code),
    }
    if panel is not None:
        out["panel"] = panel
    if ref:
        out["ref"] = ref
    if data:
        out["data"] = data
    return out


def page_of(where: str) -> int | None:
    text = str(where or "")
    m = re.search(r"\bpage[-\s](\d+)", text)
    if m:
        return int(m.group(1))
    m = re.search(r"\bp(\d+)(?:-|\b)", text)
    if m:
        return int(m.group(1))
    return None


def domain_of(code: str) -> str:
    text = str(code or "")
    for prefix, domain in _DOMAIN_BY_PREFIX.items():
        if text.startswith(prefix):
            return domain
    return "conti"


def enrich(issues: list[dict]) -> list[dict]:
    """Fill `page`/`domain` on issues that predate the structured shape."""
    for i in issues:
        if "page" not in i:
            i["page"] = page_of(i.get("where", ""))
        if "domain" not in i:
            i["domain"] = domain_of(i.get("code", ""))
    return issues


def errors(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("level") == "error"]


def warnings(issues: list[dict]) -> list[dict]:
    return [i for i in issues if i.get("level") != "error"]


# --------------------------------------------------------------- box geometry
def overlap(a: list[float], b: list[float]) -> float:
    x = min(a[2], b[2]) - max(a[0], b[0])
    y = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, x) * max(0.0, y)


def area(box: list[float]) -> float:
    return max(0.0, box[2] - box[0]) * max(0.0, box[3] - box[1])


def encloses(outer: list[float], inner: list[float]) -> bool:
    """True when `inner` sits entirely inside a strictly larger `outer`."""
    return (
        area(outer) > area(inner)
        and outer[0] <= inner[0] and outer[1] <= inner[1]
        and outer[2] >= inner[2] and outer[3] >= inner[3]
    )


def is_inset(a: list[float], b: list[float]) -> bool:
    """A declared inset: one panel floats inside another. The one legal overlap."""
    return encloses(a, b) or encloses(b, a)


def overlaps_matter(a: list[float], b: list[float],
                    abs_floor: float = RATIO_OVERLAP) -> bool:
    """True when two boxes overlap by more than noise.

    The default floor is the page-ratio one, because ratios are the canonical
    space. A check on a compiled prompt (pixels) must pass `OVERLAP_ABS`
    explicitly, so a pixel floor can never silently disable a ratio check.
    """
    hit = overlap(a, b)
    if hit <= 0:
        return False
    smallest = min(area(a), area(b))
    return hit > abs_floor and hit > smallest * OVERLAP_FRACTION
