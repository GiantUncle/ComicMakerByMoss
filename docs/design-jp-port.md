# Design: porting MangaAgentsStudio-A (JP) into our pipeline

Status: **proposal for review** · Scope: manga mode, stages 1–7 · 2026-12-08
Source: `potechitakusan/MangaAgentsStudio-A` (JP, MIT) and `MangaAgentsStudio-A-Eng`

## 0. What the source is, and what we take

The source is a **knowledge + skills + helper-script kit** for producing manga with an
AI agent. It is not an application, not an MCP server, and not a renderer. Its
default is a right-opening Japanese page with **vertical Japanese lettering**;
the English edition is left-to-right with horizontal lettering.

We take:

- the **rules and vocabulary** (panel candidates, page purpose, layout proposals,
  vertical typesetting, review axes);
- the **direction model** (vertical default for Japanese, horizontal for English);
- the **checklists** that can become `verify_run` rules.

We do **not** take:

- its file-based project workflow (we have MCP stages);
- its NovelAI / PixAI cost and WebUI code;
- its PSD / imagegen pipeline (stages 8–9 are out of scope here).

The rest of this document is the port plan, split into the three requested
categories: **add**, **enhance**, **replace**.

## 1. The priority: a real direction model, not a heuristic

Today our conti has a `vertical` flag, and the renderer falls back to
`isVertical(h, w, lines)` when the flag is absent. That is a guess. The source
makes the direction an explicit production decision:

- Japanese dialogue and monologue are **vertical by default**; short in-world
  descriptions may be horizontal (`docs/knowledge/japanese-manga-readability.md`).
- The Japanese conti table has a column literally named
  **「セリフ・内語と話者（採用した文字方向）」** — dialogue, inner voice, speaker,
  and **the adopted text direction** (`templates/manga-project/docs/story/TEXT-STORYBOARD.md`).
- English is horizontal, left-to-right (`MangaAgentsStudio-A-Eng`).

We need three levels of resolution, with a toggle:

```
project.lettering.direction = "vertical" | "horizontal" | "auto"
page.text_direction        = "vertical" | "horizontal" | null   (optional override)
text.direction             = "vertical" | "horizontal"          (per carrier)
```

`auto` is **not** a language rule. It is only a convenience for new texts: it
starts from a house default and can be overridden anywhere. **Language and
direction are two independent selectors:**

| language \ direction | vertical | horizontal |
|---|---|---|
| `ja` | Japanese vertical (default) | Japanese horizontal (signs, intentional use) |
| `ko` | Korean vertical (columns, top-aligned) | Korean horizontal (default) |
| `en` | English vertical (rare; columns) | English horizontal (default) |

Any pairing is valid. The **language** decides punctuation and glyph handling;
the **direction** decides flow, alignment, wrapping and aspect. Do not derive one
from the other.

The UI therefore has two independent controls at every level:

1. **Language** — `ko` / `en` / `ja` (the text content and punctuation policy).
2. **Direction** — `세로쓰기` / `가로쓰기` (the writing flow).

The three levels are:

1. **Project settings** — default direction and the auto-by-language table.
2. **Page toolbar** — a visible `세로쓰기 / 가로쓰기` toggle that overrides the page.
3. **Text inspector** — per-carrier override, for a horizontal sign inside a
   vertical page, or a vertical monologue inside a horizontal page.

The panel reading direction stays separate:

```
project.reading_direction = "rtl" | "ltr"
conti.layout.reading       = "rtl" | "ltr"
```

Text direction says how the words run **inside a carrier**; reading direction says
how the **page and panels** are read. Vertical = columns right-to-left,
top-aligned (any language). Horizontal = rows left-to-right (or the project's
reading direction). A Korean vertical page is valid; a Japanese horizontal page is
valid. Do not derive the page direction from the text direction, or the text
direction from the language.

## 2. Vertical writing rules we adopt

These rules are Japanese-specific. Korean/English vertical writing uses the same
**flow** (columns top-to-bottom, right-to-left, top-aligned) but not the Japanese
punctuation and glyph rules; those are keyed by language, not by direction.

