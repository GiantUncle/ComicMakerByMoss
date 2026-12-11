"""Cut composition: where the people stand and where the lettering sits.

A manga cut is not a box with an icon in the middle and a balloon on top. It is
a framed view: the shot decides how much of a body is in frame, the eyeline
decides which side the subject occupies and which side is left open, and the
speaker decides which free area the balloon goes into. This module turns the
conti's own fields (shot, angle, eyeline, anchor_of, characters, speaker) into
geometry, so nothing is invented that the cut did not already say.

Two independent results:

    figure_slots(cut, panel_box)   -> body boxes (a figure may overflow the
                                      frame; the frame crops it - that is the
                                      shot, not a mistake)
    place_text(...)                -> a box for one lettering item

The renderer uses these verbatim. It never shrinks words to fit a box and never
grows a box to fit words; an authoring pass may call `place_text` to decide a
box, and after that the box is declaration.
"""

from __future__ import annotations

from typing import Any

from ..units import PAGE_ASPECT

# how much of the panel height the head takes, per shot. A close-up is a head
# that fills the cut; a wide shot is a small body near the floor.
HEAD_FRACTION = {
    "extreme_close": 0.58,
    "close": 0.46,
    "medium_close": 0.33,
    "medium": 0.24,
    "full": 0.15,
    "wide": 0.11,
    "insert": 0.0,
}

# a pictogram's head is 0.34 of its body width (see the renderer), so a body of
# width w has head diameter 0.34w. Keeping the body at 3.4w gives a person.
BODY_RATIO = 3.4
HEAD_OF_BODY = 0.34


def _is_wide(ch: str) -> bool:
    return bool(
        "\u1100" <= ch <= "\u11ff"
        or "\u2e80" <= ch <= "\u9fff"
        or "\u3040" <= ch <= "\u30ff"
        or "\u31f0" <= ch <= "\u31ff"
        or "\uac00" <= ch <= "\ud7af"
        or "\uf900" <= ch <= "\ufaff"
        or "\uff66" <= ch <= "\uff9f"
    )


def glyph_em(text: str) -> float:
    return sum(1.0 if _is_wide(ch) else 0.56 for ch in text)


# --------------------------------------------------------------- figures
def _shot_key(shot: str | None) -> str:
    s = str(shot or "medium").lower()
    if s in HEAD_FRACTION:
        return s
    if s in ("medium_wide", "wide_shot", "establish"):
        return "wide"
    if s in ("extreme wide", "extreme_wide", "aerial"):
        return "wide"
    return "medium"


