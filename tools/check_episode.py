#!/usr/bin/env python3
"""Check one episode's manuscripts with the same rules the app enforces.

    python tools/check_episode.py <project-slug> [--ep <episode>] [--json]

The rules live in one place: `app.validation.episode.check`. This script is only
the command line around it, so the CLI and the app cannot disagree.
"""
from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "app" / "backend"))
sys.stdout.reconfigure(encoding="utf-8")

from app.stages import validate  # noqa: E402
from app.validation.episode import check  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("slug")
    ap.add_argument("--ep", default=None)
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--explain", action="store_true",
                    help="emit why/evidence/fix for every issue")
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

    issues = check(args.slug, ep, root)
    if args.explain:
        from app.validation.explain import explain_issues
        print(json.dumps(explain_issues(args.slug, ep, issues, root),
                         ensure_ascii=False, indent=2))
        return 1 if validate.errors(issues) else 0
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