From `docs/knowledge/japanese-manga-readability.md` and the JP
`templates/manga-project/docs/story/TEXT-STORYBOARD.md`:

1. **Columns.** Vertical text runs top-to-bottom, columns right-to-left. Each
   column is **top-aligned** (上詰め); a short column is not pushed to the middle
   or bottom.
2. **Punctuation.**
   - No `。` in dialogue or narration; the sentence break is a line/box break.
   - `、` only when the body is **20+ characters** and the comma is needed to
     split a long line; never below 20.
   - Count a connected balloon/narration group as **one** body.
   - Use the text before adding commas; do not pad to 20.
3. **Line breaks.** Break at phrase boundaries and breath points, not at a fixed
   character count. The conti stores the lines; the renderer does not invent
   them.
4. **Vertical glyphs.** Rotate long vowels, dashes, waves, brackets, ellipses;
   position small kana and punctuation; two-digit numbers as 縦中横.
5. **Balloon types.** `speech` (oval), `whisper` (dashed), `shout` (spike),
   `flash` (radiating), `narration` (rect), `monologue` (no border, white halo).
   The tail points at the speaker's mouth; keep out of faces, hands, and props.
6. **Safe area.** Text stays inside the project's text-safe area (the source
   uses 160px at 2000×3000; we scale by the canvas).
7. **Final size.** Check at the published size, not by zooming in.

### 2.1 Direction-aware aspect

Our current rule is horizontal: `width / height ≤ 3` for speech, `2.5` for
thought, `4` for narration, minimum `1:1`. For vertical text the box is tall, so
the rule must invert:

| carrier | horizontal max | vertical max |
|---|---:|---:|
| speech | `w/h ≤ 3` | `h/w ≤ 3` |
| thought | `w/h ≤ 2.5` | `h/w ≤ 2.5` |
| narration | `w/h ≤ 4` | `h/w ≤ 4` |
| plain | unconstrained | unconstrained |

Minimum is `1:1` in both directions. The checker reports
`text.aspect-too-wide` (horizontal) or `text.aspect-too-tall` (vertical).

### 2.2 Lines are authored, not re-wrapped

The conti already stores `lines.ko/en/ja`. The renderer must draw those lines
as-is:

- vertical → each stored line is one column;
- horizontal → each stored line is one row;
- if `lines` is missing, auto-wrap and emit `text.auto-wrapped` (a warning, never
  a silent fit);
- never shrink the font to fit.

This keeps the B-box truth and makes the Japanese 20-character comma rule
auditable at the conti.

## 3. Add / Enhance / Replace

### 3.1 Add (features we do not have)

| # | Feature | Source | Why |
|---|---|---|---|
| A1 | Vertical/horizontal lettering toggle (project/page/text) | JP readability, JP text storyboard | Japanese default; explicit and per-carrier |
| A2 | JP punctuation policy (no `。`, `、` only 20+ and needed) | JP readability | A checker rule, not a style note |
| A3 | Vertical wrapper and glyph handling (top-align, rotate, tate-chu-yoko, small kana) | JP typesetting rules | Vertical text cannot use the current word wrapper |
| A4 | Page type taxonomy (`character_intro`, `dialogue`, `debate`, `montage`, `process`, `reaction`, `reveal`, `action`, `transition`) | `00-manga-basics`, `01-conversion` | One universal rule cannot express intentional repetition |
| A5 | Panel-candidate fields: focal subject, distance/angle, visible action/reaction, sound, “understanding/pause” | `TEXT-STORYBOARD.md` | The conti currently has beat/shot but not the reader hand-off |
| A6 | 3-proposal layout (A readability, B showpiece, C rhythm) with rationale | `manga-enhanced-panel-layout` | Layout is a consequence of the conti; one template is not a decision |
| A7 | Showpiece panel (魅せゴマ) at scene start | `manga-enhanced-panel-layout` | Character/scene entrance needs a deliberate large image |
| A8 | Page-turn hook and payoff | `01-conversion`, `08-workflow-review` | The page must hand a question to the next page |
| A9 | Shot-distance rhythm and background-omission checks | `manga-enhanced-panel-layout` | Prevents a flat page of medium shots |
| A10 | Diagonal frame / bleed / overflow rules | `panel-layout-policy`, `00-manga-basics` | Diagonal only for strong moments; bleed ratios; balloons may cross panels |
| A11 | Review axes: story, immersion, cinema, readability, terminology | `skills/manga-*-review` | Geometry checks cannot judge these |
| A12 | 16 scene-supervision themes (allure, conflict, gag, grief, horror, payoff, revelation, romance, stature, trust, tsukkomi, urgency, ...) | `docs/knowledge/supervision/` | `page_type`/`intent` vocabulary |
| A13 | Character/prop/spatial continuity checklist | `00-manga-basics`, `cinema-review` | Faces, hands, props, left/right |
| A14 | Text-safe area and numbered layout reference | `page-layout.md`, `panel-layout-policy.md` | Prompt/reference discipline; no lettering at the trim |

