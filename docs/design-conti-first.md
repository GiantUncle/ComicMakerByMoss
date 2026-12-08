# Design: conti-first pipeline (manga, stages 1–7)

Status: **implemented** (stages 1–7, conti-first; all projects reset 2026-12-08) · Scope: manga mode, stages 1–7 · 2026-12-08

Decisions taken: page count is owned by `project.episode_pages`; the derived plan
auto-stamps `plan/APPROVED` after its checks (it is a report, not an author);
`layout/APPROVED` is the last gate; a layout that no catalog template can satisfy
**fails** (`layout.no-template`) instead of inventing custom boxes; the existing
projects were deleted and a fresh project starts on the new order.

## 1. Problem

The current order is:

```
5 page plan  -> 6 conti -> 7 sheets/layout -> (8 artwork, 9 prompt)
```

But stage 5 already chooses the page's shape:

- `page_total`, `panel_target`, `split`, `focus`
- `template_suggestion` (a layout template id)
- `beats` for every cut
- a no-layout-reuse rule over `template_suggestion`

Stage 6 (conti) then has to fit its cuts to that picked layout: the prompt says
"the number of panels must equal the layout's" and `layout.template_id` is chosen
from a menu. Stage 7 only fills boxes for the already-chosen template.

So the layout is chosen **before the content**. A tall left panel can be picked
without knowing what it shows, and the conti fills it afterwards. That is
backwards:

- the cut cannot be tall/left *because* of the content; the content is squeezed
  into a shape that was picked for no reason;
- the page plan is doing conti work (beats, panel count, focus);
- the conti is doing layout work (template id, panel count);
- the layout stage is doing prompt work;
- the checker then reports flat rows, one-sided cuts and repeated rhythm, but
  the cause is upstream: the shape was never a consequence of the content.

The user's example is exact: "the page plan picked a large tall cut on the left,
without knowing why; then the conti must fill that layout." No — the conti must
decide that a tall vertical shot is needed, and the layout must be the result.

## 2. Principles

1. **Content first.** The conti is the authoring of the visual narrative. It
   decides page breaks, cuts, shots, focus, dialogue, reading order and rhythm.
2. **Layout is a consequence.** The layout stage fits panels to the conti's
   focus and shape needs. It never chooses the story.
3. **The page plan is derived.** It summarises and validates the contis; it does
   not generate cuts, panel counts or layouts.
4. **The prompt is derived.** It is compiled from conti + layout. It is not a
   stage and has no gate.
5. **Intent is declarable.** Repetition, one-sided reaction cuts and outward
   gazes are legal when the conti declares the intent (`page_type`, `rhythm`,
   `intent`). The checker enforces the rule, not one universal shape.
6. **No silent fixes.** If a conti cannot be laid out, the layout stage fails and
   sends the page back to the conti. It does not move boxes to make it pass.

## 3. New order

| n | Stage | Mode | Inputs | Outputs | Gate |
|---|---|---|---|---|---|
| 1 | source | model | premise/novel | `episode.json`, `source/novel.txt` | `source/APPROVED` |
| 2 | project | present | — | `project.json` | — |
| 3 | bible | model | source | `bible/characters.json` | `bible/APPROVED` |
| 4 | ref sheets | deterministic | bible | `bible/characters/*/sheet.prompt.txt` | `bible/SHEETS_APPROVED` |
| 5 | **conti** | model, per block | source, project, cast, sheets | `pages/page-*.conti.json` | `pages/CONTI_APPROVED` |
| 6 | **page plan** | deterministic (derived) | contis | `plan/page-story-plan.json` | `plan/APPROVED` |
| 7 | **layout** | deterministic, per block | contis, plan | `pages/page-*.sheet.json`, `layout` metadata, compiled prompt | `layout/APPROVED` |

Stages 8/9 are out of scope for this design. The prompt is produced by stage 7.

The key change is not the numbering itself; it is the responsibility split:

- stage 5 owns the **content and the cuts**;
- stage 6 owns the **summary and the checks**;
- stage 7 owns the **panel geometry**.

## 4. Stage 5 — conti (content authoring)

### 4.1 Inputs

- `source/novel.txt`
- `project.json`: canvas tier, reading direction, languages, art style,
  `panels.min/max`, **`episode_pages` (target page count, multiple of 4)**
- `bible/characters.json` and the approved reference sheets
- the previous block's contis, for continuity (screen sides, props, time)

### 4.2 Page splitting

The conti author splits the source into `episode_pages` pages, in blocks of four.
This replaces the old stage-5 plan: there is no separate page-splitting pass.
If the story cannot fit the target, the stage reports a `conti.page-count`
error; the project setting is adjusted, not the conti silently padded.

