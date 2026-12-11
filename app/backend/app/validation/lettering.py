"""Lettering rules: boxes over figures, readable floor, no carrier lost."""

from __future__ import annotations

import re

from .. import units
from ..stages import build, compose
from .issues import area, is_inset, issue, overlap

def _reading(conti: dict, project: dict) -> str:
    return str((conti.get("layout") or {}).get("reading")
               or project.get("reading_direction") or "rtl")


def _figure_heads(conti: dict, project: dict) -> list[dict]:
    """Head zones from the same composition the lettering authoring used.

    Recomputed from the conti, with the same panel content boxes and the same
    shot/eyeline rules as `compose`, so a check can never disagree with the
    placement it is checking.
    """
    heads: list[dict] = []
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    mapping = build.assign_panels(conti, project)
    rd = _reading(conti, project)
    for n, lp in mapping["assigned"].items():
        base = lp.get("content_bbox") or lp.get("bbox")
        for f in compose.figure_slots(cuts.get(n, {}), base, rd):
            heads.append({"panel": n, "id": f["id"], "bbox": compose.head_box(f)})
    return heads


def over_heads(conti: dict, project: dict) -> list[dict]:
    """A balloon or caption sitting on a character's face is a failed page.

    Only heads inside the cut the lettering belongs to count: a face in the
    neighbouring cut is not covered by this balloon. The same pass checks the
    design rules a balloon must keep: it stays out of the looking room and a
    cut carries at most three balloons.
    """
    out: list[dict] = []
    heads = _figure_heads(conti, project)
    mapping = build.assign_panels(conti, project)
    panels = {n: lp.get("bbox") for n, lp in mapping["assigned"].items()}
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    rd = _reading(conti, project)
    # an object cut's subject sits where object_at puts it (center by
    # default, left/right/top/bottom when the layout needs the room); the
    # lettering keeps clear of the object box wherever it is. A centred
    # object additionally pins the lettering to its axis (left/right only).
    for n, lp in mapping["assigned"].items():
        cut = cuts.get(n, {})
        is_object = bool(cut.get("object_at")) or (
            str(cut.get("shot")) == "insert" and not cut.get("characters"))
        if not is_object:
            continue
        base = lp.get("content_bbox") or panels[n]
        cw = float(base[2]) - float(base[0])
        chh = float(base[3]) - float(base[1])
        cx = (float(base[0]) + float(base[2])) / 2
        cy = (float(base[1]) + float(base[3])) / 2
        at = str(cut.get("object_at") or "center")
        from .composition import _diegetic_box, _object_box
        panel_texts = [t for t in conti.get("texts", [])
                       if int(t.get("panel_ref") or 0) == n]
        synth = _object_box(cut, [float(v) for v in base])
        die = _diegetic_box(synth, panel_texts) if synth else None
        if at in ("left", "right", "top", "bottom"):
            zone = die or synth
        else:
            # diegetic lettering on the object is the object: keep clear of
            # its own box, not of the synthetic centre zone
            zone = die or [cx - cw * 0.18, cy - chh * 0.25, cx + cw * 0.18, cy + chh * 0.25]
        for t in conti.get("texts", []):
            if int(t.get("panel_ref") or 0) != n:
                continue
            tb = t.get("bbox")
            if not (isinstance(tb, list) and len(tb) == 4):
                continue
            if str(t.get("kind") or "") in ("sfx", "sign", "title"):
                continue
            if overlap(tb, zone) > 0.15 * area(tb):
                out.append(issue(
                    "error", "text.covers-object", str(t.get("id")),
                    "the lettering covers the object - move it clear of the "
                    "object box (or move the object with object_at)"))
            tcy = (float(tb[1]) + float(tb[3])) / 2
            if at in ("center", "") and abs(tcy - cy) > chh * 0.22:
                out.append(issue(
                    "error", "text.off-object-axis", str(t.get("id")),
                    "the lettering sits above/below the object - it may move "
                    "left or right, not up or down"))
    balloons: dict[int, int] = {}
    balloon_boxes: dict[int, list[tuple[str, list[float]]]] = {}
    load_boxes: dict[int, list[tuple[str, list[float]]]] = {}
    # the page state is the conti itself: the boxes the page draws are the
    # boxes checked here. No separate sheet is consulted, so a stale build
    # can never hide a broken page.
    for i, src in enumerate(conti.get("texts", [])):
        box = src.get("bbox")
        if not (isinstance(box, list) and len(box) == 4):
            continue
        ref = str(src.get("id") or f"texts[{i}]")
        kind = str(src.get("kind") or "").lower()
        declared_n = int(src.get("panel_ref") or 0)
        # A carrier is written for one cut. The author's box is never moved or
        # rejected, but a box that barely touches its own cut (less than 10% of
        # its area) is reported: it is floating in another cut or the gutter.
        if declared_n and declared_n in panels:
            db = panels[declared_n]
            ov = overlap(box, db)
            if ov <= 0 or ov < 0.10 * area(box):
                out.append(issue(
                    "error", "text.outside-own-cut", ref,
                    f"the carrier is not in its cut (panel {declared_n}) - it "
                    "floats in another cut or the gutter"))
        # Text-first: the bubble grows to the words. If that natural bubble is
        # taller than the cut can hold, the page is wrong - the author splits
        # the line at punctuation, never shrinks or clips it.
        if kind != "sfx" and declared_n and declared_n in panels:
            cut = panels[declared_n]
            bodies = [
                " ".join(str(x).strip() for x in (lines or []) if str(x).strip())
                for lines in (src.get("lines") or {}).values()
            ]
            bodies = [b for b in bodies if b.strip()]
            if bodies:
                # type size as a share of the page width, so the same page
                # reads the same at every canvas tier; heights convert through
                # the page's shape. The declared size wins when the page has one.
                font = float(src.get("font") or max(18.0 / 992.0, 1.0 / 48.0))
                if font > 1.0:
                    font = units.font_ratio(font, 992.0)
                bw = float(box[2]) - float(box[0])
                need = 0.0
                for body in bodies:
                    wrapped, _ = compose.wrap_text(
                        body, font, max(font * 2.0, bw - 0.002))
                    need = max(need, len(wrapped) * font * 1.3 / units.PAGE_ASPECT)
                need += font * 0.9 / units.PAGE_ASPECT
                margin = max(14.0 / 1408.0,
                             (float(cut[3]) - float(cut[1])) * 0.025)
                room = (float(cut[3]) - float(cut[1])) - margin * 2
                if need > room + 0.0005:
                    out.append(issue(
                        "error", "text.balloon-too-big", ref,
                        f"the balloon needs ~{need:.0%} of its cut height at "
                        f"the page type but its cut has {room:.0%} - split the "
                        "line at . ? ! ... into two connected balloons (`chain`)"))
        # a balloon around one short line must not be a mostly empty box: the
        # padding is judged from the words the page actually draws. The box has
        # to hold the longest language, so the widest/tallest of the declared
        # wraps is what it may be sized for.
        if kind != "sfx":
            by_lang = src.get("lines") or {}
            text_h = 0.0
            text_w = 0.0
            font = float(src.get("font") or (20.0 / 992.0))
            if font > 1.0:
                font = units.font_ratio(font, 992.0)
            bw = float(box[2]) - float(box[0])
            bh = float(box[3]) - float(box[1])
            for lines in by_lang.values():
                # one utterance is continuous: its height comes from the box
                # width wrapping it, not from the authored line count
                full = " ".join(str(x).strip() for x in (lines or []) if str(x).strip())
                if not full:
                    continue
                wrapped, _ = compose.wrap_text(full, font, max(font * 2.0, bw - 0.002))
                text_h = max(text_h, len(wrapped) * font * 1.3 / units.PAGE_ASPECT)
                text_w = max(text_w, max(compose.glyph_em(x) for x in wrapped) * font)
            if text_h > 0:
                if bh > text_h * 1.75 or bw > text_w * 2.2:
                    out.append(issue(
                        "error", "text.balloon-too-empty", ref,
                        f"the carrier is much larger than its words "
                        f"({bw:.0f}x{bh:.0f} for {text_w:.0f}x{text_h:.0f} of "
                        "text) - tighten the box to the text"))
        # a spoken line is enclosed by a balloon. A dialogue with no balloon
        # is unreadable on the page, whatever the renderer accidentally draws.
        if kind in ("dialogue", "thought", "shout"):
            bubble = str(src.get("bubble") or "").lower()
            if bubble in ("", "none"):
                out.append(issue(
                    "error", "text.dialogue-without-balloon", ref,
                    "a spoken line has no balloon - give it a balloon carrier "
                    "(bubble cannot be 'none')"))
        # a sound effect is drawn on the art: it may cross a face
        sfx = kind == "sfx"
        inside = [n for n, pb in panels.items() if is_inset(box, pb)]
        if inside:
            panel_n = min(inside, key=lambda n: area(panels[n]))
        else:
            # a carrier may straddle a cut's border, or sit in the gutter
            # between two cuts: attribute it to the cut it overlaps most so
            # the face and centre rules keep judging it instead of skipping
            hits = [(overlap(box, pb), n) for n, pb in panels.items()]
            hits = [x for x in hits if x[0] > 0]
            panel_n = max(hits)[1] if hits else None
        if panel_n is not None and str(src.get("kind") or "") in (
                "dialogue", "thought", "shout"):
            balloons[panel_n] = balloons.get(panel_n, 0) + 1
            balloon_boxes.setdefault(panel_n, []).append(
                (ref, [float(v) for v in box]))
        if panel_n is not None and not sfx:
            load_boxes.setdefault(panel_n, []).append(
                (ref, [float(v) for v in box]))
        if sfx:
            # a sound effect is drawn on the art, not inside another text's
            # carrier: an effect under a caption is unreadable on the page
            for other in conti.get("texts", []):
                if str(other.get("kind") or "").lower() == "sfx":
                    continue
                ob = other.get("bbox")
                if not (isinstance(ob, list) and len(ob) == 4):
                    continue
                ox = min(box[2], ob[2]) - max(box[0], ob[0])
                oy = min(box[3], ob[3]) - max(box[1], ob[1])
                if ox > 0 and oy > 0 and ox * oy > 0.02 * area(box):
                    out.append(issue(
                        "error", "text.sfx-under-lettering", ref,
                        f"the sound effect sits under '{other.get('id')}' - "
                        "draw it on the art, clear of lettering"))
                    break
            # an SFX belongs to its source: in an object cut the effect sits
            # with the object (before it or after it in the reading path is
            # fine), but no unrelated entity may intervene between the object
            # and its effect - a narration box or a person's head lying
            # between them separates the sound from what made it.
            if panel_n is not None:
                cut_sfx = cuts.get(panel_n, {})
                if cut_sfx.get("object_at") not in (None, "", "outside"):
                    from .composition import _object_box
                    base_sfx = mapping["assigned"][panel_n].get("content_bbox") or panels[panel_n]
                    ob = _object_box(cut_sfx, [float(v) for v in base_sfx],
                                     [t for t in conti.get("texts", [])
                                      if int(t.get("panel_ref") or 0) == panel_n])
                    if ob:
                        ocx = (ob[0] + ob[2]) / 2
                        scx = (float(box[0]) + float(box[2])) / 2
                        lo_x, hi_x = min(ocx, scx), max(ocx, scx)
                        intervening = []
                        for h in heads:
                            if h["panel"] != panel_n:
                                continue
                            hcx = (float(h["bbox"][0]) + float(h["bbox"][2])) / 2
                            if lo_x < hcx < hi_x:
                                intervening.append(str(h["id"]))
                        for t2 in conti.get("texts", []):
                            if int(t2.get("panel_ref") or 0) != panel_n:
                                continue
                            if str(t2.get("kind") or "").lower() != "narration":
                                continue
                            nb = t2.get("bbox")
                            if isinstance(nb, list) and len(nb) == 4:
                                ncx = (float(nb[0]) + float(nb[2])) / 2
                                if lo_x < ncx < hi_x:
                                    intervening.append(str(t2.get("id")))
                        if intervening:
                            out.append(issue(
                                "error", "flow.sfx-past-other", ref,
                                f"the effect sits beyond {intervening[0]} from its "
                                "object - keep the effect with its source, with "
                                "nothing unrelated between them"))
            continue
        for h in heads:
            if panel_n is not None and h["panel"] != panel_n:
                continue
            # any touch of the face region is an intrusion: a balloon on a
            # chin or a cheek is as unreadable as one over the eyes
            if overlap([float(v) for v in box], h["bbox"]) > 0:
                out.append(issue(
                    "error", "text.covers-figure", ref,
                    f"lettering overlaps {h['id']}'s face in panel {h['panel']}"))
        # a speaker's balloon must not cross over the interlocutor: with the
        # speaker and the other person both in the cut, a balloon placed
        # beyond the other head (farther along the reading direction than
        # them, on the opposite side of them from the speaker) makes the
        # reader meet the wrong person first. The speaker <-> own-balloon
        # order itself is free - either numbering, either side - crossing
        # the other person is not.
        # only the speaker's FIRST balloon in the cut anchors them; later
        # balloons of the same speaker may continue past the interlocutor
        _spk = str(src.get("speaker") or "")
        _first_of_spk = not any(
            str(t2.get("speaker") or "") == _spk
            and int(t2.get("panel_ref") or 0) == panel_n
            and str(t2.get("kind") or "").lower() in ("dialogue", "thought", "shout")
            for t2 in (conti.get("texts") or [])[:i]) if _spk else False
        if (panel_n is not None and _first_of_spk
                and str(src.get("kind") or "").lower() in ("dialogue", "thought", "shout")
                and str(src.get("speaker") or "")):
            spk = str(src.get("speaker"))
            mine = [h for h in heads if h["panel"] == panel_n and h["id"] == spk]
            others_h = [h for h in heads if h["panel"] == panel_n and h["id"] != spk]
            if mine and others_h:
                scx = (float(mine[0]["bbox"][0]) + float(mine[0]["bbox"][2])) / 2
                bcx = (float(box[0]) + float(box[2])) / 2
                for oh in others_h:
                    ocx = (float(oh["bbox"][0]) + float(oh["bbox"][2])) / 2
                    if rd != "ltr":
                        beyond = scx > ocx and bcx < ocx
                    else:
                        beyond = scx < ocx and bcx > ocx
                    if beyond:
                        out.append(issue(
                            "error", "flow.balloon-past-other", ref,
                            f"the balloon sits beyond {oh['id']} from its speaker "
                            f"{spk} - the reader meets the wrong person first; "
                            "keep the balloon on the speaker's side of the "
                            "interlocutor (renumber beats or move the balloon)"))
                        break
        # balloons stack from the top of the cut downward: a balloon that
        # sits entirely below its speaker's head while the top of the cut is
        # still free buries the line under the art. Lower placement is only
        # for stacking - when another balloon already occupies the top, or
        # as a chained continuation. Beside the head is fine; under it is not.
        if (panel_n is not None
                and str(src.get("kind") or "").lower() in ("dialogue", "thought", "shout")
                and str(src.get("speaker") or "")
                and not str(src.get("chain") or "")):
            spk2 = str(src.get("speaker"))
            mine2 = [h for h in heads if h["panel"] == panel_n and h["id"] == spk2]
            if mine2:
                hb = mine2[0]["bbox"]
                if float(box[1]) > float(hb[3]):
                    top_taken = any(
                        str(t2.get("id")) != ref
                        and int(t2.get("panel_ref") or 0) == panel_n
                        and str(t2.get("kind") or "").lower() in ("dialogue", "thought", "shout")
                        and isinstance(t2.get("bbox"), list) and len(t2.get("bbox")) == 4
                        and float(t2["bbox"][1]) < float(hb[1])
                        for t2 in (conti.get("texts") or []))
                    if not top_taken:
                        out.append(issue(
                            "error", "flow.balloon-below-speaker", ref,
                            f"the balloon sits entirely below {spk2}'s head while "
                            "the top of the cut is free - balloons stack from "
                            "the top of the panel downward; move the balloon up "
                            "(or move the figure) instead of burying the line"))
        # in a two-shot a balloon laid over both bodies hides the scene: the
        # reader must still see the two people speak to each other
        if panel_n is not None and not sfx:
            cut = cuts.get(panel_n, {})
            base = mapping["assigned"][panel_n].get("content_bbox") or panels[panel_n]
            bodies = compose.figure_slots(cut, base, rd)
            covered = 0
            for f in bodies:
                body = [f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]]
                body_hit = overlap([float(v) for v in box], body)
                if body_hit > 0.10 * area(body):
                    out.append(issue(
                        "error", "text.covers-figure-body", ref,
                        f"lettering covers {f['id']}'s body in panel {panel_n} "
                        "- a balloon may sit beside a figure, not on it"))
                if body_hit > 0.10 * area(box):
                    covered += 1
            if len(bodies) >= 2 and covered >= 2:
                out.append(issue(
                    "error", "text.covers-two-figures", ref,
                    "the lettering covers both figures' bodies - keep them "
                    "visible and place the carrier at one side"))
            if len(bodies) >= 2:
                xs = sorted(f["x"] + f["w"] / 2 for f in bodies)
                mid = (xs[0] + xs[-1]) / 2
                top = min(f["y"] for f in bodies)
                bottom = max(f["y"] + f["h"] * 0.6 for f in bodies)
                if (float(box[0]) < mid < float(box[2])
                        and float(box[1]) < bottom and float(box[3]) > top):
                    out.append(issue(
                        "error", "text.between-figures", ref,
                        "the lettering sits between the two figures and covers "
                        "the exchange - put it to one side, clear of both"))
        # the looking room: the space a figure gazes into must stay open, so
        # a balloon never sits between the face and where it looks
        if panel_n is None:
            continue
        base = mapping["assigned"][panel_n].get("content_bbox") or panels[panel_n]
        # the carrier is authored inside the cut's content area, so centring
        # is judged there - never against the outer frame of an inset panel
        cw = base[2] - base[0]
        chh = base[3] - base[1]
        bcx = (box[0] + box[2]) / 2
        # left-right centring is the error, at any height: a carrier hugs a
        # side. The one exception is a narration-driven cut - atmosphere
        # only, no figure - where the caption is the scene itself.
        carriers = [t for t in conti.get("texts", [])
                    if int(t.get("panel_ref") or 0) == panel_n
                    and str(t.get("kind") or "").lower() != "sfx"]
        narration_only = (bool(carriers)
                          and bool(cuts.get(panel_n, {}).get("narration"))
                          and all(str(t.get("kind") or "").lower() == "narration"
                                  for t in carriers)
                          and not compose.figure_slots(cuts.get(panel_n, {}), base, rd))
        if (not narration_only
                and abs(bcx - (base[0] + base[2]) / 2) <= cw * 0.10):
            out.append(issue(
                "error", "text.centred-balloon", ref,
                "the carrier is centred left-right in its cut - hug a side; "
                "the centre is the picture"))
        for f in compose.figure_slots(cuts.get(panel_n, {}), base, rd):
            if str(src.get("speaker") or "") not in ("", str(f.get("id"))):
                continue
            hb = compose.head_box(f)
            look = str(f.get("facing") or "")
            if look not in ("left", "right"):
                continue
            # the corridor at face height: that is where the gaze leaves.
            # facing left looks toward smaller x, facing right toward larger x.
            room = ([base[0], hb[1], hb[0], hb[3]] if look == "left"
                    else [hb[2], hb[1], base[2], hb[3]])
            if overlap([float(v) for v in box], room) > 0.10 * max(
                    units.EPS, area(box)):
                out.append(issue(
                    "error", "text.blocks-looking-room", ref,
                    f"the balloon sits in the space {f['id']} looks into ({look}) - "
                    "put it behind the speaker instead"))
    # the conti orders a cut's dialogue; if the placed boxes read in a
    # different order, the layout changed the story and that is an error
    reading = (conti.get("layout") or {}).get("reading") or \
        project.get("reading_direction", "rtl")
    by_id = {str(t.get("id")): t for t in conti.get("texts", [])}
    for n, cut in cuts.items():
        ids = [str(x) for x in (cut.get("dialogue") or []) if str(x) in by_id]
        for a_id, b_id in zip(ids, ids[1:]):
            a = by_id[a_id].get("bbox")
            b = by_id[b_id].get("bbox")
            if not (isinstance(a, list) and len(a) == 4
                    and isinstance(b, list) and len(b) == 4):
                continue
            aw, bw = a[2] - a[0], b[2] - b[0]
            ovx = min(a[2], b[2]) - max(a[0], b[0])
            stacked = ovx > 0.5 * max(0.002, min(aw, bw))
            if stacked:
                wrong = (a[1] + a[3]) / 2 > (b[1] + b[3]) / 2
            else:
                acx = (a[0] + a[2]) / 2
                bcx = (b[0] + b[2]) / 2
                wrong = acx < bcx if reading != "ltr" else acx > bcx
            if wrong:
                out.append(issue(
                    "error", "text.out-of-sequence", b_id,
                    f"the conti reads {a_id} before {b_id}, but the placed boxes "
                    "read in the opposite order - move the boxes to match the "
                    "planned sequence"))
    # reading flow covers EVERY node in the cut, not only dialogue: the
    # background/object marker, each figure, and each carrier of every kind
    # (narration, sfx, thought, sign, title included). The chain is a
    # mirrored Z (RTL right-to-left/top-to-bottom, LTR the mirror); a move
    # upward or back across the reading direction is an error.
    reading = (conti.get("layout") or {}).get("reading") or \
        project.get("reading_direction", "rtl")
    by_id = {str(t.get("id")): t for t in conti.get("texts", [])}
    for n, cut in cuts.items():
        lp = mapping["assigned"].get(n)
        if lp is None:
            continue
        bb = lp.get("content_bbox") or lp.get("bbox")
        cw = float(bb[2]) - float(bb[0])
        chh = float(bb[3]) - float(bb[1])
        cx = (float(bb[0]) + float(bb[2])) / 2
        cy = (float(bb[1]) + float(bb[3])) / 2
        figs = compose.figure_slots(cut, bb, reading)
        head_by_id = {f["id"]: compose.head_box(f) for f in figs}
        used: set[str] = set()
        nodes: list[tuple[float, float, str]] = []
        # markers: the object/background the cut is about. The object marker
        # sits where object_at actually places the object, not at the centre.
        if (cut.get("object_at") not in (None, "", "outside")
                or (str(cut.get("shot")) == "insert" and not cut.get("characters"))):
            from .composition import _object_box
            ob = _object_box(cut, [float(v) for v in bb],
                             [t for t in (conti.get("texts") or [])
                              if int(t.get("panel_ref") or 0) == n])
            if ob:
                nodes.append(((ob[0] + ob[2]) / 2, (ob[1] + ob[3]) / 2, "물건"))
            else:
                nodes.append((cx, cy, "물건"))
        elif cut.get("bg") and not cut.get("characters") and str(cut.get("shot")) != "insert":
            nodes.append((cx, float(bb[1]) + chh * 0.15, "배경"))
        # the cut's declared reading order (normalized to the placed boxes):
        # figures and their lines in the order the page actually reads.
        # EVERY carrier of the cut is a flow node, whatever its kind:
        # narration, sfx, thought/shout, dialogue, sign and title alike -
        # a carrier the dialogue list forgot is still read, so it is still
        # judged. Declared order is kind_rank (the composition order) with
        # the panel's dialogue sequence breaking ties inside one kind.
        kind_rank = {"narration": 0, "sfx": 1, "thought": 2, "shout": 2,
                     "dialogue": 3}
        dialogue_ids = [str(x) for x in (cut.get("dialogue") or [])
                        if str(x) in by_id]
        dial_pos = {tid: i for i, tid in enumerate(dialogue_ids)}
        mine = [t for t in (conti.get("texts") or [])
                if int(t.get("panel_ref") or 0) == n]
        mine.sort(key=lambda t: (
            kind_rank.get(str(t.get("kind") or "").lower(), 4),
            dial_pos.get(str(t.get("id")), len(dialogue_ids))))
        ids = [str(t.get("id")) for t in mine]
        for tid in dialogue_ids:
            if tid not in ids:
                ids.append(tid)
        remaining_text = list(ids)
        for b in [str(x) for x in (cut.get("beats") or [])]:
            if b == "text":
                tid = next((t for t in remaining_text if t not in used), None)
                if tid is None:
                    continue
                box = by_id[tid].get("bbox")
                if isinstance(box, list) and len(box) == 4:
                    nodes.append(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, tid))
                    used.add(tid)
            elif b in head_by_id and b not in used:
                used.add(b)
                hb = head_by_id[b]
                nodes.append(((hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2, "인물"))
        for cid in [str(c) for c in cut.get("characters") or []]:
            hb = head_by_id.get(cid)
            if hb is not None and cid not in used:
                used.add(cid)
                nodes.append(((hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2, "인물"))
        # no figure is exempt either: a head the beats and the character
        # list both forgot still stands in the cut and is still read.
        for fid, hb in head_by_id.items():
            if fid not in used:
                used.add(fid)
                nodes.append(((hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2, "인물"))
        for tid in ids:
            t = by_id[tid]
            box = t.get("bbox")
            if isinstance(box, list) and len(box) == 4 and tid not in used:
                nodes.append(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, tid))
                used.add(tid)
        # EVERY entity takes part in the order: the scene marker, figures and
        # carriers alike. The reading line is drawn through all of them, so a
        # line that moves back to the right inside a cut is the same failure as
        # two balloons in the wrong order.
        # (no filter: 물건/배경 markers are entities the line passes through)
        for seg, (a, b) in enumerate(zip(nodes, nodes[1:])):
            dx = b[0] - a[0]
            dy = b[1] - a[1]
            tol_x = max(0.006, cw * 0.05)
            tol_y = max(0.004, chh * 0.06)
            if dy < -tol_y:
                out.append(issue(
                    "error", "flow.up",
                    b[2] if b[2] not in ("인물", "물건", "배경")
                    else f"page {conti.get('page', '?')} panel {n}",
                    "the reading order moves upward - every node in a cut is "
                    "read top to bottom"))
            elif (((reading != "ltr" and dx > tol_x)
                   or (reading == "ltr" and dx < -tol_x))
                  and (abs(dy) < chh * 0.25
                       or (a[2] == "인물" and abs(dx) > abs(dy))
                       or (seg == 0 and a[2] in ("물건", "배경")))):
                # a figure -> carrier step is not a row reset: when the
                # speaker's own line sits back on the reading-start side of
                # the head (right of it for RTL) and the rightward move
                # dominates the downward one, the line doubles back - a
                # drop that is mostly sideways is not a new row. Nor is the
                # cut's first step from its scene marker: a row reset needs
                # a row before it, so a drop away from the marker that also
                # moves back against the reading direction doubles back no
                # matter how far down it lands - the reader starts at the
                # marker and is sent back the way they came. No carrier kind
                # is exempt from that first step.
                out.append(issue(
                    "error", "flow.reversed",
                    b[2] if b[2] not in ("인물", "물건", "배경")
                    else f"page {conti.get('page', '?')} panel {n}",
                    "the reading order moves back against the reading "
                    "direction (an N shape) - RTL goes right to left, LTR "
                    "left to right, and never doubles back"))
    for n, count in balloons.items():
        if count > 3:
            out.append(issue(
                "error", "text.too-many-balloons", f"panel {n}",
                f"{count} balloons in one cut - split them across cuts (max 3)"))
    # an utterance is split only where the line itself ends a sentence. A
    # single sentence torn across two balloons reads as two lines and is an
    # error - enlarge the cut or shorten the line instead.
    sent_end = ".!?。！？…"
    all_texts = conti.get("texts", [])
    for panel in conti.get("panels", []):
        for base in panel.get("dialogue") or []:
            kids = [
                t for t in all_texts
                if str(t.get("id")) == str(base)
                or str(t.get("id", "")).startswith(str(base) + "-")
            ]
            kids.sort(key=lambda t: str(t.get("id", "")))
            for kid in kids[:-1]:
                body = str((kid.get("source") or {}).get("ko")
                           or (kid.get("source") or {}).get("en") or "").strip()
                if body and body[-1] not in sent_end:
                    out.append(issue(
                        "error", "text.sentence-split", str(kid.get("id")),
                        "a single sentence is torn across balloons - a break is "
                        "only allowed after a sentence end (. ? ! …)"))
    # a balloon may not be a 12:1 strip: the shape itself is the error
    for i, t in enumerate(conti.get("texts", [])):
        box = t.get("bbox")
        if not (isinstance(box, list) and len(box) == 4):
            continue
        kind = str(t.get("kind") or "").lower()
        if kind in ("sfx", "sign", "title"):
            continue
        bw = float(box[2]) - float(box[0])
        bh = float(box[3]) - float(box[1])
        if bw <= 0 or bh <= 0:
            continue
        phys_h = bh * units.PAGE_ASPECT
        vertical = phys_h > bw * 1.15
        ratio = (phys_h / bw) if vertical else (bw / phys_h)
        if ratio > 2.5:
            out.append(issue(
                "error", "text.bad-aspect", str(t.get("id") or f"texts[{i}]"),
                f"the balloon is {ratio:.1f}:1 ({'tall' if vertical else 'wide'}) "
                "- wrap the line or split it into connected balloons (max 2.5:1)"))
    # one short utterance is one balloon. A long utterance may be split, but
    # the pieces must be joined (`chain`), not float as independent balloons.
    groups: dict[tuple, list[dict]] = {}
    for t in conti.get("texts", []):
        if str(t.get("kind") or "") not in ("dialogue", "thought", "shout"):
            continue
        key = (int(t.get("panel_ref") or 0), str(t.get("speaker") or ""))
        groups.setdefault(key, []).append(t)
    by_id = {str(t.get("id")): t for t in conti.get("texts", [])}
    for (panel, speaker), entries in groups.items():
        if len(entries) < 2:
            continue
        entries.sort(key=lambda t: str(t.get("id")))
        total = 0
        for t in entries:
            lines = (t.get("lines") or {}).get("ko") or []
            total += len("".join(str(x) for x in lines))
        if total <= 34:
            for t in entries[1:]:
                out.append(issue(
                    "error", "text.split-short", str(t.get("id")),
                    f"a short utterance by one speaker is split into separate "
                    f"balloons (panel {panel}, {total} chars) - keep it in one balloon"))
            continue
        for prev, cur in zip(entries, entries[1:]):
            a, b = prev.get("bbox"), cur.get("bbox")
            chain = str(cur.get("chain") or "")
            if chain and chain != str(prev.get("id")):
                out.append(issue(
                    "error", "text.bad-chain", str(cur.get("id")),
                    f"chain points at {chain!r}, not the balloon before it"))
            if not (isinstance(a, list) and len(a) == 4 and isinstance(b, list) and len(b) == 4):
                continue
            gx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
            gy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
            if gx / units.PAGE_ASPECT + gy < 0.017 and not chain:
                out.append(issue(
                    "error", "text.unlinked-split", str(cur.get("id")),
                    "two close balloons of one speaker are separate - join them "
                    "with `chain` (a connected balloon) or move them apart"))
    # two separate utterances never touch. Compare every balloon on the page,
    # not only those of one cut: a balloon in cut A can physically overlap one
    # in cut B across the gutter. The old id-base exemption ("p5-d1" and
    # "p5-d2" both reduce to "p5-d") silently skipped every pair, so overlaps
    # were never reported. Only an explicit `chain` may sit close.
    every_balloon = [(n, ref, box) for n, entries in balloon_boxes.items()
                     for ref, box in entries]
    for i in range(len(every_balloon)):
        for j in range(i + 1, len(every_balloon)):
            na, ida, a = every_balloon[i]
            nb, idb, b = every_balloon[j]
            ox = min(a[2], b[2]) - max(a[0], b[0])
            oy = min(a[3], b[3]) - max(a[1], b[1])
            if na == nb:
                # the old rule was a 12px physical gap: x stays a width ratio,
                # y converts through the page's shape
                gap = max(0.0, -ox) + max(0.0, -oy) * units.PAGE_ASPECT
                if gap >= 12.0 / 992.0:
                    continue
            elif not (ox > 0 and oy > 0):
                continue
            if str(by_id.get(ida, {}).get("chain") or "") in (idb, ida) or \
                    str(by_id.get(idb, {}).get("chain") or "") in (ida, idb):
                continue          # a connected split pair may touch
            out.append(issue(
                "error", "text.balloons-touching",
                f"page {conti.get('page', '?')} {ida} / {idb}",
                "two separate balloons touch or overlap - leave a gap between "
                "them (only a chained split may sit close)"))
    # lettering load: a small cut cannot carry many meaningful balloons -
    # each cut holds its lettering within a share of its own area
    for n, entries in load_boxes.items():
        cut_area = area(panels[n]) or 1.0
        load = sum(area(b) for _, b in entries) / cut_area
        if load > 0.30:
            out.append(issue(
                "error", "text.cut-too-small-for-lettering",
                f"page {conti.get('page', '?')} panel {n}",
                f"lettering takes {load:.0%} of this cut - give the cut more room "
                "(re-plan the page) or move lines to another cut"))
    return out


