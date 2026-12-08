---
name: manga-repair
description: Use when any episode has validation errors. Drives verify_run → issues_explain → fix → rerun → verify through MCP only; never edits a checker, threshold or layout catalog.
---

# Manga Repair

**When** — `verify_run` returns `ok:false`, or a stage run returns `stage.failed`.

**Loop**

1. `verify_run {slug, ep}`. Read `groups` and `next`.
2. `issues_explain {slug, ep, codes?, pages?}` for the failing codes.
3. For each issue read `status`, then `why`, `evidence`, `fix`, `rerun`.
4. Before touching any text box, read the real geometry:
   - `derive_page {slug, episode, page}` → `panels[].figures` gives every figure's `x/y/w/h`.
   - `pages_free_space {slug, ep, page, text_id}` → the free `x`/`y` ranges inside that text's cut, with `start_ok` for the reading start side.
   Place the box inside a returned range. Never set a bbox from a centre point or by guessing.
5. Execute `fix[0]`. A `pages_put` step carries `prepare` (pages_get) and `apply` (what to edit); a `pages_relayout` step carries `orientation`/`focus_panels`.
6. Rerun `rerun` (a stage id) for the touched pages, then `verify_run` again.
7. Repeat until `error_count == 0`.

**Status**

| status | action |
|---|---|
| `fixed` | execute `fix[0]` |
| `judged` | warning — report the standard; never invent dialogue or balloons to silence it |
| `unsatisfiable` | do not force a page; report `conflict.rules` and `conflict.choices` to the human |
| `unmapped` | no rule entry; report it, do not guess |

**Fix order by domain**

- layout: `pages_relayout` (orientation/focus) → `pages_put` (focus_cuts/cut count). Never edit the catalog.
- flow: `pages_put` boxes/beats → `stages_retake` conti.
- text: `pages_put` bbox → `pages_rewrap` → `stages_retake`.
- comp: `pages_put` figure slot/bbox → `stages_retake`.
- conti/plan: `stages_retake` / `stages_run`.
- art/prompt: `illustration_generate` / `derive_page`.

**Rules**

- A declared `bbox` is truth; missing is `text.not-placed`, not an invitation to auto-place.
- A spoken line is a balloon. Never turn it into plain lettering.
- Keep the source's words. No invented lines, no padded pages.
- A warning is not a gate.
- A checker, threshold or catalog layout is never changed to pass.
- `issues_explain` is read-only; the fix is a separate tool call.