### 3.2 Enhance (we have it, but it is weaker)

| # | Existing | Enhancement | Source |
|---|---|---|---|
| E1 | Conti prompt/schema | Add page_type, rhythm, focus_cut, cut `shape`/`focus`, panel-candidate fields; require `beats` | `TEXT-STORYBOARD`, `enhanced-panel-layout` |
| E2 | Page plan | Make it derived from the conti; add page_type/focus/cut shapes; no layout fields | conti-first design + `01-conversion` |
| E3 | Layout selection | From one template to 3 proposals + rationale + custom fallback; shape-aware (tall/wide) | `enhanced-panel-layout`, `panel-layout-policy` |
| E4 | Checker | Direction-aware aspect; punctuation; composition exceptions (`page_type`/`rhythm`/`intent`); balloon order/tail/face; safe area; page-turn | JP readability + panel policy |
| E5 | Preview / renderer | Vertical writing mode, top alignment, rotated glyphs, direction toggle, numbers outside boxes | JP typesetting |
| E6 | Prompt compiler | Numbered layout reference, panel notes, per-cut background instruction, vertical/horizontal lettering caption, exact dialogue | `panel-layout-policy`, `page-layout` |
| E7 | Character sheets | Add expression/pose anchors and “do not change” features; use the same appearance phrase every cut | `ai-production`, `character-consistency` |
| E8 | MCP guide/contracts | Page-type rules, direction model, new codes, review loop | this document |
| E9 | UI toolbar | Add the direction toggle; persist it like the other toggles | JP default + our toolbar |
| E10 | Page list/status | Show conti/plan/layout gates, direction, stale artifacts | our page list + conti-first |

### 3.3 Replace (our current approach is discarded)

| # | Current | Replacement | Why |
|---|---|---|---|
| R1 | Plan chooses `template_suggestion`, `panel_target`, `beats` before the conti | Conti authors content/cuts; page plan is derived; layout is stage 7 | The source's panel policy also decides layout after the panel script |
| R2 | Conti chooses `layout.template_id` from a menu and must match its panel count | Layout stage chooses from the conti's focus/shape; custom fallback | The cut must not be squeezed into a pre-picked shape |
| R3 | `isVertical(h, w, lines)` heuristic | Explicit `direction` at project/page/text | A guess makes vertical text unpredictable |
| R4 | Horizontal-only aspect rule | Direction-aware aspect (section 2.1) | Vertical boxes are tall by design |
| R5 | One universal composition rule (balance, no repeat) | Page-type/rhythm/intent-aware rules | Intentional repetition (process, montage, debate) is legal |
| R6 | A separate prompt stage / “compile again” gate | Prompt derived from conti + layout; no gate | The prompt is a function of the two artifacts |
| R7 | Auto-placement of text that ignores stored lines | Draw stored `lines`; auto-wrap only as a warning | B-box and line breaks are the author's decision |
| R8 | Balloon text fitted to a box by shrinking | Fixed font; split at sentence end or enlarge the cut | Same rule as JP typesetting; never shrink |

## 4. Data model changes