def figure_slots(cut: dict, panel_box: list[float],
                 reading: str = "rtl") -> list[dict[str, Any]]:
    """Who is in the cut and where their body sits in the frame.

    `x/y/w/h` is the FULL body box, which may extend past the cut: the panel
    clips it. The head lands where the shot says, so a close-up reads as a
    close-up instead of a small centred doll.
    """
    ids = [str(c) for c in cut.get("characters") or [] if isinstance(c, str)]
    if not ids:
        return []
    shot = _shot_key(cut.get("shot"))
    frac = HEAD_FRACTION.get(shot, 0.24)
    if frac <= 0:
        return []

    px, py, px2, py2 = [float(v) for v in panel_box]
    pw, ph = px2 - px, py2 - py
    if pw <= 0 or ph <= 0:
        return []
    # a cut height in width-units: body lengths are compared across axes
    ph_x = ph * PAGE_ASPECT
    anchor = str(cut.get("anchor_of") or ids[0])
    if anchor not in ids:
        anchor = ids[0]
    eye = cut.get("eyeline") or {}
    direction = str(eye.get("dir") or "").lower()
    subject = str(eye.get("subject") or anchor)
    facing = "right" if direction == "right" else "left" if direction == "left" else "front"

    # the figure sits on the side the cut is read from, leaving the far side
    # for the reply: RTL starts on the right, LTR on the left. The gaze
    # (`facing`) is separate - it says where the character looks, not where
    # the page is read from.
    subject_left = reading == "ltr"
    if direction not in ("left", "right"):
        subject_left = reading == "ltr"
    near = 0.34 if subject_left else 0.66
    far = 1.0 - near

    def body(head_frac: float, top_frac: float) -> tuple[float, float, float]:
        head_d = head_frac * ph_x
        w = head_d / HEAD_OF_BODY
        h = w * BODY_RATIO
        top = py + ph * top_frac
        return w, h / PAGE_ASPECT, top

    k = len(ids)
    slots: list[dict[str, Any]] = []
    if k == 1:
        w, h, top = body(frac, 0.20 if shot in ("close", "extreme_close") else 0.14)
        cx = px + pw * (near if facing != "front" else 0.5 + (-0.12 if subject_left else 0.12))
        slots.append({
            "id": ids[0], "x": cx - w / 2, "y": top, "w": w, "h": h,
            "crop": shot, "facing": facing, "depth": 1.0,
        })
        return [_round(s) for s in _stage(slots, cut, panel_box)]

    # two or more: the anchor is the foreground figure on its eyeline side; the
    # rest stand further off, smaller and slightly higher in the frame
    order = [anchor] + [c for c in ids if c != anchor]
    for i, cid in enumerate(order):
        if i == 0:
            w, h, top = body(frac, 0.18 if shot in ("close", "extreme_close") else 0.16)
            cx = px + pw * near
            depth, f = 1.0, facing
        elif i == 1:
            w, h, top = body(frac * 0.82, 0.19)
            # the second figure faces the first
            cx = px + pw * far
            depth, f = 0.85, "left" if facing == "right" else "right" if facing == "left" else "front"
        else:
            w, h, top = body(frac * 0.72, 0.22)
            cx = px + pw * (0.5 + (i - 2) * 0.22 * (1 if subject_left else -1))
            depth, f = 0.7, "front"
        slots.append({
            "id": cid, "x": cx - w / 2, "y": top, "w": w, "h": h,
            "crop": shot, "facing": f, "depth": depth,
        })
    # far figures draw first so the anchor overlaps them
    slots.sort(key=lambda s: s["depth"])
    return [_round(s) for s in _stage(slots, cut, panel_box)]


def _stage(slots: list[dict], cut: dict, panel_box: list[float]) -> list[dict]:
    """Apply the cut's structured `figures` staging, when it has one.

    Each entry is {id, slot, depth, crop, facing, expression, breakout} -
    the same data the prompt caption is rendered from, so the box the
    lettering avoids and the words that describe it cannot disagree. A
    missing field keeps the shot/eyeline default. `expression` is the face
    the beat asks for (neutral | smile | surprised | angry | sad | shy);
    it changes no box, only how the face is drawn and captioned.
    `breakout: true` declares the figure breaks its panel frame into the
    neighbouring empty space; the direction is derived from where the body
    box crosses the frame, never declared.
    """
    staged = {str(f.get("id")): f for f in cut.get("figures") or []
              if isinstance(f, dict) and f.get("id")}
    if not staged:
        return slots
    px, py, px2, py2 = [float(v) for v in panel_box]
    pw, ph = px2 - px, py2 - py
    SLOT = {"left": 0.30, "center": 0.5, "right": 0.70}
    for s in slots:
        f = staged.get(s["id"]) or {}
        if f.get("facing") in ("left", "right", "front"):
            s["facing"] = f["facing"]
        if f.get("expression") in ("neutral", "smile", "surprised",
                                    "angry", "sad", "shy"):
            s["expression"] = f["expression"]
        if f.get("breakout") is True:
            s["breakout"] = True
        if isinstance(f.get("depth"), (int, float)):
            s["depth"] = float(f["depth"])
        if f.get("crop"):
            hf = HEAD_FRACTION.get(_shot_key(f["crop"]), 0.0)
            if hf > 0:
                cx = s["x"] + s["w"] / 2
                s["w"] = hf * ph * PAGE_ASPECT / HEAD_OF_BODY
                s["h"] = s["w"] * BODY_RATIO / PAGE_ASPECT
                s["x"] = cx - s["w"] / 2
                s["crop"] = _shot_key(f["crop"])
        slot = str(f.get("slot") or "")
        if slot in SLOT:
            cx = s["x"] + s["w"] / 2
            s["x"] += px + pw * SLOT[slot] - cx
    slots.sort(key=lambda s: s["depth"])
    return slots