### 4.3 Page header (new fields in bold)

```json
{
  "page": 1,
  "spread": false,
  "split": "single",
  "page_type": "character_intro",
  "rhythm": "varied",
  "story_job": "Introduce Park Bu-jang and the receipts in his hand.",
  "source_span": [0, 420],
  "reader_state": {"knows": [], "learns": ["receipts exist"], "question": "who sent them?"},
  "page_turn_hook": "The receipts are not his.",
  "focus_cut": 2,
  "style": "...",
  "cast_index": [{"label": "박부장", "anchors": ["..."]}],
  "layout": {"size_tier": "M", "reading": "rtl"},
  "panels": [],
  "texts": []
}
```

- `page_type`: `character_intro | dialogue | debate | montage | process |
  reaction | reveal | action | transition`
- `rhythm`: `varied | repeat` — `repeat` is the declared exception for a
  process/montage/debate page; the checker uses it.
- `focus_cut`: exactly one cut on a `single` page; `null` on an `even` page.

### 4.4 Cut fields (new fields in bold)

```json
{
  "n": 1,
  "shot": "insert",
  "angle": "high",
  "beat": "A wad of receipts hits his hand.",
  "characters": [],
  "bg": "ktx_first_class_interior",
  "eyeline": {"subject": "lee-do-hyun", "dir": "down"},
  "transition": "start",
  "dialogue": [],
  "sfx": ["p1-sfx1"],
  "beats": ["text"],
  "shape": "wide",
  "focus": false,
  "object_at": "center",
  "object_scale": 2.0,
  "intent": ""
}
```

- `shape`: `tall | wide | square | close | any` — what panel shape the cut
  needs. The layout stage must satisfy it.
- `focus`: true on the cut that must be the largest panel. Exactly one per
  `single` page; none on an `even` page.
- `beats`: the reading order inside the cut (a figure id, or `text` for the
  next lettering item). Required when the cut has two or more entities.
- `object_scale`: multiplies the object marker when the object is the mass of
  the cut (used by `comp.flat-row`).
- `intent`: a declared reason for an exception (`looking_away`, `reaction`,
  `object_fill`, ...). Empty when the default rule applies.

### 4.5 Authoring rules (what the conti prompt must teach)

The prompt must be **page-type aware**, not one universal rule:

| page_type | composition rule |
|---|---|
| `character_intro` | background cut → large character cut (full body / appeal) |
| `dialogue` | speaker → listener; a reply sits after/behind the listener; do not repeat the same two-shot |
| `debate` | repeated two-shots are allowed 3–4 cuts; repetition is the meaning |
| `montage` / `process` | equal-size cuts repeating the action (mopping, dusting, dishes, vacuum) |
| `reaction` | one-character close-up; the mass may sit on one side (`intent: reaction`) |
| `reveal` | the reveal gets the focus cut; the preceding cut withholds it |
| `action` | the motion/impact gets the focus cut; the flow is one direction |
| `transition` | a place/time bridge; no dialogue unless it carries the turn |

Additional rules:

1. **Cut rhythm varies.** Do not repeat the same cut shape or the same
   two-person arrangement unless `rhythm: "repeat"` is declared for a
   process/montage/debate page.
2. **Dialogue blocking.** A line belongs to its speaker; the listener follows.
   A reply belongs after the listener, not in front of them.
3. **Balance.** The cut's mass sits on both sides of the cut centre. A figure and
   its balloons all on one side is an error unless the cut declares
   `intent: reaction`.
4. **Flat row.** Three or more entities on one horizontal line need a central
   object that fills the cut (`object_scale`) or a V/diagonal stagger.
5. **Row reset.** A cut's reading ends on the left half (RTL). The next cut is a
   new row; its first entity is on the right half, so the link goes right.
6. **Outer gaze.** A character on the outer edge may not look out of the page
   unless the cut declares `intent: looking_away`.
7. **Beats are the reading plan.** Write them for every cut with two or more
   entities. The overlay and the checker follow them.

### 4.6 Conti checklist before returning

- [ ] `page_total == project.episode_pages`; all pages in one block are present.
- [ ] each page has `page_type`, `split`, `focus_cut` (or `null` for even).
- [ ] each cut has `shape`; exactly one `focus: true` on a single page.
- [ ] each cut with 2+ entities has `beats`.
- [ ] total panels per page inside `project.panels.min..max`.
- [ ] no cut ends on the wrong side; the next row starts on the reading side.
- [ ] the page's mass is balanced, or the exception is declared.
- [ ] the page-turn hook is in the last cut.

