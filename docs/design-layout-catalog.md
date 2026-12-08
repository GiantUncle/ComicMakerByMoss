# Design: layout catalog — 79 main + our extensions

Status: **decided and specified** · 2026-12-08
Source main: JP `MangaAgentsStudio-A` panel templates (79, RTL) ·
English edition as an LTR reference · our catalog = extension pool

## 0. Decisions

1. **The 79 are the main catalog.** They are the base the picker and the layout
   stage use. Our 209 are an **extension pool**, not a second catalog.
2. **No stored preview images.** The picker and the page draw the layout from the
   JSON/polygons in code, on demand. Development stays asset-light.
3. **Five panels is the base.** The source's 60% five-panel intent is accepted.
   Four and six panels are the usable secondary shapes; two/three panels are for
   impact beats, not the default.
4. **Prune high-similarity layouts.** The repeated "tall left + two/three small
   right cells" family is garbage data. Remove/retire near-duplicates.
5. **Frequency/usage imitate the source distribution.** Five-panel-centric, with
   the source's frequency classes and usage vocabulary.
6. **Separate reference from editable.** Add `origin` / `catalog_role` /
   `editable` fields: source data is reference (read-only), our data is the
   editable extension. If the usage criteria are unclear, the field still lets us
   keep the two apart and keep improving ours.

## 1. One catalog, two origins

```
origin = "source" | "extension"
catalog_role = "main" | "extension"
editable = false | true
```

| origin | catalog_role | editable | count | role |
|---|---|---|---:|---|
| `source` | `main` | `false` | 79 | base catalog, picker default |
| `extension` | `extension` | `true` | after pruning | added shapes, reviewed/edited |

- The picker defaults to **main**; an `extensions` toggle shows ours.
- `layouts_search` and `pages_relayout` use both; results carry `origin`.
- A template can be **promoted** to the main view after review
  (`catalog_role: "main"`, `origin` stays `extension`), but the source 79 remain
  read-only.
- The source is the JP catalog (right-to-left); the English catalog is an LTR
  reference. Geometry IDs are physical; the reading order is a separate field, so
  an RTL project can use the same shapes with RTL numbering.

## 2. Schema

### 2.1 Catalog

```json
{
  "schemaVersion": 1,
  "name": "Comic panel layout library",
  "date": "2026-12-08",
  "locale": "ko-KR",
  "main": { "source": "MangaAgentsStudio-A", "count": 79, "reading": "rtl" },
  "canvas": {
    "width": 1000, "height": 1500,
    "coordinateUnit": "SVG user units",
    "origin": "Top left", "xDirection": "Right", "yDirection": "Down",
    "frameInset": 60, "frameStroke": 5
  },
  "readingDirection": "Right to left, then top to bottom",
  "tiltDefinition": "A right-leaning divider has its bottom farther right.",
  "policyPath": "config/panel-layout-policy.json",
  "templateCount": 0,
  "templates": []
}
```

### 2.2 Template

```json
{
  "id": "P5-212-rl-normal-straight",
  "origin": "source",
  "catalogRole": "main",
  "editable": false,
  "name": "5 panels · 2-1-2 · right-left",
  "summary": "...",
  "panelCount": 5,
  "family": "2-1-2",
  "rows": [2, 1, 2],
  "rowHeightRatios": [0.33, 0.33, 0.33],
  "splitPositionsFromLeft": [0.43, 0.5, 0.57],
  "widthPattern": "First split wider right, next wider left",
  "shortWidePanel": false,
  "verticalTilt": 0,
  "horizontalTilt": 0,
  "diagonal": false,
  "frequency": "Core layout",
  "usage": ["Dialogue", "Key beat", "Tension"],
  "extra": false,
  "restrictionGroup": null,
  "baseTemplateId": null,
  "readingDirection": "Right to left, then top to bottom",
  "panels": [
    { "id": "panel-01", "order": 1, "row": 1, "position": "Right", "role": "Standard",
      "polygon": [[...]] }
  ],
  "modifiers": [],
  "assets": { "json": "panel-templates/json/P5-212-rl-normal-straight.json" },

  "focus": { "n": 1, "share": 0.34, "position": "tier 0" },
  "our": { "weights": { "1": 0.34 }, "signature": "..." }
}
```