def head_box(slot: dict) -> list[float]:
    """The face within the head, for keeping lettering off it.

    A balloon over someone's hair is ordinary manga; a balloon over the eyes,
    nose and mouth is not. This is the face region - narrower and lower than
    the whole skull - so placement and the validator agree on what "covering a
    face" means.
    """
    cx = slot["x"] + slot["w"] / 2
    r = slot["w"] * HEAD_OF_BODY / 2
    return [cx - r * 0.62, slot["y"] + r * 0.75 / PAGE_ASPECT,
            cx + r * 0.62, slot["y"] + r * 1.9 / PAGE_ASPECT]


def _round(slot: dict) -> dict:
    out = dict(slot)
    for key in ("x", "y", "w", "h", "depth"):
        out[key] = round(float(out[key]), 6)
    return out


# --------------------------------------------------------------- lettering
def wrap_text(text: str, font: float, max_w: float) -> tuple[list[str], float]:
    """Wrap to `max_w` at a FIXED font size. Never returns a smaller font.

    The break is always a word boundary: a line is lowered at a space (or a
    comma followed by one) and a word is never cut in the middle. A word that
    is wider than the line stays whole - an overflow is visible and reported,
    a broken word is not readable at all. A run with no spaces at all (CJK)
    can only be broken between characters, so it is.
    """
    limit = max(1.0, max_w / font)
    lines: list[str] = []
    for src in str(text).split("\n"):
        src = src.rstrip()
        if not src.strip():
            continue
        if " " in src or "\u3000" in src:
            cur = ""
            for word in src.replace("\u3000", " ").split(" "):
                if not word:
                    continue
                # a CJK run has no spaces inside it: when one "word" is wider
                # than the line (Japanese, or a long Korean phrase), break it
                # between characters - otherwise the balloon is sized past its
                # declared box and the words overflow the carrier
                if glyph_em(word) > limit and any(_is_wide(ch) for ch in word):
                    if cur:
                        lines.append(cur)
                        cur = ""
                    pieces: list[str] = []
                    buf = ""
                    for ch in word:
                        if buf and glyph_em(buf + ch) > limit:
                            pieces.append(buf)
                            buf = ch
                        else:
                            buf += ch
                    if buf:
                        pieces.append(buf)
                    lines.extend(pieces[:-1])
                    cur = pieces[-1] if pieces else ""
                    continue
                cand = word if not cur else f"{cur} {word}"
                if cur and glyph_em(cand) > limit:
                    lines.append(cur)
                    cur = word
                else:
                    cur = cand
            if cur:
                lines.append(cur)
        else:
            cur = ""
            for ch in src:
                if cur and glyph_em(cur + ch) > limit:
                    lines.append(cur)
                    cur = ch
                else:
                    cur += ch
            if cur:
                lines.append(cur)
    lines = [ln.rstrip() for ln in lines if ln.strip()] or [""]
    widest = max(glyph_em(ln) for ln in lines) * font
    return lines, min(widest, max_w)


def wrap_to_lines(text: str, font: float, max_w: float, target: int) -> list[str]:
    """Wrap so the result has exactly `target` lines (all languages agree).

    A shorter language is wrapped narrower until it reaches the same line
    count, so the prompt's box and its `lines` stay in step across ko/en/ja.
    Among the widths that reach `target` lines it prefers the break that does
    not leave punctuation alone on the last line, and then the most even one.
    """
    lines, _ = wrap_text(text, font, max_w)
    if target <= 1:
        return lines
    if len(lines) == target:
        return lines
    if len(lines) > target:
        return lines          # never drop words to hit a count
    lo = font * 1.2
    best: tuple[float, list[str]] | None = None
    # steps finer than one character: a 5-line window can be narrower than a
    # coarse sample, and a missed window would leave the languages unequal
    steps = max(8, int((max_w - lo) / max(1.0, font * 0.25)))
    for i in range(steps + 1):
        width = max_w - (max_w - lo) * i / steps
        cand, _ = wrap_text(text, font, width)
        if len(cand) != target:
            continue
        last = cand[-1].strip()
        lonely_punct = bool(last) and all(_is_punct(ch) for ch in last)
        balance = min(len(ln.strip()) for ln in cand)
        score = (0 if lonely_punct else 10) + balance * 0.05
        if best is None or score > best[0]:
            best = (score, cand)
    if best is not None:
        return best[1]
    # no width lands on the count: lower the longest line at a word boundary
    # (the last space, or a comma), never through a word
    cand = list(lines)
    while len(cand) < target:
        i = max(range(len(cand)), key=lambda k: len(cand[k]))
        line = cand[i]
        cut = line.rfind(" ")
        if cut < 1:
            for j in range(len(line) - 1, 0, -1):
                if line[j] in ",，、":
                    cut = j + 1
                    break
        if cut < 1:
            break
        cand[i:i + 1] = [line[:cut].rstrip(), line[cut:].lstrip()]
    return cand


