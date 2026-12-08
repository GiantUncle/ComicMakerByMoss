#!/usr/bin/env python3
"""Check one episode's manuscripts with the same rules the app enforces.

    python tools/check_episode.py <project-slug> [--ep <episode>] [--json]

It reads what stage 5 and stage 6/7 actually wrote and reports every problem:

  - a layout used on two pages of the episode (a layout belongs to one page)
  - a page whose layout disagrees with the panels written for it
  - a layout whose shape disagrees with the page's split (even / single)
  - an artwork page that misses a panel or a text, or names a panel position
  - a prompt that is not parseable, or is missing a required field
  - a text box or panel box that leaves the canvas

Exit code is 0 when nothing is wrong, 1 when there is an error.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app" / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from app.pageshape import load as load_layout, problems as shape_problems  # noqa: E402
from app.stages import build, compose, validate  # noqa: E402
from app.derive import preview as preview_model  # noqa: E402


def _figure_heads(conti: dict, project: dict) -> list[dict]:
    """Head zones from the same composition the lettering authoring used.

    Recomputed from the conti, with the same panel content boxes and the same
    shot/eyeline rules as `compose`, so a check can never disagree with the
    placement it is checking.
    """
    heads: list[dict] = []
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    mapping = build.assign_panels(conti, project)
    for n, lp in mapping["assigned"].items():
        base = lp.get("content_bbox") or lp.get("bbox")
        for f in compose.figure_slots(cuts.get(n, {}), base):
            heads.append({"panel": n, "id": f["id"], "bbox": compose.head_box(f)})
    return heads


def _lettering_over_heads(conti: dict, project: dict) -> list[dict]:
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
    # an object cut keeps its subject in the middle; only the lettering may
    # move left/right to make room. The object never slides up or down, and the
    # lettering never sits on top of the centred object.
    for n, lp in mapping["assigned"].items():
        cut = cuts.get(n, {})
        is_object = bool(cut.get("object_at")) or (
            str(cut.get("shot")) == "insert" and not cut.get("characters"))
        if not is_object:
            continue
        if cut.get("object_at") and cut["object_at"] != "center":
            out.append(validate.issue(
                "error", "object.not-centre", f"panel {n}",
                "the object is the cut's subject - it must sit in the middle "
                "(the lettering moves left/right, not the object up/down)"))
        base = lp.get("content_bbox") or panels[n]
        cw = float(base[2]) - float(base[0])
        chh = float(base[3]) - float(base[1])
        cx = (float(base[0]) + float(base[2])) / 2
        cy = (float(base[1]) + float(base[3])) / 2
        zone = [cx - cw * 0.18, cy - chh * 0.25, cx + cw * 0.18, cy + chh * 0.25]
        for t in conti.get("texts", []):
            if int(t.get("panel_ref") or 0) != n:
                continue
            tb = t.get("bbox")
            if not (isinstance(tb, list) and len(tb) == 4):
                continue
            if str(t.get("kind") or "") in ("sfx", "sign", "title"):
                continue
            if validate._overlap(tb, zone) > 0.15 * validate._area(tb):
                out.append(validate.issue(
                    "error", "text.covers-object", str(t.get("id")),
                    "the lettering covers the centred object - move it to the "
                    "left or right of the object, keeping the same height"))
            tcy = (float(tb[1]) + float(tb[3])) / 2
            if abs(tcy - cy) > chh * 0.22:
                out.append(validate.issue(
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
        # a carrier belongs to the cut it was written for: a box that does not
        # even overlap that cut is misplaced, whatever it happens to cover
        if declared_n and declared_n in panels:
            db = panels[declared_n]
            ov = validate._overlap(box, db)
            if ov <= 0 or ov < 0.10 * validate._area(box):
                out.append(validate.issue(
                    "error", "text.outside-own-cut", ref,
                    f"the carrier is not in its cut (panel {declared_n}) - it "
                    "floats in another cut or the gutter"))
        # a balloon around one short line must not be a mostly empty box: the
        # padding is judged from the words the page actually draws. The box has
        # to hold the longest language, so the widest/tallest of the declared
        # wraps is what it may be sized for.
        if kind != "sfx":
            by_lang = src.get("lines") or {}
            text_h = 0.0
            text_w = 0.0
            font = float(src.get("font") or 20.0)
            bw = float(box[2]) - float(box[0])
            bh = float(box[3]) - float(box[1])
            for lines in by_lang.values():
                # one utterance is continuous: its height comes from the box
                # width wrapping it, not from the authored line count
                full = " ".join(str(x).strip() for x in (lines or []) if str(x).strip())
                if not full:
                    continue
                wrapped, _ = compose.wrap_text(full, font, max(font * 2.0, bw - 2.0))
                text_h = max(text_h, len(wrapped) * font * 1.3)
                text_w = max(text_w, max(compose.glyph_em(x) for x in wrapped) * font)
            if text_h > 0:
                if bh > text_h * 1.75 or bw > text_w * 2.2:
                    out.append(validate.issue(
                        "error", "text.balloon-too-empty", ref,
                        f"the carrier is much larger than its words "
                        f"({bw:.0f}x{bh:.0f} for {text_w:.0f}x{text_h:.0f} of "
                        "text) - tighten the box to the text"))
        # a spoken line is enclosed by a balloon. A dialogue with no balloon
        # is unreadable on the page, whatever the renderer accidentally draws.
        if kind in ("dialogue", "thought", "shout"):
            bubble = str(src.get("bubble") or "").lower()
            if bubble in ("", "none"):
                out.append(validate.issue(
                    "error", "text.dialogue-without-balloon", ref,
                    "a spoken line has no balloon - give it a balloon carrier "
                    "(bubble cannot be 'none')"))
        # a sound effect is drawn on the art: it may cross a face
        sfx = kind == "sfx"
        inside = [n for n, pb in panels.items() if validate._is_inset(box, pb)]
        if inside:
            panel_n = min(inside, key=lambda n: validate._area(panels[n]))
        else:
            # a carrier may straddle a cut's border, or sit in the gutter
            # between two cuts: attribute it to the cut it overlaps most so
            # the face and centre rules keep judging it instead of skipping
            hits = [(validate._overlap(box, pb), n) for n, pb in panels.items()]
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
                if ox > 0 and oy > 0 and ox * oy > 0.02 * validate._area(box):
                    out.append(validate.issue(
                        "error", "text.sfx-under-lettering", ref,
                        f"the sound effect sits under '{other.get('id')}' - "
                        "draw it on the art, clear of lettering"))
                    break
            continue
        for h in heads:
            if panel_n is not None and h["panel"] != panel_n:
                continue
            if validate._overlaps_matter([float(v) for v in box], h["bbox"]):
                out.append(validate.issue(
                    "error", "text.covers-figure", ref,
                    f"lettering overlaps {h['id']}'s head in panel {h['panel']}"))
        # in a two-shot a balloon laid over both bodies hides the scene: the
        # reader must still see the two people speak to each other
        if panel_n is not None and not sfx:
            cut = cuts.get(panel_n, {})
            base = mapping["assigned"][panel_n].get("content_bbox") or panels[panel_n]
            bodies = compose.figure_slots(cut, base)
            covered = 0
            for f in bodies:
                body = [f["x"], f["y"], f["x"] + f["w"], f["y"] + f["h"]]
                if validate._overlap([float(v) for v in box], body) > 0.10 * validate._area(box):
                    covered += 1
            if len(bodies) >= 2 and covered >= 2:
                out.append(validate.issue(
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
                    out.append(validate.issue(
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
                          and not compose.figure_slots(cuts.get(panel_n, {}), base))
        if (not narration_only
                and abs(bcx - (base[0] + base[2]) / 2) <= cw * 0.10):
            out.append(validate.issue(
                "error", "text.centred-balloon", ref,
                "the carrier is centred left-right in its cut - hug a side; "
                "the centre is the picture"))
        for f in compose.figure_slots(cuts.get(panel_n, {}), base):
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
            if validate._overlap([float(v) for v in box], room) > 0.10 * max(
                    1.0, validate._area(box)):
                out.append(validate.issue(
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
            stacked = ovx > 0.5 * max(1.0, min(aw, bw))
            if stacked:
                wrong = (a[1] + a[3]) / 2 > (b[1] + b[3]) / 2
            else:
                acx = (a[0] + a[2]) / 2
                bcx = (b[0] + b[2]) / 2
                wrong = acx < bcx if reading != "ltr" else acx > bcx
            if wrong:
                out.append(validate.issue(
                    "error", "text.out-of-sequence", b_id,
                    f"the conti reads {a_id} before {b_id}, but the placed boxes "
                    "read in the opposite order - move the boxes to match the "
                    "planned sequence"))
    # reading flow covers EVERY node in the cut, not only dialogue: the
    # background/object marker, each figure, and each carrier. The chain is a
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
        figs = compose.figure_slots(cut, bb)
        head_by_id = {f["id"]: compose.head_box(f) for f in figs}
        used: set[str] = set()
        nodes: list[tuple[float, float, str]] = []
        # markers: the object/background the cut is about
        if (cut.get("object_at") not in (None, "", "outside")
                or (str(cut.get("shot")) == "insert" and not cut.get("characters"))):
            nodes.append((cx, cy, "물건"))
        elif cut.get("bg") and not cut.get("characters") and str(cut.get("shot")) != "insert":
            nodes.append((cx, float(bb[1]) + chh * 0.15, "배경"))
        # speaker's face -> its line -> the rest, in the conti order
        ids = [str(x) for x in (cut.get("dialogue") or []) if str(x) in by_id]
        for tid in ids:
            t = by_id[tid]
            sp = str(t.get("speaker") or "")
            hb = head_by_id.get(sp)
            if hb is not None and sp not in used:
                used.add(sp)
                nodes.append(((hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2, "인물"))
            box = t.get("bbox")
            if isinstance(box, list) and len(box) == 4:
                nodes.append(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, tid))
        for cid in [str(c) for c in cut.get("characters") or []]:
            hb = head_by_id.get(cid)
            if hb is not None and cid not in used:
                used.add(cid)
                nodes.append(((hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2, "인물"))
        for tid in ids:
            t = by_id[tid]
            box = t.get("bbox")
            if isinstance(box, list) and len(box) == 4 and tid not in used:
                nodes.append(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2, tid))
                used.add(tid)
        for a, b in zip(nodes, nodes[1:]):
            dx = b[0] - a[0]
            dy = b[1] - a[1]
            tol_x = max(6.0, cw * 0.05)
            tol_y = max(6.0, chh * 0.06)
            if dy < -tol_y:
                out.append(validate.issue(
                    "error", "flow.up",
                    b[2] if b[2] not in ("인물", "물건", "배경")
                    else f"page {conti.get('page', '?')} panel {n}",
                    "the reading order moves upward - every node in a cut is "
                    "read top to bottom"))
            elif (abs(dy) < chh * 0.25
                  and ((reading != "ltr" and dx > tol_x)
                       or (reading == "ltr" and dx < -tol_x))):
                out.append(validate.issue(
                    "error", "flow.reversed",
                    b[2] if b[2] not in ("인물", "물건", "배경")
                    else f"page {conti.get('page', '?')} panel {n}",
                    "the reading order moves back against the reading "
                    "direction (an N shape) - RTL goes right to left, LTR "
                    "left to right, and never doubles back"))
    for n, count in balloons.items():
        if count > 3:
            out.append(validate.issue(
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
                    out.append(validate.issue(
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
        vertical = bh > bw * 1.15
        ratio = (bh / bw) if vertical else (bw / bh)
        if ratio > 5.0:
            out.append(validate.issue(
                "error", "text.bad-aspect", str(t.get("id") or f"texts[{i}]"),
                f"the balloon is {ratio:.1f}:1 ({'tall' if vertical else 'wide'}) "
                "- wrap the line or split it into connected balloons (max 5:1)"))
    # one short utterance is one balloon. A long utterance may be split, but
    # the pieces must be joined (`chain`), not float as independent balloons.
    groups: dict[tuple, list[dict]] = {}
    for t in conti.get("texts", []):
        if str(t.get("kind") or "") not in ("dialogue", "thought", "shout"):
            continue
        key = (int(t.get("panel_ref") or 0), str(t.get("speaker") or t.get("tail") or ""))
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
                out.append(validate.issue(
                    "error", "text.split-short", str(t.get("id")),
                    f"a short utterance by one speaker is split into separate "
                    f"balloons (panel {panel}, {total} chars) - keep it in one balloon"))
            continue
        for prev, cur in zip(entries, entries[1:]):
            a, b = prev.get("bbox"), cur.get("bbox")
            chain = str(cur.get("chain") or "")
            if chain and chain != str(prev.get("id")):
                out.append(validate.issue(
                    "error", "text.bad-chain", str(cur.get("id")),
                    f"chain points at {chain!r}, not the balloon before it"))
            if not (isinstance(a, list) and len(a) == 4 and isinstance(b, list) and len(b) == 4):
                continue
            gx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
            gy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
            if gx + gy < 24.0 and not chain:
                out.append(validate.issue(
                    "error", "text.unlinked-split", str(cur.get("id")),
                    "two close balloons of one speaker are separate - join them "
                    "with `chain` (a connected balloon) or move them apart"))
    # two separate utterances never touch; the halves of one split line do
    for entries in balloon_boxes.values():
        for i in range(len(entries)):
            for j in range(i + 1, len(entries)):
                (ida, a), (idb, b) = entries[i], entries[j]
                gx = max(0.0, max(a[0], b[0]) - min(a[2], b[2]))
                gy = max(0.0, max(a[1], b[1]) - min(a[3], b[3]))
                if gx + gy >= 12.0:
                    continue
                if re.sub(r"-\d+$", "", ida) == re.sub(r"-\d+$", "", idb):
                    continue          # one line split into two balloons
                if str(by_id.get(ida, {}).get("chain") or "") in (idb, ida) or \
                        str(by_id.get(idb, {}).get("chain") or "") in (ida, idb):
                    continue          # a connected pair may touch
                out.append(validate.issue(
                    "error", "text.balloons-touching",
                    f"page {conti.get('page', '?')} {ida} / {idb}",
                    "two separate balloons touch - leave a gap between them "
                    "(only the halves of one split line may sit close)"))
    # lettering load: a small cut cannot carry many meaningful balloons -
    # each cut holds its lettering within a share of its own area
    for n, entries in load_boxes.items():
        cut_area = validate._area(panels[n]) or 1.0
        load = sum(validate._area(b) for _, b in entries) / cut_area
        if load > 0.30:
            out.append(validate.issue(
                "error", "text.cut-too-small-for-lettering",
                f"page {conti.get('page', '?')} panel {n}",
                f"lettering takes {load:.0%} of this cut - give the cut more room "
                "(re-plan the page) or move lines to another cut"))
    return out


def _composition_issues(conti: dict, project: dict) -> list[dict]:
    """The page's visual rhythm: balance, a readable row, and the row reset.

    A cut is not a list of boxes on one line. The mass must sit on both sides
    of the cut, three or more entities on one horizontal line need a central
    object large enough to anchor the row, a character on the outer edge may
    not look out of the page without a declared intent, consecutive cuts may
    not repeat the same rhythm, and a new horizontal row starts at the reading
    side again - RTL after a cut ends on the left, the line to the next cut
    goes right, not left.
    """
    out: list[dict] = []
    mapping = build.assign_panels(conti, project)
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    reading = (conti.get("layout") or {}).get("reading") or \
        project.get("reading_direction", "rtl")
    rtl = reading != "ltr"
    page = conti.get("page", "?")

    kind_rank = {"narration": 0, "sfx": 1, "thought": 2, "dialogue": 3}
    texts_by_cut: dict[int, list[dict]] = {}
    for t in conti.get("texts", []):
        n = int(t.get("panel_ref") or 0)
        texts_by_cut.setdefault(n, []).append(t)
    for entries in texts_by_cut.values():
        entries.sort(key=lambda t: (
            kind_rank.get(str(t.get("kind")), 4), str(t.get("id", ""))))

    per_cut: dict[int, dict] = {}
    for n, cut in cuts.items():
        lp = mapping["assigned"].get(n)
        if lp is None:
            continue
        bb = [float(v) for v in (lp.get("content_bbox") or lp.get("bbox"))]
        x1, y1, x2, y2 = bb
        cw, chh = x2 - x1, y2 - y1
        if cw <= 0 or chh <= 0:
            continue
        cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
        figs = compose.figure_slots(cut, bb)
        heads = {f["id"]: compose.head_box(f) for f in figs}
        mine = texts_by_cut.get(n, [])
        used_h: set[str] = set()
        used_t: set[str] = set()
        nodes: list[tuple[float, float, str, list[float], str]] = []

        is_object = (cut.get("object_at") not in (None, "", "outside")
                     or (str(cut.get("shot")) == "insert"
                         and not cut.get("characters")))
        if is_object:
            ow = min(220.0, max(90.0, cw * 0.4))
            oh = min(160.0, max(70.0, chh * 0.45))
            scale = max(0.1, float(cut.get("object_scale") or 1))
            ow *= scale
            oh *= scale
            nodes.append((cx, cy, "물건",
                          [cx - ow / 2, cy - oh / 2, cx + ow / 2, cy + oh / 2],
                          "marker"))
        elif cut.get("bg") and not cut.get("characters") \
                and str(cut.get("shot")) != "insert":
            nodes.append((cx, y1 + chh * 0.15, "배경",
                          [cx - 34, y1 + chh * 0.15 - 11,
                           cx + 34, y1 + chh * 0.15 + 11], "bg"))

        def add_text(t: dict) -> None:
            box = t.get("bbox")
            if isinstance(box, list) and len(box) == 4:
                b = [float(v) for v in box]
                nodes.append(((b[0] + b[2]) / 2, (b[1] + b[3]) / 2,
                              str(t.get("id")), b, "text"))
                used_t.add(str(t.get("id")))

        def add_figure(cid: str) -> None:
            hb = heads.get(cid)
            if hb is None:
                return
            used_h.add(cid)
            nodes.append(((hb[0] + hb[2]) / 2, (hb[1] + hb[3]) / 2,
                          "인물:" + cid, hb, "figure"))

        for b in cut.get("beats") or []:
            b = str(b)
            if b == "text":
                nxt = next((t for t in mine
                            if str(t.get("id")) not in used_t), None)
                if nxt is not None:
                    add_text(nxt)
            elif b in heads and b not in used_h:
                add_figure(b)
        for t in mine:
            tid = str(t.get("id"))
            sp = str(t.get("speaker") or "")
            if not sp or tid in used_t or sp not in heads:
                continue
            if sp not in used_h:
                add_figure(sp)
            add_text(t)
        for cid in [str(c) for c in cut.get("characters") or []]:
            if cid not in used_h:
                add_figure(cid)
        for t in mine:
            if str(t.get("id")) not in used_t:
                add_text(t)

        if not nodes:
            continue

        first, last = nodes[0], nodes[-1]
        if rtl:
            start_ok = first[0] >= cx - 1.0
            end_ok = last[0] <= cx + 1.0
        else:
            start_ok = first[0] <= cx + 1.0
            end_ok = last[0] >= cx - 1.0
        if not start_ok and not (first[4] == "marker"
                                 and abs(first[0] - cx) <= cw * 0.10):
            out.append(validate.issue(
                "error", "flow.cut-start-side", f"page {page} panel {n}",
                "the cut's reading starts on the left half - RTL starts on the "
                "right (LTR on the left), so the first entity must sit on that "
                "side"))
        if not end_ok:
            out.append(validate.issue(
                "error", "flow.cut-end-side", f"page {page} panel {n}",
                "the cut's reading ends on the right half - the last entity "
                "must end on the left half so the next row can start on the "
                "right"))

        # balance: the mass must exist on both sides of the cut
        boxes: list[list[float]] = []
        seen: set[tuple] = set()
        for x, y, label, box, kind in nodes:
            if kind == "bg":
                continue
            key = (label, tuple(round(v, 1) for v in box))
            if key in seen:
                continue
            seen.add(key)
            boxes.append(box)
        left = right = 0.0
        for b in boxes:
            ix1, iy1 = max(b[0], x1), max(b[1], y1)
            ix2, iy2 = min(b[2], x2), min(b[3], y2)
            if ix2 <= ix1 or iy2 <= iy1:
                continue
            lw = max(0.0, min(ix2, cx) - ix1)
            rw = max(0.0, ix2 - max(ix1, cx))
            left += lw * (iy2 - iy1)
            right += rw * (iy2 - iy1)
        total = left + right
        centre_x = [b[0] / 2 + b[2] / 2 for b in boxes]
        one_side = (len(boxes) >= 2
                    and (min(centre_x) > cx or max(centre_x) < cx))
        if one_side or (total > 0 and len(boxes) >= 2
                        and min(left, right) / total < 0.18):
            side = "right" if right >= left else "left"
            if one_side:
                why = (f"every entity's centre sits on the {side} half - the "
                       "other side has no subject")
            else:
                share = (1 - min(left, right) / total) if total > 0 else 1.0
                why = (f"the cut's mass is {share:.0%} on the {side} - the "
                       "other side is too empty")
            out.append(validate.issue(
                "error", "comp.one-sided", f"page {page} panel {n}",
                f"{why}; move a figure or a carrier across"))

        # a row of three or more on one line needs a central object that
        # actually fills the cut, or the row is a flat strip
        flat = False
        if len(boxes) >= 3:
            ys = [(b[1] + b[3]) / 2 for b in boxes]
            flat = max(ys) - min(ys) <= chh * 0.12
        if flat:
            obj_area = 0.0
            for x, y, label, box, kind in nodes:
                if label == "물건":
                    obj_area = max(obj_area,
                                   (box[2] - box[0]) * (box[3] - box[1]))
            if obj_area < 0.30 * cw * chh:
                out.append(validate.issue(
                    "error", "comp.flat-row", f"page {page} panel {n}",
                    "the entities sit on one horizontal line and no object "
                    "fills the cut - stagger them into a V/diagonal, or enlarge "
                    "the object (`object_scale`) so it anchors the row"))

        # an outer-edge character looking out of the page is only allowed when
        # the cut declares the intent (recollection, looking away, ...)
        for f in figs:
            hb = heads[f["id"]]
            frac = ((hb[0] + hb[2]) / 2 - x1) / cw
            outward = ((rtl and frac > 0.75 and f.get("facing") == "right")
                       or ((not rtl) and frac < 0.25
                           and f.get("facing") == "left"))
            if outward and not str(cut.get("intent") or "").strip():
                out.append(validate.issue(
                    "error", "character.looks-away",
                    f"page {page} panel {n}",
                    f"{f['id']} sits on the outer edge and looks out of the "
                    "page - centre the figure or declare the intent "
                    "(`intent`) for a recollection/looking-away beat"))

        side = ("L" if left > right * 1.8
                else "R" if right > left * 1.8 else "C")
        per_cut[n] = {"bb": bb, "nodes": nodes, "sig": (side, flat)}

    # a new horizontal row resets to the reading side: after a cut ends on the
    # left, the line to the next row must go right (LTR: left), never continue
    order = sorted(per_cut)
    for a, b in zip(order, order[1:]):
        A, B = per_cut[a], per_cut[b]
        abb, bbb = A["bb"], B["bb"]
        ach = abb[3] - abb[1]
        if bbb[1] < abb[3] - 0.05 * ach:
            continue  # beside, not a new row
        overlap = min(abb[2], bbb[2]) - max(abb[0], bbb[0])
        if overlap < 0.5 * min(abb[2] - abb[0], bbb[2] - bbb[0]):
            continue
        last, first = A["nodes"][-1], B["nodes"][0]
        dx = first[0] - last[0]
        if (rtl and dx <= 0) or ((not rtl) and dx >= 0):
            out.append(validate.issue(
                "error", "flow.cut-transition", f"page {page} cut {a}->{b}",
                "the line to the next row goes back against the reset - a new "
                "row starts on the right (RTL) / left (LTR), so the link must "
                "move to that side, not continue across"))

    # the same side/row rhythm twice in a row is a flat page
    for a, b in zip(order, order[1:]):
        if per_cut[a]["sig"] == per_cut[b]["sig"]:
            side, flat = per_cut[a]["sig"]
            if side != "C" or flat:
                out.append(validate.issue(
                    "error", "comp.repeated-rhythm",
                    f"page {page} cut {a}->{b}",
                    "these two cuts repeat the same side/row rhythm - vary the "
                    "composition (the page must not read as the same strip "
                    "twice)"))
    return out


def _caption_names_issues(pages_dir: Path, bible: dict,
                          project: dict | None = None) -> list[dict]:
    """A cut is drawn alone: its caption may not lean on a cast name.

    "Park's shoe" means nothing to an image model. The build replaces names
    with "the heavy middle-aged man in a charcoal pinstripe suit"; a name that
    survives into a sheet caption is a prompt error.
    """
    if not bool(((project or {}).get("prompt") or {})
                .get("replace_names_with_appearance")):
        return []
    names: dict[str, str] = {}
    for c in list(bible.get("characters", [])):
        subj = c.get("prompt_subject")
        if not subj:
            continue
        for v in (c.get("name") or {}).values():
            if v:
                for tok in str(v).split():
                    if len(tok) >= 3:
                        names[tok] = c["id"]
    out: list[dict] = []
    for sheet_path in sorted(pages_dir.glob("page-*.sheet.json")):
        try:
            sheet = json.loads(sheet_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        page = int(sheet_path.stem.split("-")[1].split(".")[0])
        for item in sheet.get("items", []):
            cap = str(item.get("caption") or "")
            for name, cid in names.items():
                if name in cap:
                    out.append(validate.issue(
                        "error", "caption.name-only",
                        f"page {page} {item.get('note') or item.get('label')}",
                        f"the caption names {name}; a cut is drawn alone, so "
                        f"replace it with {cid}'s appearance subject"))
                    break
    return out


def _orphan_detail_issues(contis: list[dict], bible: dict) -> list[dict]:
    """A detail of a character's body or clothing must name that character.

    "Park's polished shoe pins a receipt" with no character in the cut draws an
    ownerless shoe. If the beat names a cast member, the cut must carry that id
    in `characters`/`ref_ids`, and the beat should describe the visible piece
    with the card's anchors (suit, trousers, shoes) — not just "a shoe".
    """
    names: dict[str, set[str]] = {}
    for c in list(bible.get("characters", [])) + list(bible.get("objects", [])):
        n = c.get("name") or {}
        labels = {str(v).strip() for v in n.values() if str(v).strip()}
        if c.get("identifier_label"):
            labels.add(str(c["identifier_label"]).strip())
        names[str(c.get("id"))] = labels
    out: list[dict] = []
    for conti in sorted(contis, key=lambda c: int(c.get("page", 0))):
        page = int(conti.get("page", 0))
        for p in conti.get("panels", []):
            own = set(p.get("characters") or []) | set(p.get("ref_ids") or [])
            beat = str(p.get("beat") or "")
            for cid, labels in names.items():
                if cid in own:
                    continue
                if any(lbl and lbl in beat for lbl in labels):
                    out.append(validate.issue(
                        "error", "cut.orphan-detail",
                        f"page {page} panel {p.get('n')}",
                        f"the beat names {cid} but the cut does not carry it — "
                        "put the character in characters/ref_ids and describe "
                        "the visible piece with the card's anchors (garment, "
                        "trousers, shoes), not an ownerless object"))
                    break
    return out


def _layout_policy_issues(contis: list[dict], project: dict) -> list[dict]:
    """Five-panel base, adjacent-identical, windows, diagonals, panel mix."""
    cat = build.layout_catalog()
    if not cat:
        return []
    try:
        policy = json.loads(build._res(
            "manga-craft/templates/panel-layout-policy.json").read_text(encoding="utf-8"))
    except Exception:
        policy = {}
    by_id = {t["id"]: t for t in cat.get("templates", [])}
    hard = policy.get("hardRules") or {}
    rec = policy.get("recommended") or {}
    out: list[dict] = []
    rows: list[dict] = []
    for conti in sorted(contis, key=lambda c: int(c.get("page", 0))):
        n = int(conti.get("page", 0))
        tpl = str((conti.get("layout") or {}).get("template_id") or "").split("#")[0]
        if not tpl:
            out.append(validate.issue("error", "layout.missing", f"page {n}",
                                      "no layout.template_id"))
            continue
        meta = by_id.get(tpl)
        panels = len(conti.get("panels") or [])
        weights = (conti.get("layout") or {}).get("weights")
        focus_share = (conti.get("layout") or {}).get("focus_share")
        focus_n = conti.get("focus_cut")
        if meta is None:
            out.append(validate.issue(
                "warning", "layout.not-in-catalog", f"page {n}",
                f"{tpl} is not in the active catalog (legacy layout)"))
            rows.append({"page": n, "id": tpl, "panels": panels, "meta": {},
                         "weights": weights, "focus_share": focus_share,
                         "focus_n": focus_n})
            continue
        rows.append({"page": n, "id": tpl, "panels": panels, "meta": meta,
                     "weights": weights, "focus_share": focus_share,
                     "focus_n": focus_n})
        if int(meta.get("panelCount", panels)) != panels:
            out.append(validate.issue(
                "error", "layout.panel-count", f"page {n}",
                f"{tpl} has {meta.get('panelCount')} panels but the conti has {panels}"))

    # one composition, one page: the same base may not appear twice at all
    first_by_id: dict[str, int] = {}
    for row in rows:
        prev = first_by_id.get(row["id"])
        if prev is not None:
            out.append(validate.issue(
                "error", "layout.reused-base", f"page {row['page']}",
                f"{row['id']} is already on page {prev} — one layout is used "
                "once per episode, not repeated with smaller weights"))
        else:
            first_by_id[row["id"]] = row["page"]

    # different ids can still draw the same boxes: compare what the renderer
    # actually instantiates, not the id
    tier = project.get("canvas", {}).get("tier", "M")
    reading = project.get("reading_direction", "rtl")
    width, height = build.tier_size(tier)
    pol = build.layout_policy(project)
    vecs: dict[int, list[tuple]] = {}
    for row in rows:
        if not row["meta"]:
            continue
        try:
            boxes, _ = build.panel_boxes(row["id"], tier, reading,
                                         row.get("weights"),
                                         row.get("focus_share"),
                                         row.get("focus_n"), pol)
        except Exception:
            continue
        vecs[row["page"]] = [
            (b["bbox"][0] / width, b["bbox"][1] / height,
             b["bbox"][2] / width, b["bbox"][3] / height) for b in boxes]
        if build.uneven_gutters(vecs[row["page"]]):
            out.append(validate.issue(
                "error", "layout.uneven-gutters", f"page {row['page']}",
                "the gutters between neighbouring cuts are not one width — "
                "a 60px gap beside a 10px one reads as a broken page, not a "
                "layout"))
        areas = [max(0.0, (b["bbox"][2] - b["bbox"][0]) *
                     (b["bbox"][3] - b["bbox"][1])) for b in boxes]
        total_area = sum(areas) or 1.0
        fair = 1.0 / max(1, len(boxes))
        if len(boxes) >= 3 and min(areas) / total_area < 0.5 * fair:
            out.append(validate.issue(
                "error", "layout.panel-share", f"page {row['page']}",
                f"a cut holds only {min(areas) / total_area:.0%} of the page; "
                f"the fair share is {fair:.0%}, so no cut may fall below "
                f"{0.5 * fair:.0%}"))
        fn = row.get("focus_n")
        if isinstance(fn, int) and 1 <= fn <= len(areas):
            cap = min(0.45, fair + float(pol["focus_lead"]))
            if areas[fn - 1] / total_area > cap + 0.02:
                out.append(validate.issue(
                    "error", "layout.focus-share", f"page {row['page']}",
                    f"the focus cut holds {areas[fn - 1] / total_area:.0%} of "
                    f"the page; with {len(boxes)} cuts the cap is {cap:.0%}"))
        for b in boxes:
            bw = b["bbox"][2] - b["bbox"][0]
            bh = b["bbox"][3] - b["bbox"][1]
            if (bw < width * float(pol["min_panel_w"])
                    or bh < height * float(pol["min_panel_h"])
                    or (bh > 0 and bw / bh < float(pol["min_aspect"]))):
                out.append(validate.issue(
                    "error", "layout.panel-too-small", f"page {row['page']}",
                    f"a cut is {round(bw)}x{round(bh)}px — the project's "
                    "minimum panel size is not met"))
    for j, row in enumerate(rows):
        va = vecs.get(row["page"])
        if not va:
            continue
        for prev in rows[:j]:
            vb = vecs.get(prev["page"])
            if not vb or len(va) != len(vb) or prev["id"] == row["id"]:
                continue
            delta = sum(abs(x - y) for pa, pb in zip(va, vb)
                        for x, y in zip(pa, pb)) / (4 * len(va))
            if delta < 0.03:
                out.append(validate.issue(
                    "error", "layout.near-duplicate", f"page {row['page']}",
                    f"the panels sit within {delta:.1%} of page {prev['page']} "
                    f"({row['id']} vs {prev['id']}) — this is the same "
                    "composition, not a new page"))
                break

    # The episode's cut-count mix follows the policy distribution, not one
    # default. For a 3..5 project the policy's 5:60 / 4:20 / 3:8 renormalises
    # to about 68 / 23 / 9 percent; a small episode may drift by a page or two,
    # but a count nowhere near its share means the author repeated a default.
    if len(rows) >= 4:
        mix = rec.get("panelMix") or {}
        lo = int((project.get("panels") or {}).get("min") or 1)
        hi = int((project.get("panels") or {}).get("max") or 9)
        want = {int(k): float(v) for k, v in mix.items()
                if lo <= int(k) <= hi and float(v) > 0}
        total_w = sum(want.values())
        counts: dict[int, int] = {}
        for row in rows:
            counts[row["panels"]] = counts.get(row["panels"], 0) + 1
        if total_w:
            drift = max(2.0, len(rows) * 0.12)
            for cuts, weight in sorted(want.items(), reverse=True):
                expected = len(rows) * weight / total_w
                got = counts.get(cuts, 0)
                if abs(got - expected) > drift:
                    out.append(validate.issue(
                        "error", "layout.panel-mix", "episode",
                        f"{got} pages have {cuts} cuts; the mix asks for about "
                        f"{expected:.1f} ({weight / total_w:.0%}) — choose each "
                        "page's count from its information so the episode keeps "
                        "the 5-heavy distribution"))

    for i, row in enumerate(rows):
        meta = row["meta"]
        if not meta:
            continue
        if i and rows[i - 1]["id"] == row["id"] and hard.get("adjacentIdentical", True):
            out.append(validate.issue(
                "error", "layout.adjacent-identical", f"page {row['page']}",
                f"{row['id']} repeats the previous page"))
        group = meta.get("restrictionGroup")
        three = hard.get("horizontalThree") or {}
        if group and group == three.get("restrictionGroup") and three.get("enabled", True):
            gap = int(three.get("minimumInterveningPages", 4))
            prev = [r["page"] for r in rows[:i]
                    if r["meta"].get("restrictionGroup") == group]
            if prev and row["page"] - max(prev) - 1 < gap:
                out.append(validate.issue(
                    "error", "layout.repeat-window", f"page {row['page']}",
                    f"{group} reused within {gap} intervening pages"))
            window = int(three.get("rollingWindowPages", 20))
            maximum = int(three.get("maximumInWindow", 3))
            in_window = [r for r in rows if row["page"] - window < r["page"] <= row["page"]
                         and r["meta"].get("restrictionGroup") == group]
            if len(in_window) > maximum:
                out.append(validate.issue(
                    "error", "layout.window-limit", f"page {row['page']}",
                    f"{len(in_window)} {group} pages in the last {window} pages "
                    f"(max {maximum})"))

    max_diag = int(rec.get("diagonalMaxPer20", 1))
    for row in rows:
        if not row["meta"].get("diagonal"):
            continue
        window = [r for r in rows if row["page"] - 20 < r["page"] <= row["page"]
                  and r["meta"].get("diagonal")]
        if len(window) > max_diag:
            out.append(validate.issue(
                "error", "layout.diagonal-window", f"page {row['page']}",
                f"{len(window)} diagonal pages in 20 (max {max_diag})"))

    if len(rows) >= 20:
        counts: dict[int, int] = {}
        for row in rows:
            counts[row["panels"]] = counts.get(row["panels"], 0) + 1
        want = hard.get("mostCommonPanelCount", 5)
        if want is not None and counts:
            top = max(counts, key=counts.get)
            if top != want:
                out.append(validate.issue(
                    "error", "layout.panel-mix", "episode",
                    f"the most common panel count is {top}, expected {want}"))
    return out


def _lettering_capacity(conti: dict, project: dict) -> list[dict]:
    """Every cut must hold its own text at a readable size.

    The lettering pass can shrink to the floor, and a page of 10px words is a
    failed page even when every box technically fits. This is the check that
    happens at the conti itself: if the words need less than READABLE px, the
    cut is too small for the story it carries - re-split the page, enlarge the
    cut, or shorten the text.
    """
    out: list[dict] = []
    readable = 12.0
    mapping = build.assign_panels(conti, project)
    cuts = {int(p.get("n", 0)): p for p in conti.get("panels", [])}
    for t in conti.get("texts", []):
        if not (isinstance(t.get("bbox"), list) and len(t["bbox"]) == 4):
            out.append(validate.issue(
                "error", "text.not-placed", str(t.get("id")),
                "this text has no carrier box: the cut could not hold it at "
                "the page's type - enlarge the cut or shorten the line"))
    for t in conti.get("texts", []):
        n = int(t.get("panel_ref") or 0)
        lp = mapping["assigned"].get(n)
        if lp is None:
            continue
        base = lp.get("content_bbox") or lp.get("bbox")
        figures = compose.figure_slots(cuts.get(n, {}), base)
        src = t.get("source") or {}
        variants = [str(src[k]) for k in ("ko", "en", "ja") if src.get(k)]
        if not variants:
            variants = ["".join((t.get("lines") or {}).get("ko") or [])]
        _, box, _ = compose.author_box(
            base, figures, variants, str(t.get("kind") or "dialogue"),
            mapping["reading"], [], t.get("speaker") or None, readable,
            strict=True, floor=readable, bubble=str(t.get("bubble") or "round"),
        )
        if box is None:
            out.append(validate.issue(
                "error", "text.cut-too-small", str(t.get("id")),
                f"this cut cannot hold the text at {readable:.0f}px - re-split the "
                "page, enlarge the cut, or shorten the text (never squeeze it)"))
    return out


def check(slug: str, ep: str) -> list[dict]:
    root = Path(os.environ.get("CM_PROJECTS", REPO / "projects")) / slug
    project = json.loads((root / "project.json").read_text(encoding="utf-8"))
    pages_dir = root / "episodes" / ep / "pages"

    issues: list[dict] = []

    # ---- contis are the source; the plan is a derived summary of them
    contis = []
    for conti_path in sorted(pages_dir.glob("page-*.conti.json")):
        conti = json.loads(conti_path.read_text(encoding="utf-8"))
        contis.append(conti)

    plan_type: dict[int, str] = {}
    plan_path = root / "episodes" / ep / "plan" / "page-story-plan.json"
    if plan_path.is_file():
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        issues += validate.validate_derived_plan(plan, contis, project)
        plan_type = {
            int(p.get("page", 0)): str(p.get("page_type") or "")
            for p in plan.get("pages", [])
        }
    else:
        issues.append(validate.issue("error", "episode.no-plan", "plan",
                                      "page-story-plan.json is missing"))

    # ---- contis: layout agreement, canvas, and lettering capacity
    for conti in contis:
        issues += validate.validate_conti(conti, project)
        issues += _lettering_capacity(conti, project)

    issues += validate.validate_episode(contis, project)
    issues += _layout_policy_issues(contis, project)
    bible_path = root / "bible" / "characters.json"
    if bible_path.is_file():
        bible = json.loads(bible_path.read_text(encoding="utf-8"))
        issues += _orphan_detail_issues(contis, bible)
        issues += _caption_names_issues(pages_dir, bible, project)

    # ---- artwork: the artist's page must cover every panel and text
    conti_by_page = {int(c.get("page", 0)): c for c in contis}
    art_pages: set[int] = set()
    for art_path in sorted(pages_dir.glob("page-*.art.json")):
        try:
            art = json.loads(art_path.read_text(encoding="utf-8"))
        except Exception as exc:
            issues.append(validate.issue("error", "art.bad-json", art_path.name,
                                         f"artwork is not parseable: {exc}"))
            continue
        art_page = int(art.get("page", 0) or 0)
        art_pages.add(art_page)
        conti = conti_by_page.get(art_page)
        if conti is None:
            issues.append(validate.issue("warning", "art.no-conti", art_path.name,
                                         "artwork has no matching conti page"))
            continue
        issues += validate.validate_artwork(art, conti)
    for page_n in sorted(conti_by_page):
        if page_n not in art_pages:
            issues.append(validate.issue(
                "warning", "art.not-checked", f"page {page_n}",
                "there is no artwork file for this page - its art is not checked"))

    # ---- the same check, straight off the layout boxes
    seen: dict[str, int] = {}
    seen_shape: dict[tuple, int] = {}
    index_by_id = {row["id"]: row for row in build.layout_index()}
    for conti in contis:
        tpl = (conti.get("layout") or {}).get("template_id")
        where = f"page {conti.get('page', '?')}"
        if not tpl:
            issues.append(validate.issue("error", "episode.no-layout", where,
                                         "no layout.template_id"))
            continue

        layout = load_layout(tpl)
        if layout is not None:
            for p in shape_problems(layout, conti.get("split")):
                issues.append(validate.issue("error", "layout.wrong-shape", where, p))

        # the same geometry under another template id is still the same
        # page shape: an episode must not repeat a page composition
        mapping = build.assign_panels(conti, project)
        pw, ph = mapping["width"], mapping["height"]
        boxes = [p["bbox"] for p in mapping.get("panels", [])]
        areas = [float((b[2] - b[0]) * (b[3] - b[1])) for b in boxes]
        total = sum(areas) or 1.0
        big = max(range(len(boxes)), key=lambda i: areas[i]) if boxes else None
        if big is None:
            continue
        bb = boxes[big]
        cx = (bb[0] + bb[2]) / 2 / pw
        cy = (bb[1] + bb[3]) / 2 / ph
        # the page's composition, coarsely: how many cuts, and where the
        # dominant one sits. Two layouts that differ only in a few percent
        # still read as the same page shape and count as a repeat.
        # the whole proportion vector is the page's shape: two pages built on
        # the same base with different weights are different compositions
        sig = (
            len(boxes),
            tuple(round(a / total, 2) for a in areas),
        )
        if sig in seen_shape:
            issues.append(validate.issue(
                "error", "episode.repeat-shape", where,
                f"this page composition is the same as page {seen_shape[sig]} "
                f"(template {tpl} vs its twin) - give each page its own cut shape"))
        else:
            seen_shape[sig] = int(conti.get("page", 0))

        # composition policy: a horizontal band page is the default. A big
        # side panel beside a small column is a character page (a full-body
        # figure), and a big top/bottom panel is a moment page. Using the
        # character shape for an ordinary page is what made one template
        # family repeat across the episode.
        row = index_by_id.get(str(tpl).split("#")[0])
        if row is not None and conti.get("layout"):
            focus = plan_type.get(int(conti.get("page", 0)), "")
            page_type = str(conti.get("page_type") or focus)
            wants_character = page_type in ("character_intro", "reaction")
            wants_moment = page_type in ("character_intro", "reaction", "reveal", "action")
            orient = row.get("orientation")
            dn = int(row.get("dominant_n") or 0)
            boxes = row.get("bboxes") or []
            if 1 <= dn <= len(boxes):
                bb = boxes[dn - 1]
                cx = (bb[0] + bb[2]) / 2
                cy = (bb[1] + bb[3]) / 2
                side = cx < 0.4 or cx > 0.6
                if orient == "mixed" and side and not wants_character:
                    issues.append(validate.issue(
                        "error", "layout.big-side-without-character", where,
                        "the big side panel is for a character page (a full-body "
                        "figure); this page is not that - use horizontal bands"))
                if orient == "mixed" and not side and not wants_moment:
                    issues.append(validate.issue(
                        "error", "layout.big-panel-without-focus", where,
                        "a dominant top/bottom panel is for a person or a key "
                        "moment; this page has neither - use horizontal bands"))
                if orient == "columns" and not row.get("equal"):
                    issues.append(validate.issue(
                        "error", "layout.columns-not-montage", where,
                        "full-height columns are for an equal montage; use "
                        "horizontal bands"))

        # the page's focus cut - the one carrying the most dialogue - must be
        # in the largest panel. Choosing a template by panel count alone puts
        # the small panel on the important line.
        talk: dict[int, int] = {}
        for t in conti.get("texts", []):
            if str(t.get("kind") or "") not in ("dialogue", "thought", "shout"):
                continue
            src = t.get("source") or {}
            lines = t.get("lines") or {}
            body = src.get("ko") or next(iter(src.values()), "")
            if not body:
                body = "".join(lines.get("ko") or [])
            n = t.get("panel_ref")
            if isinstance(n, int) and n in mapping["assigned"]:
                talk[n] = talk.get(n, 0) + len(str(body))
        if talk:
            focus_n = max(talk, key=talk.get)
            area = lambda b: float((b[2] - b[0]) * (b[3] - b[1]))
            cut_box = mapping["assigned"][focus_n].get("bbox")
            biggest = max(
                (area(p["bbox"]) for p in mapping.get("panels", [])),
                default=0.0,
            )
            if cut_box and area(cut_box) < biggest - 1.0:
                issues.append(validate.issue(
                    "error", "layout.focus-not-largest", where,
                    f"the cut with the most dialogue is panel {focus_n}, but its "
                    "panel is not the page's largest - the dominant panel must "
                    "carry the focus cut"))

    # ---- lettering against the figures: a balloon never covers a face.
    # The current conti of every page is checked, whether or not a sheet or
    # prompt was rebuilt: the page state is the truth, not a stale artifact.
    for page_n, conti in sorted(conti_by_page.items()):
        issues += _lettering_over_heads(conti, project)
        issues += _composition_issues(conti, project)

    # ---- prompts: parse, required fields, canvas
    prompts_dir = root / "episodes" / ep / "prompts"
    prompt_pages: set[int] = set()
    for prompt_path in sorted(prompts_dir.glob("page-*.prompt.txt")):
        text = prompt_path.read_text(encoding="utf-8")
        sheet_path = pages_dir / prompt_path.name.replace("prompt.txt", "sheet.json")
        width, height = None, None
        if sheet_path.is_file():
            sheet = json.loads(sheet_path.read_text(encoding="utf-8"))
            width, height = sheet.get("width"), sheet.get("height")
        # a prompt file older than its conti is a stale artifact, not the
        # page: the editor compiles the current conti live. It is not checked,
        # but "not checked" is surfaced - never silently passed.
        page_no = int(prompt_path.stem.split("-")[1].split(".")[0])
        prompt_pages.add(page_no)
        conti_path = pages_dir / f"page-{page_no:03d}.conti.json"
        if conti_path.is_file() and conti_path.stat().st_mtime > prompt_path.stat().st_mtime:
            issues.append(validate.issue(
                "warning", "prompt.not-checked", f"page {page_no}",
                "the stored prompt is older than the conti - it is not checked "
                "(compile the page again to verify it)"))
            continue
        try:
            obj = json.loads(text[text.index("{"):])
        except Exception as exc:
            issues.append(validate.issue("error", "prompt.bad-json", prompt_path.name,
                                         f"prompt is not parseable: {exc}"))
            continue
        for i in validate.validate_prompt(obj, width or 0, height or 0, project):
            issues.append({**i, "where": f"{prompt_path.name}/{i.get('where', '')}"})

        # the compiled caption decides what the preview draws. A spoken line
        # whose caption resolves to plain lettering or a rectangle has lost
        # its balloon, even if the conti still has one.
        page_no = int(prompt_path.stem.split("-")[1].split(".")[0])
        conti = conti_by_page.get(page_no) or {}
        by_ref = {str(t.get("id")): t for t in conti.get("texts", [])}
        for it in obj.get("items", []):
            if it.get("label") != "text":
                continue
            src = by_ref.get(str(it.get("ref_id")))
            if not src:
                continue
            kind = str(src.get("kind") or "").lower()
            if kind not in ("dialogue", "thought", "shout"):
                continue
            style = preview_model._text_style(str(it.get("caption") or ""))
            if style not in ("balloon", "thought"):
                issues.append(validate.issue(
                    "error", "text.dialogue-without-balloon",
                    f"{prompt_path.name}/{it.get('ref_id')}",
                    f"the compiled caption draws a {style} carrier for a spoken "
                    "line - a spoken line must be a balloon"))

    for page_n in sorted(conti_by_page):
        if page_n not in prompt_pages:
            issues.append(validate.issue(
                "warning", "prompt.not-checked", f"page {page_n}",
                "there is no stored prompt for this page - it is not checked "
                "(the editor compiles it live)"))

    return issues


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--ep", default=None)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    root = Path(os.environ.get("CM_PROJECTS", REPO / "projects")) / args.slug
    if not root.is_dir():
        print(f"no project {args.slug!r} under projects/")
        return 2

    ep = args.ep
    if ep is None:
        eps = sorted(p.name for p in (root / "episodes").iterdir() if p.is_dir())
        if not eps:
            print(f"project {args.slug!r} has no episodes")
            return 2
        ep = eps[0]

    issues = check(args.slug, ep)
    if args.json:
        print(json.dumps(issues, ensure_ascii=False, indent=2))
    else:
        if not issues:
            print(f"{args.slug}/{ep}: everything checks out")
        for i in issues:
            print(f"[{i['level']:7}] {i['where']}: {i['message']}")
        errs = validate.errors(issues)
        print(f"\n{len(errs)} error(s), {len(validate.warnings(issues))} warning(s)")
    return 1 if validate.errors(issues) else 0


if __name__ == "__main__":
    raise SystemExit(main())
