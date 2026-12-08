---
name: Manga 7 Layout
description: Run once per episode block. Fits a catalog layout to each conti page — the conti's focus_cut must be the largest panel and every cut's declared shape must be satisfied — then writes the template into the conti and the panel boxes into projects/<slug>/episodes/<ep>/pages/page-NNN.sheet.json. Use after the page plan exists.
---

# Layout (geometry)

**Requires** — `episodes/<ep>/plan/APPROVED`, the block's contis,
`bible/characters.json`, `project.json`.
**Produces** — `page-NNN.sheet.json`, the chosen `layout.template_id` written
back into the conti, and `layout/APPROVED` once every page is laid out.
**Gate** — `episodes/<ep>/layout/APPROVED`.

The conti already decided the story. This stage only chooses geometry: it reads
`panel count`, `split`, `focus_cut` and each cut's `shape`, then picks a catalog
template whose panel at the focus cut is the largest and whose boxes satisfy
every shape.

## Selection

1. `n = len(conti.panels)`.
2. `focus = [conti.focus_cut]` on a `single` page; none on `even`.
3. Search the catalog:
   - panel count == `n`;
   - the focus cut's panel is the largest (a single page), or the panels are
     equal (an `even` page);
   - every panel's aspect satisfies its cut's `shape`:
     `tall` -> h/w >= 1.2, `wide` -> w/h >= 1.2, `square` -> 0.9..1.1,
     `close`/`any` -> no constraint;
   - main templates (`origin: source`) first, an extension only for a shape it
     adds;
   - a template is used on one page of the episode only.
4. If no template matches, **fail** (`layout.no-template`). The fix is to change
   the cuts/shapes in the conti, never to squeeze the page into a layout or to
   move boxes to hide the problem.
5. Write `conti.layout = {template_id, size_tier, reading}` and rebuild the sheet
   with `build.build_page(conti, project, characters, lang)`.

## Checks

- every conti cut has a panel; no orphan panel;
- the focus panel is the largest;
- the shape constraint is met;
- the panel order follows the conti cut order / reading direction;
- no template is reused in the episode;
- the sheet passes `validate.validate_draft` and the conti passes
  `validate.validate_conti(require_layout=True)`.

## Done when

- Every page of the block has a sheet with no overlapping panels.
- Every sheet validates with no error.
- With every page laid out, `layout/APPROVED` is stamped.

## Hand over

Say the block's layouts are built.
