"""Object rules: a beat may not name an object the cut does not carry."""

from __future__ import annotations

from ..stages import build
from .issues import issue

def orphan_detail_issues(contis: list[dict], bible: dict) -> list[dict]:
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
                    out.append(issue(
                        "error", "cut.orphan-detail",
                        f"page {page} panel {p.get('n')}",
                        f"the beat names {cid} but the cut does not carry it — "
                        "put the character in characters/ref_ids and describe "
                        "the visible piece with the card's anchors (garment, "
                        "trousers, shoes), not an ownerless object"))
                    break
    return out


