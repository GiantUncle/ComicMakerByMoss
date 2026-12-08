---
name: Manga 5 Conti
description: Run once per episode block. The conti is the author: it splits the approved source into the episode's pages and writes the 字コンテ for one block of four pages at projects/<slug>/episodes/<ep>/pages/page-NNN.conti.json — page_type, rhythm, focus_cut, each cut's shape, beats, and dialogue in Korean, English and Japanese. Use after the source and cast are approved.
---

# 字コンテ (the author)

**Requires** — `episodes/<ep>/source/APPROVED`, `bible/APPROVED`, `project.json`.
**Produces** — `projects/<slug>/episodes/<ep>/pages/page-NNN.conti.json` for one
4-page block, and `pages/CONTI_APPROVED` once every page of the episode exists.
**Gate** — `episodes/<ep>/pages/CONTI_APPROVED`.

The conti decides the story: the page break, the cuts, what each cut shows, the
focus, the shape each cut needs, and every line. It does **not** choose a layout
template or a panel-count target.

## Steps

1. Read `project.json` (`episode_pages`, `panels.min/max`, canvas tier, reading
   direction, languages), `bible/characters.json`, `source/novel.txt`, and the
   previous block's contis for continuity.
2. Split the source into `episode_pages` pages (a multiple of 4). Page `n` begins
   where page `n-1` ended: `source_span` is contiguous. If the story cannot fit
   the target, say so and fail — never pad.
3. Write one conti per page of this block:

```jsonc
{
  "page": 1, "spread": 1,
  "split": "single",                    // single | even
  "page_type": "character_intro",       // character_intro | dialogue | debate | montage |
                                        // process | reaction | reveal | action | transition
  "rhythm": "varied",                   // varied | repeat (repeat only for process/montage/debate)
  "focus_cut": 2,                       // the one cut the page is about; null on even
  "story_job": "Introduce Park and the receipts in his hand.",
  "source_span": [0, 420],
  "reader_state": { "knows": [], "learns": ["receipts exist"], "question": "who sent them?" },
  "page_turn_hook": "The receipts are not his.",
  "page_function": "establish + introduce",
  "style": "this page's style brief: medium, palette, light, mood, zero rough sketch lines",
  "layout": { "size_tier": "M", "reading": "rtl" },   // no template_id here
  "cast_index": [
    { "label": "the gaunt chief", "anchors": ["gaunt", "deep-set eyes"] }
  ],
  "panels": [
    {
      "n": 1, "tier": 0,
      "shot": "establishing|wide|medium|close|extreme_close|insert",
      "angle": "level|high|low|over_shoulder|dutch",
      "beat": "what the reader sees, WITHOUT the character's descriptor",
      "anchor_of": "lee-jaheon",
      "characters": ["lee-jaheon"], "ref_ids": ["lee-jaheon"],
      "bg": "setting id or short description",
      "eyeline": { "subject": "lee-jaheon", "dir": "left|right|none" },
      "shape": "wide",                  // tall | wide | square | close | any
      "focus": false,                   // exactly one true on a single page
      "object_at": "center",            // object cuts: left | center | right
      "object_scale": 2.0,              // the object fills the cut
      "intent": "",                     // reaction | object_fill | looking_away
      "beats": ["lee-jaheon", "text", "text"],
      "transition": "start|cut|reaction|insert|match",
      "dialogue": ["p1-d1"],
      "sfx": ["p1-s1"]
    }
  ],
  "texts": [
    { "id": "p1-d1", "kind": "dialogue", "panel_ref": 1, "speaker": "lee-jaheon",
      "lines": {
        "ko": ["첫 줄", "둘째 줄"],
        "en": ["first line", "second line"],
        "ja": ["一行目", "二行目"]
      },
      "bubble": "round|jagged|rect|oval|none", "tail": "lee-jaheon",
      "bbox": [64, 52, 200, 148], "vertical": false }
  ],
  "validation": { "passed": false, "issues": [] }
}
```

4. `split` and `focus_cut` agree: a `single` page names exactly one focus cut and
   marks exactly that panel `focus: true`; an `even` page has `focus_cut: null`
   and no focus mark.
5. `shape` is what the cut needs, not what a template offers. `tall` = a vertical
   panel, `wide` = a horizontal band, `close` = a panel that can hold a large
   face, `any` = no constraint. The layout must satisfy it.
   **Shape must be satisfiable by the catalog.** A 4-panel page is almost always
   horizontal bands, so do not mark a cut `tall` or `square` there — use `wide`,
   `close` or `any`. Ask for `tall` only where the page has columns (5–6 panels
   or a mixed base). If no layout can satisfy the shape, it was too strong for
   the cut count; relax it, do not force the page.
6. A line that will not fit its cut at 10px is a conti error: give the cut a
   shape with room, or split the line at a sentence end into two texts. Never
   let the renderer shrink it below 10px.
6. `page_type` fixes the composition, not one universal rule:

| page_type | composition |
|---|---|
| `character_intro` | background cut -> large character cut |
| `dialogue` | speaker -> listener; a reply sits after the listener; do not repeat the same two-shot |
| `debate` | repeated two-shots are the meaning (rhythm repeat) |
| `montage` / `process` | equal cuts repeating the action (rhythm repeat) |
| `reaction` | one-character close-up; the mass may sit on one side (`intent: reaction`) |
| `reveal` | the reveal gets the focus cut; the cut before withholds it |
| `action` | the impact gets the focus cut; the flow is one direction |
| `transition` | a place/time bridge |

7. Cut rhythm varies: do not repeat the same shape or two-person arrangement
   unless `rhythm: repeat` is declared.
8. Panel count is a **distribution**, not a default: the episode follows
   `panel-layout-policy.json` (5 ≈ 60%, 4 ≈ 20%, 6 ≈ 10%, 3 ≈ 8%, 2 ≈ 2%),
   trimmed to the project's panel range and renormalised. A 16-page 3..5
   episode is about **11 pages of 5, 4 pages of 4, 1–2 pages of 3**. The count
   comes from the page's information (impact 3, dialogue 4, detail 5); writing
   every page at four cuts is a conti error, not a style.
9. `tier` is a stability hint for the old tier path; catalog layouts map cuts
   sequentially. `panels[].dialogue` and `sfx` hold text **ids**; `texts[]` holds
   the entries.
10. Set `anchor_of` on exactly one panel per character per page. Every text entry
    carries all three languages at once — `lines.ko`, `lines.en`, `lines.ja` —
    written in parallel, not translated.
11. A detail cut of a character's body or clothing (a hand, shoe, sleeve, watch)
    **names that character** in `characters`/`ref_ids`, and the beat describes
    the visible piece with the card's anchors — "Park's black leather oxford
    shoe and the cuff of his charcoal pinstripe trousers", never an ownerless
    "polished shoe". If the beat says whose it is, the cut must carry them
    (`cut.orphan-detail`).
12. `bbox` sits inside the canvas. A wide box is `vertical: false`; a tall narrow
    box is `vertical: true`.

## Done when

- Every page of the block has `page_type`, `rhythm`, `split`, `focus_cut`,
  `source_span`, `reader_state` and `page_turn_hook`.
- Each cut has a `shape`; a single page has exactly one focus cut.
- Every text entry has `lines.ko`, `lines.en`, `lines.ja`.
- Total panels per page stays inside the project range **and** the episode's
  count mix matches the policy distribution (not all 4).
- When every page of `episode_pages` exists, `pages/CONTI_APPROVED` is stamped.

## Hand over

Say the block's contis are written. Keep writing the next block until **every**
page of `episode_pages` exists. Do not name a template in the conti.