def _is_punct(ch: str) -> bool:
    return ch in ".,!?…·、。！？\"'’”)]-—"


def text_size(text: str, font: float, max_w: float, max_h: float) -> tuple[float, float, list[str]]:
    lines, w = wrap_text(text, font, max_w)
    pad = font * 0.55
    h = min(max_h, len(lines) * font * 1.3 / PAGE_ASPECT + pad * 2 / PAGE_ASPECT)
    return w + pad * 2, h, lines


def _overlap(a: list[float], b: list[float]) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return max(0.0, w) * max(0.0, h)


def _area(a: list[float]) -> float:
    return max(0.0, a[2] - a[0]) * max(0.0, a[3] - a[1])


def _contains(shape: str, w: float, h: float, bw: float, bh: float) -> bool:
    """Is a w x h block fully inside a carrier of bw x bh?

    `ellipse` is the true oval (an inscribed rectangle is 1/sqrt(2) of it);
    `round` is the rounded speech balloon, a squircle whose corners are cut
    by a quarter circle of radius min(bw, bh)/4.
    """
    if bw <= 0 or bh <= 0 or w > bw or h > bh:
        return False
    if shape == "ellipse":
        return (w / bw) ** 2 + (h / bh) ** 2 <= 1.0 + 1e-6
    # a "round" speech balloon is a rounded rectangle: its words use the box's
    # full width and height, and only the corners are clipped. Requiring a
    # full rectangle to sit inside the corner radius inflated every balloon to
    # the cut's full width (a wide pancake that could only be centred), so the
    # box itself is the containment test.
    return True


def fit_size(panel_box: list[float], texts: list[str], kind: str, font: float,
             bubble: str = "round", narrow: float = 1.0) -> tuple[float, float, float]:
    """Declared carrier size for a set of language variants, at a FIXED font.

    The box is made once, wide enough for the longest variant and tall enough
    for the most lines, so every language fits the same declared carrier. The
    usable text width is returned too: the authoring pass wraps each language
    to it, and those line breaks are what the prompt carries.
    """
    px, py, px2, py2 = [float(v) for v in panel_box]
    pw, ph = px2 - px, py2 - py
    ph_x = ph * PAGE_ASPECT
    m = max(14.0 / 992.0, ph_x * 0.025)
    if kind == "sfx":
        font = font * 1.6
    pad = font * 0.45
    round_carrier = kind in ("dialogue", "thought")
    # only a deliberately oval balloon inscribes 1/sqrt(2) of its box; a
    # "round" balloon is a squircle, whose corners are cut by a quarter circle,
    # so its words use much more of the declared box. Treating every balloon as
    # an ellipse inflated it to the full cut width - a wide pancake that could
    # only sit in the middle, which is exactly what the centre rule forbids.
    # the carrier's declared box is the text area; a "round"/"oval"/"rect"
    # speech balloon all use the same squircle carrier here. Only a deliberate
    # oval would need the inscribed-rectangle test, and that inflated long
    # lines to full width - so the box itself is the measure.
    shape = "round"
    max_w = pw - m * 2
    max_h = ph_x * (0.92 if kind == "narration" else (0.90 if round_carrier else 0.75))
    if kind == "sfx":
        usable = max_w * 0.5 - pad * 2
    elif kind == "narration":
        # a caption hugs one edge like any other carrier: a box as wide as the
        # cut can only sit in the middle. The narrower measure wraps it.
        usable = max_w * 0.72 - pad * 2
    else:
        usable = max_w * 0.80 - pad * 2
    usable = max(font * 2, usable)
    # a narrower measure gives a narrower balloon: the caller asks for it when
    # a wide carrier would have no side to sit on
    usable *= narrow
    all_lines = [wrap_text(t, font, usable)[0] for t in texts]
    widest = max(glyph_em(ln) for lines in all_lines for ln in lines) * font
    tallest = max(len(lines) for lines in all_lines) * font * 1.3
    # the carrier is declared around the words, never the words inside a
    # carrier that is too small: if even the widest allowed box cannot hold
    # them at this size, say so (0) and let the caller try a smaller size
    need_w = widest + pad * 2
    need_h = tallest + pad * 2
    if need_w > max_w or need_h > max_h:
        return 0.0, 0.0, usable
    w, h = need_w, need_h
    for _ in range(60):
        if _contains(shape, need_w, need_h, w, h):
            break
        if w >= max_w and h >= max_h:
            return 0.0, 0.0, usable
        w = min(max_w, w * 1.04)
        h = min(max_h, h * 1.04)
    return w, h / PAGE_ASPECT, min(widest, usable)


