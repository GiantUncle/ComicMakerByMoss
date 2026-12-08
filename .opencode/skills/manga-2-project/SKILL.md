---
name: Manga 2 Project
description: Run once per project. Writes projects/<slug>/project.json — output mode, canvas tier, reading direction, the three languages, art style, the panel-count range every page must stay inside, and the project's layout/prompt settings. Use after the first episode's source is approved.
---

# Project

**Requires** — `episodes/<ep>/source/APPROVED` for the first episode.
**Produces** — `projects/<slug>/project.json`.
**Gate** — none; an existing `project.json` is reported and left alone unless the
user asks to change it.

Canvas sizes come from `../manga-craft/prompt-formats.md` §6 and
`../manga-craft/templates/layouts.json`.

## Steps

1. If `project.json` exists, report its settings in one line and stop unless the
   user asked to change one.
2. Read `wizard.json` and `episodes/<ep>/source/assessment.json` — they carry the
   answers already given. The **assessment** is the proposal: its `episode_pages`,
   `panel_range`, `band` (floor / recommended / ceiling) and `page_total_basis`.
   Confirm those first, one at a time:
   - "판정: 16페이지 (하한 12 · 상한 24). 16으로 갈까요, 다른 수로 할까요?"
   - "컷 범위 3~5. 이대로 갈까요?"
   The band is advice; the user may choose another multiple of 4 in 4..32. If they
   do, update `episode_pages` (and `panels` if the range changes) and say the
   assessment's breakdown will be re-cut to that count.
3. Ask only for what is missing: reading direction, canvas tier, art style,
   languages.
4. Write `project.json`:

```jsonc
{
  "slug": "talk-show",
  "mode": "manga",                          // manga | comic
  "canvas": { "tier": "M", "ratio": "a4_portrait" },
  "reading_direction": "rtl",               // rtl | ltr
  "languages": { "default": "ko", "all": ["ko", "en", "ja"] },
  "art_style": "fkey_painterly",
  "panels": { "min": 3, "max": 5 },         // every page stays inside this range
  "page_unit": 4,
  "cut_mode": "balanced",                   // template | balanced | free
  "title": { "ko": "…", "en": "…", "ja": "…" },
  "episodes": ["ep01"]
}
```

5. `canvas.tier` is a key in the layout library's `sizes` table — `S`, `M`, `L`
   or `XL`. The pixel size is derived from it, so a tier change is a recompile,
   not a redraw.
6. `panels.min` and `panels.max` bound every page in the project. A page outside
   the range does not save.
7. `languages.all` is the set every text entry is authored in. `default` is what
   a new view shows.

## Done when

- `project.json` parses and every key above is present.
- `panels.min` <= `panels.max`, both within 1..8.

## Hand over

Say the settings are locked.