**Assets:** `json` only. `svg`/preview/guide are **generated on demand** from
`panels[].polygon`; no `previews/`, `png/` or stored images.

## 3. Import the 79 as main

- Read the JP catalog (RTL) and copy its 79 templates.
- Set `origin: "source"`, `catalog_role: "main"`, `editable: false`.
- Preserve IDs, polygons, families, usage, frequency, restriction groups,
  modifiers, base IDs.
- Keep the English catalog as an LTR reference only (for comparison/testing).
- A source template is never edited in place. If we need a variant, we add an
  extension with `base_template_id` pointing at it.

## 4. Extend with ours

- Take our 209 (13 tier + 196 MOSS).
- Map each to a source family/base:
  - same panel count;
  - closest geometry (section 5);
  - `base_template_id` = the closest source ID.
- Keep our `focus`, `weights`, `source`, `signature` in the `our` block.
- Set `origin: "extension"`, `catalog_role: "extension"`, `editable: true`.
- Extensions are shown under the `extensions` toggle and used only when they add
  a shape/purpose the main catalog lacks.

## 5. Similarity pruning (delete the garbage)

The user's example — a tall left column plus two or three small right cells — is
one family repeated many times. Prune it.

### 5.1 Similarity measure

For two layouts with the same panel count:

1. Normalize boxes/polygons to the page.
2. Match panels greedily by centroid distance.
3. `similarity = mean IoU(matched boxes)`.
4. Also require the same `rows` and `splitPositionsFromLeft` pattern (within
   0.03) to call it a duplicate.

A pair is a duplicate when `similarity >= 0.92` **and** the row/split pattern
matches.

### 5.2 Priority (which one survives)

1. `source` main beats `extension`.
2. Within extensions: higher `focus.share` (more useful dynamic range) → simpler
   `family` → lower panel count → stable ID.
3. If an extension has a unique `diagonal`/`modifier`/`focus` the main lacks,
   keep it even if similar; mark `distinct: true`.

### 5.3 Retirement

- Remove duplicates from the **active** catalog.
- Record them in `config/catalog-pruned.json`:
  `{id, similar_to, reason, kept, ts}`.
- Do not delete files until the list is reviewed; the picker never shows a
  retired ID.
- Repeat within the source 79? No — the 79 is already curated; only validate it.

## 6. Frequency and usage

### 6.1 Panel-count distribution (project default)

| panels | share | role |
|---:|---:|---|
| 5 | **60%** | base |
| 4 | 20% | secondary |
| 6 | 10% | secondary |
| 3 | 8% | impact / sparing |
| 2 | 2% | impact / special |
| 1 | special | splash, not in the mix |

This follows the source's five-panel-centric intent, with 4/6 usable and 2/3 for
impact beats. Short works and user instructions override it.

### 6.2 Frequency class

| class | templates |
|---|---|
| `Core layout` | 5-panel straight (main) |
| `Standard` | 4-panel, 6-panel, 5-panel straight extensions |
| `Use sparingly` | 5-panel diagonal, 4-panel diagonal, 3-panel |
| `Frequency limited` | horizontal-three variants |
| `Special use` | 2-panel, 1-panel, breakout, time-passage |

### 6.3 Usage vocabulary

Use the source's usage tags and map them to our page types:

| source usage | our page_type |
|---|---|
| Opening, Establishing scenery | `character_intro`, `transition` |
| Character entrance, Full-length figure at a doorway | `character_intro` |
| Key beat, Major reveal, Sudden turn | `reveal`, `action` |
| Dialogue, Successive dialogue, Action and reaction | `dialogue`, `debate` |
| Tension, Conflict | `debate`, `action` |
| Everyday scene, Small movements | `process`, `montage` |
| Quiet reaction, Afterbeat | `reaction`, `transition` |
| Time passage, Breath-held pause | `montage`, `transition` |

Curation is stored in `config/catalog-overrides.json` for extensions and in the
source-owned main metadata for the 79 (read-only). The `origin` field keeps the
two reviewable.

## 7. Policy