def place_box(
    panel_box: list[float],
    figures: list[dict],
    w: float,
    h: float,
    kind: str,
    reading: str = "rtl",
    placed: list[list[float]] | None = None,
    speaker: str | None = None,
    allow_blocked: bool = False,
    page_box: list[float] | None = None,
    stack: list[list[float]] | None = None,
    first_text: bool = False,
    multi_text: bool = False,
    object_cut: bool = False,
) -> list[int] | None:
    """Place a carrier of a known size in the cut's free area.

    `page_box` is the canvas: a carrier may straddle a gutter, but never the
    page edge (a balloon drawn off the page is lost).
    """
    placed = placed or []
    page = [float(v) for v in (page_box or [-1e9, -1e9, 1e9, 1e9])]

    def on_page(box: list[float]) -> bool:
        return (box[0] >= page[0] - 0.0005 and box[1] >= page[1] - 0.0005
                and box[2] <= page[2] + 0.0005 and box[3] <= page[3] + 0.0005)
    px, py, px2, py2 = [float(v) for v in panel_box]
    pw, ph = px2 - px, py2 - py
    # margins are isotropic: one length on both axes
    mx = max(14.0 / 992.0, pw * 0.025)
    my = mx / PAGE_ASPECT
    cy = (py + py2) / 2
    if object_cut:
        # the object keeps the centre; the carrier sits to one side at the
        # object's height, never above or below it
        x1 = px + mx if reading != "ltr" else px + pw - mx - w
        y1 = max(py + my, min(cy - h / 2, py + ph - my - h))
        return [round(x1, 6), round(y1, 6), round(x1 + w, 6), round(y1 + h, 6)]
    heads = [head_box(f) for f in figures]

    sp_head = None
    for f in figures:
        if speaker and f.get("id") == speaker:
            sp_head = head_box(f)
            break

    # the side the balloon aims for: the looking room stays open, so it goes
    # opposite the subject's gaze (the speaker when named, else the anchor).
    # With no figure the text is the only content and follows the reading
    # entry (top-right for rtl, top-left for ltr) - that is the only case
    # where reading direction alone decides the side.
    subj = next((f for f in figures if speaker and f.get("id") == speaker), None)
    if subj is None and figures:
        subj = figures[0]
    look = str((subj or {}).get("facing") or "")
    if figures:
        # any figure in the cut: the carrier sits on the reading-end side
        # (left for RTL), whichever way the figure looks
        side = 0.22 if reading != "ltr" else 0.78
    elif look == "right":
        side = 0.22
    elif look == "left":
        side = 0.78
    # no side flip for a second carrier: two balloons sit in one column,
    # stacked downward, so the line still ends on the reading-end side
    if multi_text:
        # two carriers in one cut read right -> left: the first starts on the
        # reading-start side, the second below it on the reading-end side
        first_side = 0.78 if reading != "ltr" else 0.22
        later_side = 0.22 if reading != "ltr" else 0.78
        side = first_side if first_text else later_side
    elif subj is not None:
        hb = head_box(subj)
        side = 0.22 if (hb[0] + hb[2]) / 2 > px + pw / 2 else 0.78
    else:
        side = 0.78 if reading != "ltr" else 0.22
    if kind == "narration":
        edge_right = reading != "ltr"
        options = [px + pw - mx - w, px + mx] if edge_right else [px + mx, px + pw - mx - w]
        best_x, best_hit = options[0], None
        for x1 in options:
            hit = sum(_overlap([x1, py + my, x1 + w, py + my + h], hb) for hb in heads)
            if best_hit is None or hit < best_hit:
                best_x, best_hit = x1, hit
        x1 = best_x
        if page_box is not None:
            x1 = max(page[0], min(x1, page[2] - w))
        y1 = py + my
        for hb in heads:
            if _overlap([x1, y1, x1 + w, y1 + h], hb) > 0:
                y1 = max(y1, hb[3] + my * 0.4)
        for q in placed:
            if _overlap([x1, y1, x1 + w, y1 + h], q) > 0:
                y1 = q[3] + my * 0.5
        y1 = min(y1, py + ph - my - h)
        return [round(x1, 6), round(y1, 6), round(x1 + w, 6), round(y1 + h, 6)]
    if kind == "sfx":
        x1 = px + mx if reading != "ltr" else px + pw - mx - w
        if page_box is not None:
            x1 = max(page[0], min(x1, page[2] - w))
        y1 = py + ph - my - h
        for q in placed:
            if _overlap([x1, y1, x1 + w, y1 + h], q) > 0:
                y1 = q[1] - h - my * 0.5
        y1 = max(y1, py + my)
        return [round(x1, 6), round(y1, 6), round(x1 + w, 6), round(y1 + h, 6)]

    rows = [py + my + (ph - h - my * 2) * i / 4 for i in range(5)]
    cols = [px + mx + (pw - w - mx * 2) * i / 4 for i in range(5)]
    # pack against what is already there: a box can start right below one that
    # is already placed, or right above it, and a carrier can hug a cut's edge
    rows += [py + my, py + ph - my - h]
    cols += [px + mx, px + pw - mx - w]
    # ...and it may straddle the border: lettering over the gutter between two
    # cuts is ordinary manga, so a box is not forced inside the frame
    cols += [px - w * 0.4, px + pw - w * 0.6]
    rows += [py - h * 0.3, py + ph - h * 0.7]
    for q in placed:
        rows += [q[3] + my * 0.6, q[1] - my * 0.6 - h]
    for hb in heads:
        rows += [hb[3] + my * 0.3, hb[1] - my * 0.3 - h]
    rows = sorted({round(v, 6) for v in rows
                   if py - h * 0.35 <= v <= py + ph - h * 0.65})
    cols = sorted({round(v, 6) for v in cols
                   if px - w * 0.45 <= v <= px + pw - w * 0.55})
    # reading order inside a cut is top to bottom: a line is read after the
    # face that speaks it and after the line above it, so it is placed below
    # them, never above.
    if sp_head is not None:
        below = [v for v in rows if v + h >= sp_head[3] - 0.002]
        if below:
            rows = below
    if stack:
        floor = max(q[3] for q in stack)
        below = [v for v in rows if v >= floor + my]
        if below:
            rows = below
    best: tuple[float, float, float] | None = None
    fallback: tuple[float, float, float] | None = None
    for y1 in rows:
        for x1 in cols:
            box = [x1, y1, x1 + w, y1 + h]
            if (x1 < px - w * 0.45 or x1 + w > px + pw + w * 0.45
                    or y1 < py - h * 0.35 or y1 + h > py + ph + h * 0.35):
                continue
            if page_box is not None and not on_page([x1, y1, x1 + w, y1 + h]):
                continue
            score = 0.0
            # a carrier sits high in the cut when it can
            score -= ((y1 - py) / ph) * 8
            # ...on the side that keeps the looking room open, never centred
            x_rel = ((x1 + w / 2) - px) / pw
            score -= abs(x_rel - side) * 26
            # and near the mouth it belongs to: a short tail beats a long one
            if sp_head is not None:
                score -= abs((x1 + w / 2) - (sp_head[0] + sp_head[2]) / 2) / pw * 6
            for q in placed:
                if _overlap(box, q) > 0.02 * _area(box):
                    score -= 1e6
                if abs(((q[0] + q[2]) / 2) - (x1 + w / 2)) < pw * 0.06:
                    # two boxes in one column read as a single stack unless
                    # they are clearly apart: the closer, the worse
                    gap = max(0.0, max(y1, q[1]) - min(y1 + h, q[3]))
                    short = min(h, q[3] - q[1])
                    score -= 30 * max(0.0, 1.0 - gap / max(0.000001, short * 2))
            for hb in heads:
                if _overlap(box, hb) > 0:
                    score -= 1e6
            # the looking room stays open: a balloon at face height on the
            # side the subject gazes into reads as blocking the view
            for f in figures:
                hb = head_box(f)
                look = str(f.get("facing") or "")
                in_band = y1 < hb[3] and y1 + h > hb[1]
                if not in_band:
                    continue
                if look == "right":
                    blocked = max(0.0, min(x1 + w, px + pw) - max(x1, hb[2]))
                elif look == "left":
                    blocked = max(0.0, min(x1 + w, hb[0]) - x1)
                else:
                    continue
                span = min(y1 + h, hb[3]) - max(y1, hb[1])
                score -= 60 * (blocked * span) / max(0.000001, _area(box))
            if (y1 - py) / ph > 0.6 and kind == "dialogue":
                score -= 8
            if best is None or score > best[0]:
                best = (score, x1, y1)
            if fallback is None or score > fallback[0]:
                fallback = (score, x1, y1)
    if best is None or best[0] <= -1000:
        if not allow_blocked:
            return None
        best = fallback
    if best is None:
        return None
    _, x1, y1 = best
    return [round(x1, 6), round(y1, 6), round(x1 + w, 6), round(y1 + h, 6)]