### 4.1 Project

```json
{
  "reading_direction": "rtl",
  "lettering": {
    "direction": "vertical",
    "auto_new_text": true,
    "punctuation": { "ja": "jp_manga", "ko": "standard", "en": "standard" },
    "safe_area": { "top": 0.04, "right": 0.04, "bottom": 0.04, "left": 0.04 }
  }
}
```

`direction` is the project default for any language. `auto_new_text` only decides
what a new text starts as; it never prevents `ko + vertical` or `ja + horizontal`.

### 4.2 Conti page and cut

```json
{
  "page": 1,
  "page_type": "character_intro",
  "rhythm": "varied",
  "focus_cut": 2,
  "text_direction": null,
  "panels": [
    {
      "n": 1,
      "shot": "insert",
      "shape": "wide",
      "focus": false,
      "beats": ["text"],
      "visible_action": "The receipts hit the back of his hand.",
      "understanding": "The receipts are not his.",
      "dialogue": [],
      "sfx": ["p1-sfx1"]
    }
  ],
  "texts": [
    {
      "id": "p1-d1",
      "kind": "dialogue",
      "direction": "vertical",
      "lines": { "ja": ["..."], "ko": ["..."], "en": ["..."] },
      "bbox": [309, 443, 965, 515],
      "font": 20.7
    }
  ]
}
```

### 4.3 Page plan (derived)

The plan gains `page_type`, `focus_cut`, `cut_shapes`, `rhythm`, and a
`text_direction` summary. It still has **no** `template_suggestion` or
`panel_target`.

### 4.4 Layout

```json
{
  "page": 1,
  "proposals": [
    { "id": "A", "title": "readability", "basis": "...", "template_id": "P3-21-straight" },
    { "id": "B", "title": "showpiece", "basis": "...", "template_id": "custom" },
    { "id": "C", "title": "rhythm", "basis": "...", "template_id": "P3-12-lean-left" }
  ],
  "chosen": "B",
  "template_id": "custom",
  "boxes": [[...]],
  "reference": "output/layout/page-001/reference.png"
}
```

The chosen layout writes the panel boxes to the sheet and the `layout` metadata
back to the conti for the prompt compiler.

## 5. Renderer and preview

- `ComicalBalloons` keeps the library shape (fill/outline/tail).
- The words layer gets `writing-mode`:
  - vertical: `vertical-rl`; columns top-aligned; `text-orientation: mixed`;
    rotate long vowels/dashes/brackets/ellipsis; small kana;
  - horizontal: `horizontal-tb`; left-to-right or the project's direction.
- The direction is resolved per text and passed from the conti; no height/width
  heuristic.
- Reading-order numbers move outside the carrier/face (a margin badge), not at
  the box centre.
- The toggle updates the preview immediately and persists in `localStorage`
  (project/page/text).
- The overlay draws `세로`/`가로` on the selected text so the author sees the
  effective direction.

## 6. Checker changes

| code | level | when |
|---|---|---|
| `text.direction-missing` | error | no explicit direction and no project default |
| `text.aspect-too-wide` | error | horizontal carrier exceeds the max |
| `text.aspect-too-tall` | error | vertical carrier exceeds the max |
| `text.jp-punctuation` | error | `。` in dialogue/narration, or `、` under 20 chars |
| `text.auto-wrapped` | warning | no stored lines; renderer wrapped automatically |
| `text.safe-area` | error | text leaves the text-safe area |
| `balloon.tail-cross` | error | two tails cross or one tail crosses a face |
| `balloon.order` | error | the balloon order contradicts the conti/beats |
| `balloon.face` | error | a carrier covers a face (already exists; keep) |
| `comp.repeated-rhythm` | error | repeated rhythm without `page_type`/`rhythm: repeat` |
| `comp.one-sided` | error | one-sided mass without `intent: reaction` |
| `comp.flat-row` | error | flat row without `object_scale`/`intent: object_fill` |
| `character.looks-away` | error | outer-edge outward gaze without `intent` |
| `plan.not-derived` | error | the plan still carries a layout/template |
| `layout.focus-not-largest` | error | the focus cut is not the largest panel |
| `layout.shape` | error | a `tall`/`wide` cut got the wrong aspect |