```json
{
  "schemaVersion": 1,
  "hardRules": {
    "horizontalThree": {
      "enabled": true, "restrictionGroup": "horizontal-three",
      "includeDiagonalVariants": true,
      "minimumInterveningPages": 4, "rollingWindowPages": 20,
      "maximumInWindow": 3
    },
    "mostCommonPanelCount": 5,
    "adjacentIdentical": true
  },
  "recommended": {
    "panelMix": { "5": 60, "4": 20, "6": 10, "3": 8, "2": 2 },
    "diagonalMaxPer20": 1
  }
}
```

- `mostCommonPanelCount: 5` for plans of 20+ pages.
- 2/3-panel impact pages are allowed within the 8%/2% mix; a page may exceed the
  mix when the scene is an impact/reveal, recorded in the page plan.
- The source's 5-panel dominance is now the project default, not a mere preset.

## 8. Build and validation (no stored previews)

### 8.1 Build

```
python tools/build_layout_catalog.py \
  --main <jp-79-catalog> \
  --extensions <our-tier.json> <our-moss-layouts.json> \
  --overrides config/catalog-overrides.json \
  --pruned config/catalog-pruned.json \
  --policy config/panel-layout-policy.json \
  --out app/frontend/public/layout-catalog.json
```

Steps: import main → derive geometry for extensions → merge overrides → prune
similarity → validate → emit JSON. **No PNG/preview generation.**

### 8.2 Catalog check

```
python tools/check_layout_catalog.py app/frontend/public/layout-catalog.json
```

- unique IDs; `panelCount == len(panels)`;
- polygons inside the canvas; no overlaps beyond gutters;
- `family` consistent with `rows`;
- `origin`/`catalog_role` present;
- every main/extension has `usage`/`frequency`;
- no active pair with similarity ≥ 0.92;
- restriction groups non-empty and shared;
- `focus.share` in 0..1.

### 8.3 Plan check

```
python tools/validate_panel_plan.py <plan.json>
```

- panel mix (warning/error per project);
- `mostCommonPanelCount` for 20+ pages;
- horizontal-three gap/window/limit;
- adjacent identical;
- diagonal max per 20;
- focus largest; shape match.

## 9. Integration

- `derive_templates` returns `origin`, `catalogRole`, `frequency`, `usage`,
  `restrictionGroup`.
- `layouts_search` defaults to `origin: source` (main); `include_extensions: true`
  adds ours.
- `pages_relayout` chooses from main first; extensions only when they add a shape
  or purpose; records `origin` and `reason`.
- Picker draws the layout **on demand** from polygons (SVG); no image assets.
- MCP guide `layout_rule` documents main vs extension and the distribution.

## 10. Phases

| Phase | Work |
|---|---|
| L0 | import the 79 (JP, RTL); schema + `origin` fields |
| L1 | similarity pruning of our 209 against main and within; `catalog-pruned.json` |
| L2 | derive geometry for extensions; usage/frequency/restriction metadata |
| L3 | policy + catalog/plan validators |
| L4 | `layouts_search`/`pages_relayout`/picker with on-demand drawing |
| L5 | expand the source pool with unique shapes (2-panel unequal, breakout, time passage) |

## 11. Acceptance

1. The active catalog contains the 79 main entries with
   `origin: "source"`, `editable: false`.
2. Our extensions are pruned: no active pair with similarity ≥ 0.92 and the same
   row/split pattern.
3. The 5-panel share is the base; 4/6 are usable; 2/3 are impact.
4. No `previews/`, `png/` or stored preview assets are produced; the picker and
   page draw from JSON.
5. `horizontal-three` reuse inside 4 pages fails; adjacent identical fails;
   2/3 impact pages are allowed with a recorded reason.
6. The focus cut is the largest; extension `focus`/`weights` still work.
7. Every template has `usage`, `frequency`, `family`, `rows`,
   `splitPositions`, `panels[].polygon`.

## 12. Open thresholds

1. Duplicate threshold: **0.92** (recommended). Lower (0.90) prunes more, higher
   (0.95) keeps more.
2. Do we keep pruned entries only in `catalog-pruned.json`, or delete the files
   after review? (Recommend the JSON list; the active picker excludes them.)
3. Can an extension be promoted to the main view? (Recommend yes, marked
   `catalog_role: "main"` with `origin: "extension"`; the source stays read-only.)
4. Do we include the source's 79 in the project's own `layouts.json` or load it
   from a read-only main file? (Recommend a read-only main file + a merged index.)