## 5. Stage 6 — page plan (derived)

The page plan is **read from the contis**, not authored. It may use a model only
to polish a missing `story_job`/`hook` sentence; it never invents cuts.

### 5.1 Output

```json
{
  "slug": "ktx-receipts",
  "page_total": 12,
  "page_total_basis": "from 12 conti pages",
  "pages": [
    {
      "page": 1,
      "block": 1,
      "page_function": "establish + introduce",
      "page_type": "character_intro",
      "story_job": "Introduce Park Bu-jang and the receipts in his hand.",
      "source_span": [0, 420],
      "reader_state": {"knows": [], "learns": ["receipts exist"], "question": "who sent them?"},
      "page_turn_hook": "The receipts are not his.",
      "split": "single",
      "focus_cut": 2,
      "cut_count": 3,
      "cut_shapes": ["wide", "tall", "close"],
      "rhythm": "varied"
    }
  ]
}
```

### 5.2 Checks

- `page_total` equals the number of contis.
- every conti has one plan entry and vice versa.
- `source_span` covers the source with no gap/overlap.
- `focus_cut` exists in the conti and is the only `focus: true` cut.
- `cut_count` equals the conti's panel count and is inside the project range.
- `page_type` and `rhythm` are valid.
- **no layout/template fields**: `template_suggestion`, `panel_target`, `layout`
  in the plan are `plan.not-derived` errors. The plan is not allowed to pick a
  layout.
- page turns land on the last cut; the page does not end on a static beat when a
  turn is declared.

### 5.3 Gate

`plan/APPROVED` after a human reads the summary. If a check fails, the stage
fails and points to the conti page/cut; the fix belongs in stage 5.

## 6. Stage 7 — layout (geometry)

### 6.1 Inputs

- the approved contis
- the derived page plan (for `focus_cut`, `split`, `page_type`)
- the layout index (templates + shares)
- project canvas tier and reading direction

### 6.2 Selection algorithm

For each page:

1. `n = len(conti.panels)`.
2. `focus = [cut.n for cut in panels if cut.focus]` (or `plan.focus_cut`).
3. For each cut, `shape` -> a preferred panel aspect:
   - `tall` -> portrait panel (h/w >= 1.2)
   - `wide` -> landscape panel (w/h >= 1.2)
   - `square` -> 0.9..1.1
   - `close` -> any panel that can hold a large face
   - `any` -> no constraint
4. Search the layout index for a template:
   - panel count == n;
   - the focus cut's panel is the largest (or focus panels equal within 10%);
   - each panel's aspect satisfies the cut's `shape`;
   - `split` matches (`single` -> one dominant panel; `even` -> equal panels);
   - template signature not used on another page of the episode.
5. If no template matches, **draw custom boxes**:
   - start from the closest template and resize the focus panel to the largest;
   - enforce the shape constraints by swapping rows/columns;
   - write `layout.kind = "custom"` and the boxes.
6. Write the layout into the conti (for the prompt compiler) and the sheet
   (for the artwork):
   - `conti.layout = {template_id, weights, reading, size_tier, boxes?}`
   - `page-NNN.sheet.json` = `build.build_page(conti, ...)`.

### 6.3 Prompt

`derive_page(conti, sheet)` compiles `page-NNN.prompt.txt`. It is a derived
artifact; no stage, no gate, no "compile again" warning.

### 6.4 Checks

- every conti cut has a panel; no orphan panel.
- the focus panel is the largest.
- the shape constraint is met (tall/wide/square).
- the panel order follows the conti cut order / reading direction.
- no template reused in the episode (a custom layout counts by its own
  signature).
- the prompt compiles and passes `validate.validate_prompt`.

### 6.5 Gate

`layout/APPROVED` after a human sees the page. This is the last gate before
artwork.

## 7. Checker changes

### 7.1 Composition rules and declarations

- `comp.repeated-rhythm`:
  - allowed when `page_type in ("montage", "process", "debate")` or
    `rhythm == "repeat"`;
  - otherwise an error.
- `comp.one-sided`:
  - allowed when the cut declares `intent: "reaction"` (a deliberate one-side
    close-up);
  - otherwise an error.
- `comp.flat-row`:
  - allowed when the central object's scaled area fills the cut
    (`object_scale`), or `intent: "object_fill"`;
  - otherwise an error.
- `character.looks-away`:
  - allowed when the cut declares `intent: "looking_away"`;
  - otherwise an error.

### 7.2 Page plan / layout checks

