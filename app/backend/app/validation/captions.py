"""Caption rules: a cut is drawn alone, so a caption names appearance."""

from __future__ import annotations

import json
from pathlib import Path

from .issues import issue

def caption_names_issues(pages_dir: Path, bible: dict,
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
                    out.append(issue(
                        "error", "caption.name-only",
                        f"page {page} {item.get('note') or item.get('label')}",
                        f"the caption names {name}; a cut is drawn alone, so "
                        f"replace it with {cid}'s appearance subject"))
                    break
    return out