The checker reads the **effective direction** (project → page → text) and the
language of the line being checked. For `ko`/`en`, the standard punctuation
rules apply; for `ja`, the JP policy.

## 7. MCP changes

- `projects_patch`: `lettering.direction`, `lettering.by_language`,
  `lettering.punctuation`, `lettering.safe_area`.
- `pages_put`: per-text `direction`; per-page `text_direction`.
- `pages_rewrap`: wraps to the effective direction; for `ja` vertical, breaks at
  phrase boundaries, not word spaces.
- `pages_lettering`: keeps the declared box; uses the stored lines; no shrink.
- `derive_page`: draws the effective direction and reports it in the preview.
- `mcp_guide`:
  - `lettering_rule`: direction and language are independent; the
    `세로쓰기/가로쓰기` toggle exists at project/page/text; language only sets
    punctuation/glyph rules; aspect is direction-aware;
  - `composition_rule`: page types and intentional repetition;
  - `layout_rule`: 3 proposals, custom fallback, numbered reference;
  - `run_order`: conti → page plan → layout (prompt derived).
- `verify_run`: the codes in section 6.

## 8. Stage mapping

| Source | Our stage | Use |
|---|---|---|
| `TEXT-STORYBOARD.md` | 5 conti | Panel-candidate fields, direction column |
| `01-conversion.md` | 5 conti | Reader-experience order, split/combine, silence |
| `00-manga-basics.md` | 5/7 | Page allocation, big-panel job, continuity |
| `manga-enhanced-panel-layout` | 7 layout | 3 proposals, depth 1–4, showpiece, rhythm |
| `panel-layout-policy.md` | 7 layout | Custom layout, numbered reference, geometry counting |
| `japanese-manga-readability.md` | 5/6/7 + checker | Vertical rules, punctuation, tail/face, safe area |
| `manga-readability-review` | 6/verify | Reading order, balloon order, face competition |
| `manga-cinema-review` | 6/verify | Spatial relations, shot continuity |
| `manga-story-review`, `immersion`, `terminology` | 6/verify | Story/immersion/term checks |
| `supervision/*` | 5/6 | `page_type`/`intent` themes |
| `08-workflow-review.md` | 6/retake | Revision cause order |

## 9. Migration plan

**P0 — schema and toggle (no behavior change)**
- Add `lettering` to `project.json`; add `direction` to every text (keep the
  existing effective direction; the language default is only a starting value
  for new texts); add `page_type`/`rhythm`/`focus_cut`/`shape` with defaults.
- UI: project setting + page toolbar + text inspector; persist.
- Backfill existing contis: Japanese → vertical, Korean/English → horizontal;
  ambiguous → project default. Keep `vertical` as a legacy alias for one version.

**P1 — vertical renderer and checker**
- Implement the two writing modes; use stored lines; rotate glyphs; top-align.
- Add direction-aware aspect, punctuation, safe-area and auto-wrap checks.

**P2 — conti and page plan**
- Add panel-candidate fields and page types to the conti contract.
- Derive the page plan from the conti; remove layout fields from the plan.

**P3 — layout**
- 3 proposals + rationale; custom fallback; shape-aware selection; numbered
  reference; focus largest.
- Remove `template_suggestion`/`panel_target` from the plan and
  `layout.template_id` from the conti authoring menu.

**P4 — checker and reviews**
- Add the composition exceptions (`page_type`/`rhythm`/`intent`).
- Add the readability/cinema/story review checklists and report format.

**P5 — prompt compiler**
- Numbered layout reference, per-cut panel notes, vertical/horizontal caption,
  exact dialogue, background instruction.
- Prompt derived; no separate stage/gate.

## 10. Acceptance tests

1. **Japanese page**: every dialogue is vertical by default; columns top-aligned,
   right-to-left; no `。`; no text outside the safe area; balloon tails point to
   the mouth and do not cross faces.