- `plan.not-derived`: a plan still carries `template_suggestion`,
  `panel_target` or a layout.
- `plan.page-total`: `page_total` does not match the conti count.
- `plan.span`: a source span is missing, overlapping, or out of order.
- `layout.focus-not-largest`: the focus cut's panel is not the largest.
- `layout.shape`: a cut declared `tall`/`wide` got the wrong panel aspect.
- `flow.cut-start-side`, `flow.cut-end-side`, `flow.cut-transition`: unchanged,
  but read the conti's own order.
- `text.out-of-sequence` and `flow.*` continue to use the conti B-boxes.

## 8. UI / wizard

| step | now | new |
|---|---|---|
| 1 | 스토리 | 스토리 |
| 2 | 프로젝트 설정 | 프로젝트 설정 |
| 3 | 캐스트 | 캐스트 |
| 4 | 레퍼런스 시트 | 레퍼런스 시트 |
| 5 | 페이지 계획 | **콘티** |
| 6 | 콘티 | **페이지 계획 (요약/검증)** |
| 7 | 프롬프트 | **레이아웃** |

- Step 5 becomes the conti authoring editor: page split, cuts, shots, beats,
  `page_type`, `rhythm`, `focus`, `shape`.
- Step 6 is a read-only summary with the checks; the only action is "back to
  conti" or "approve".
- Step 7 is the layout editor: template candidates, custom boxes, and the
  compiled prompt preview. The prompt is no longer a stage the user edits.
- The page list shows the conti/plan/layout gates per page.

## 9. MCP changes

- `mcp_guide.run_order`: read source/project/bible/sheets → run conti → approve
  → run page plan → approve → run layout → verify.
- Stage ids:
  - `manga-5-conti`
  - `manga-6-page-plan`
  - `manga-7-layout`
- `stages_contract` texts are rewritten per the sections above.
- `pages_lettering` is a conti helper (re-wrap/placement inside a declared box).
- `pages_relayout` reads `focus_cut` and `shape` from the conti, not the plan.
- `derive_page` stays as the prompt derivation.
- `verify_run` reports the new codes; the guide documents them.

## 10. Migration

New projects use the new order directly.

For an existing project (including `ktx-receipts`):

1. Keep the old plan as `plan/page-story-plan.legacy.json` for reference.
2. Backfill each conti header from the old plan page:
   `page_function`, `story_job`, `source_span`, `reader_state`,
   `page_turn_hook`, `split`, `focus`; copy `beats` to the cuts.
3. Set `focus_cut` from the plan's focus and the cut that carries it; set
   `shape` from the cut's shot/subject (a human/agent pass).
4. Delete `template_suggestion`/`panel_target` from the plan.
5. Re-derive the plan (stage 6) and run the layout (stage 7).
6. Rename gates and update the stale chains.

Migration is a one-time tool (`projects_migrate_conti_first` or a script); it is
not a silent rewrite of the contis.

## 11. Code touchpoints

- `app/backend/app/stages/registry.py` — stage table, gates, requires, stale
  chains.
- `app/backend/app/stages/runner.py` — `_run_plan` → `_run_conti`,
  `_run_conti` → `_run_page_plan`, `_run_sheets` → `_run_layout`; prompt text.
- `app/backend/app/stages/validate.py` — plan/conti/layout validation.
- `app/backend/app/pages.py` — `pages_relayout`, `pages_lettering`.
- `app/backend/app/guide.py` — `run_order`, stage contracts, codes.
- `tools/check_episode.py` — composition/plan/layout checks.
- `app/frontend/src/screens/Wizard.tsx`, `PromptEditor.tsx` — step order,
  labels, gates.
- `.opencode/skills/manga-5-plan`, `manga-6-conti`, `manga-7-sheets` — rename
  and rewrite the contracts.

## 12. Out of scope

- Stage 8 (artwork) and stage 9 (prompt). The prompt is derived in stage 7.
- Comic mode (`comic-5-plan` … `comic-7-prompts`) has its own order and is not
  changed by this design.

## 13. Open decisions

1. **Page count owner**: project `episode_pages` as a constraint (recommended) or
   the conti author freely chooses the count and the plan reports it?
2. **Page plan gate**: a human review gate (recommended) or a pure derived
   report with no gate?
3. **Layout gate**: `layout/APPROVED` (recommended, last check before artwork)
   or no gate because the prompt is derived?
4. **Custom layout**: allowed when no template matches (recommended) or fail
   with a `layout.no-template` error?
5. **Migration**: migrate `ktx-receipts` with the one-time backfill, or start a
   fresh project for the new order?