def author_box(
    panel_box: list[float],
    figures: list[dict],
    variants: list[str],
    kind: str,
    reading: str = "rtl",
    placed: list[list[float]] | None = None,
    speaker: str | None = None,
    font: float = 22.0 / 992.0,
    strict: bool = False,
    floor: float = 12.0 / 992.0,
    bubble: str = "round",
    narrow: float = 1.0,
    page_box: list[float] | None = None,
    stack: list[list[float]] | None = None,
    first_text: bool = False,
    multi_text: bool = False,
    object_cut: bool = False,
) -> tuple[float, list[int] | None, float]:
    """Largest readable type whose box still has a free slot in the cut.

    Tries down from `font` to `floor` (the readable floor by default). It
    never goes below the floor and never moves an existing
    box: if nothing fits, it reports the tightest honest box so
    `item.text-too-small` can be raised.

    With `strict`, only `font` is tried and `None` is returned when the cut has
    no free slot at that size. The panel authoring pass uses this to pick one
    type size for a whole cut instead of silently shrinking a single balloon.
    """
    usable = 1.0
    size = font
    step = max(font * 0.09, 1e-9)
    while size >= floor - 1e-9:
        w, h, usable = fit_size(panel_box, variants, kind, size, bubble, narrow)
        if w <= 0:
            # the cut cannot hold these words at this size: try smaller
            if strict:
                return size, None, usable
            size -= step
            continue
        box = place_box(panel_box, figures, w, h, kind, reading, placed, speaker,
                        page_box=page_box, stack=stack,
                        first_text=first_text, multi_text=multi_text,
                        object_cut=object_cut)
        if box is not None:
            return size, box, usable
        if strict:
            return size, None, usable
        size -= step
    # Nothing at or above the readable floor fits. Never force the balloon
    # into the cut: no box means no text item, and the validator reports the
    # cut as too small for its words. The fix is a bigger cut or shorter text.
    return floor, None, usable


def place_text(
    panel_box: list[float],
    figures: list[dict],
    text: str,
    kind: str,
    reading: str = "rtl",
    font: float = 22.0 / 992.0,
    index: int = 0,
    placed: list[list[float]] | None = None,
    speaker: str | None = None,
    both_sides: bool = True,
) -> list[int]:
    """Choose a box for one item from the cut's free areas.

    This is AUTHORING, not rendering: it runs when a box is being decided.
    A declared box is never passed through here. Boxes are scored so two
    balloons in one cut do not stack in a centre column, do not cover a face,
    and do not cover each other; narration hugs the reading-side edge, sfx the
    far corner.
    """
    _, box, _ = author_box(
        panel_box, figures, [text], kind, reading, placed, speaker, font
    )
    return box