2. **Toggle**: switching the page to horizontal reflows the same stored lines
   into rows, keeps the boxes, and the checker uses the horizontal aspect rule.
3. **Per-text override**: a horizontal sign inside a vertical page is allowed and
   checked as horizontal.
4. **Korean/English page**: horizontal default; standard punctuation. Switching
   the page to vertical keeps the same stored lines as Hangul/English columns,
   top-aligned; no Japanese punctuation rules apply.
5. **Japanese horizontal page**: rows left-to-right; the Japanese punctuation
   policy still applies because the language is `ja`; the direction is free.
6. **Any pairing**: `ko + vertical`, `ja + horizontal`, `en + vertical` are all
   accepted; only the language's punctuation/glyph rules change.
7. **Aspect**: a 9:1 horizontal speech box fails `text.aspect-too-wide`; a 1:9
   vertical speech box fails `text.aspect-too-tall`.
8. **Composition intent**: a `process` page with `rhythm: repeat` passes
   `comp.repeated-rhythm`; a `dialogue` page with the same rhythm fails.
9. **Layout**: the focus cut gets the largest panel; a `tall` cut gets a tall
   panel; a template reuse fails.
10. **No silent fit**: a stored box with too many lines is reported, not shrunk.

## 11. Open decisions

1. Initial default direction for a new project: ask in the wizard (recommended)
   or reuse the last project's choice? Language never forces a direction.
2. `auto` or explicit per-text direction in new projects? (Recommend `auto` at
   the project, explicit on every text after authoring.)
3. Do we import the 79-template catalog and its IDs, or keep our templates and
   borrow only the naming/selection rules? (Recommend borrow the rules, map our
   templates.)
4. Review skills as MCP tools (`stages_review`) or as prompt text? (Recommend
   prompt text + `verify_run` codes for the checkable parts.)
5. Japanese ruby / emphasis dots: support now or defer? (Recommend defer;
   reserve fields.)
6. Do we adopt the source's 160px/2000×3000 safe area exactly, or keep our
   canvas-relative 4%? (Recommend canvas-relative, documented.)

## 12. Appendix: template catalog comparison (79 vs ours)

Measured 2026-12-08:

| | ours (`derive_templates`) | source (`panel-templates/catalog.json`) |
|---|---:|---:|
| total | **209** (13 tier + 196 MOSS) | **79** |
| 1 panel | 1 | 1 |
| 2 panels | 38 | 5 |
| 3 panels | 42 | 9 |
| 4 panels | 47 | 3 |
| 5 panels | 41 | **56 (71%)** |
| 6 panels | 40 | 3 |
| 7 panels | 0 | 2 |
| diagonal | 31 (`斜め`) | 42 |
| metadata | `focus {n, share, position}`, `source`, `detail` | `usage`, `frequency`, `restrictionGroup`, `modifiers`, `baseTemplateId`, SVG/PNG/guide |

**Verdict: the 79 are the main catalog; our 209 become the extension pool**
(see `docs/design-layout-catalog.md`).

- The 79 is intentionally **5-panel-centric** (71% five-panel): that is the base
  rhythm. 4 and 6 are the secondary shapes; 2 and 3 are impact beats.
- Our catalog is more balanced and carries focus/weights; it is the **extension
  pool** that fills the 79's missing 2/3/4/6 shapes. It is not a second main.
- No stored previews: the picker draws from JSON on demand.
- Prune high-similarity layouts (≥0.92) before adding ours; the repeated
  "tall left + small right cells" family is retired.

Recommended follow-up:

1. Import the JP 79 as **main** (RTL); `origin: source`, `editable: false`.
2. Map our 209 as **extensions** with `base_template_id`; prune ≥0.92 duplicates
   into `catalog-pruned.json`.
3. Derive geometry metadata; assign frequency/usage from the source distribution
   (5:60, 4:20, 6:10, 3:8, 2:2).
4. Policy: 5-panel base, horizontal-three windows, adjacent identical,
   restriction groups.
5. Search/relayout/picker: main first; extensions only when they add a shape or
   purpose. Draw on demand; no preview assets.
