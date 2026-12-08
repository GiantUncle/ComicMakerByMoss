---
name: Manga Layout
description: Run once per episode block. Fits a catalog layout to each conti page — the page's focus_cuts must be its largest panels (one dominant, or two/three equal) and every cut's declared shape must be satisfied — then writes the template into the conti and the panel boxes into projects/<slug>/episodes/<ep>/pages/page-NNN.sheet.json. Use after the page plan exists.
---

# Layout (geometry)

**Requires** — `episodes/<ep>/plan/APPROVED`, the block's contis,
`bible/characters.json`, `project.json`.
**Produces** — `page-NNN.sheet.json`, the chosen `layout.template_id` written
back into the conti, and `layout/APPROVED` once every page is laid out.
**Gate** — `episodes/<ep>/layout/APPROVED`.

Read `panel count`, `focus_cuts` and each cut's `shape`, then pick a catalog
template whose panels at the focus cuts are the largest and whose boxes satisfy
every shape.

## Selection

1. `n = len(conti.panels)`.
2. `focus = conti.focus_cuts` — the panel numbers the page is about.
   - `[]` (0): pick a layout whose panels are equal; nothing is marked.
   - `[n]` (1): that panel is the largest, visibly.
   - `[a, b]` or `[a, b, c]` (2–3): those panels are the largest and within
     10% of each other.
3. Search the catalog:
   - panel count == `n`;
   - the focus rule above holds;
   - every panel's aspect satisfies its cut's `shape`:
     `tall` -> h/w >= 1.2, `wide` -> w/h >= 1.2, `square` -> 0.9..1.1,
     `close`/`any` -> no constraint;
   - main templates (`origin: source`) first, an extension only for a shape it
     adds;
   - a template is used on one page of the episode only.
4. If no template matches, **fail** (`layout.no-template`). The fix is to change
   the cuts/shapes or the focus count in the conti, never to squeeze the page
   into a layout or to move boxes to hide the problem.
5. Write `conti.layout = {template_id, size_tier, reading}` and rebuild the sheet
   with `build.build_page(conti, project, characters, lang)`.

## When a layout may be re-picked

A layout is panel geometry. It decides the cut boxes, the focus panel and the
shapes — **not where a balloon goes**. That belongs to the text's `bbox`.

**Re-pick only when the panel geometry cannot satisfy the page:**

- no catalog layout exists for this cut count with the declared focus
  (one largest, or 2–3 equal) and every cut's `shape`;
- the current layout violates those, the one-use rule, or a restriction window;
- the page plan itself changed (cut count, page type).

**Never re-pick for a text problem:**

- a balloon on a face or over a figure's body;
- a balloon wider/taller than 2.5:1;
- a crowded line, a canvas overlap, or a page-balance warning.

Those are fixed in the text, in this order:

1. move the carrier's `bbox` inside the cut, clear of faces and bodies;
2. split the line at a sentence end (or shorten it);
3. move the line to another cut that has room;
4. adjust **that cut's** weight (not the page arrangement);
5. change the cut count / page plan;
6. only then re-search layouts.

A whole-page layout swap for one cut's text problem is forbidden. When a
re-pick is justified, run `layouts_search` first and compare only candidates
that satisfy the cut count, focus and shapes; `pages_reorder_cut` moves a focus
beat, a cut-count change is a conti change.

## Checks

- every conti cut has a panel; no orphan panel;
- each focus cut's panel is among the largest (one dominant, or 2–3 equal);
- the shape constraint is met;
- the panel order follows the conti cut order / reading direction;
- no template is reused in the episode;
- the sheet passes `validate.validate_draft` and the conti passes
  `validate.validate_conti(require_layout=True)`.

## Done when

- Every page of the block has a sheet with no overlapping panels.
- Every sheet validates with no error.
- With every page laid out, `layout/APPROVED` is stamped.
