"""Page units.

The canonical page space is a ratio: x in [0, 1] left to right, y in [0, 1]
top to bottom, so the centre of a page is (0.5, 0.5) whatever the canvas tier.
Nothing below the final prompt stores or compares pixels. `to_px` and
`tier_size` are the prompt/render boundary; a validator never calls them.
"""

from __future__ import annotations

# mirrored from manga-craft/templates/layouts.json. Used only to turn a ratio
# box into a pixel box for the compiled prompt or the renderer.
TIER_SIZES: dict[str, tuple[int, int]] = {
    "S": (704, 992),
    "M": (992, 1408),
    "L": (1248, 1760),
    "XL": (1408, 1984),
}

EPS = 1e-6

# The page is not square: a y ratio is a share of the page height while an x
# ratio is a share of its width. Any measure that compares the two axes (an
# aspect, a head circle, a type size's line height) converts through this
# proportion. It is the page's shape, not a pixel size: every tier shares it.
PAGE_ASPECT = 1408.0 / 992.0


def aspect(box: list[float]) -> float:
    """Width over height of a ratio box, measured in the page's real shape."""
    w = max(0.0, float(box[2]) - float(box[0]))
    h = max(0.0, float(box[3]) - float(box[1])) * PAGE_ASPECT
    return w / h if h > 0 else 0.0


def tier_size(tier: str, default: str = "M") -> tuple[int, int]:
    return TIER_SIZES.get(str(tier or default), TIER_SIZES[default])


def is_ratio_conti(conti: dict) -> bool:
    return str(conti.get("units") or "") == "ratio"


def require_ratio(conti: dict, where: str = "conti") -> None:
    """Refuse a legacy pixel conti instead of silently mixing its units.

    Ratio is the canonical schema. A conti without `units: "ratio"` stores
    pixel boxes; feeding it into ratio geometry would corrupt it (or compile a
    prompt hundreds of pages off-canvas), so it fails loudly and the caller
    reports `conti.units` rather than writing a wrong box.
    """
    if not is_ratio_conti(conti):
        raise ValueError(
            f"{where} stores pixel boxes (units is not 'ratio') - migrate the "
            "conti to page ratios before building, authoring or measuring it"
        )


def to_ratio(box: list[float], width: float, height: float) -> list[float]:
    """[x1,y1,x2,y2] in page pixels -> the same box in page ratios."""
    w = float(width) or 1.0
    h = float(height) or 1.0
    return [round(float(box[0]) / w, 6), round(float(box[1]) / h, 6),
            round(float(box[2]) / w, 6), round(float(box[3]) / h, 6)]


def to_px(box: list[float], width: float, height: float) -> list[float]:
    """[x1,y1,x2,y2] in page ratios -> page pixels. Prompt/render boundary only."""
    return [round(float(box[0]) * float(width), 2),
            round(float(box[1]) * float(height), 2),
            round(float(box[2]) * float(width), 2),
            round(float(box[3]) * float(height), 2)]


def area(box: list[float]) -> float:
    """Area in page-ratio units (a share of the page, not pixels)."""
    return max(0.0, float(box[2]) - float(box[0])) * \
        max(0.0, float(box[3]) - float(box[1]))


def overlap(a: list[float], b: list[float]) -> float:
    x = min(float(a[2]), float(b[2])) - max(float(a[0]), float(b[0]))
    y = min(float(a[3]), float(b[3])) - max(float(a[1]), float(b[1]))
    return max(0.0, x) * max(0.0, y)


def cx(box: list[float]) -> float:
    return (float(box[0]) + float(box[2])) / 2


def cy(box: list[float]) -> float:
    return (float(box[1]) + float(box[3])) / 2


def font_ratio(font_px: float, width: float) -> float:
    """A pixel type size -> a page-ratio type size (type is a width measure)."""
    return round(float(font_px) / (float(width) or 1.0), 6)


def font_px(ratio: float, width: float) -> float:
    """A page-ratio type size -> pixels, at the prompt/render boundary."""
    return round(float(ratio) * float(width), 2)


def same(box_a: list[float], box_b: list[float], tol: float = 1e-4) -> bool:
    return all(abs(float(a) - float(b)) <= tol for a, b in zip(box_a, box_b))
