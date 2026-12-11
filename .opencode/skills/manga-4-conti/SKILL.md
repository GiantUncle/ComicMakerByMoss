---
name: Manga Conti
description: Run once per episode block. The conti is the author: it splits the approved source into the episode's pages and writes the 字コンテ for one block of four pages at projects/<slug>/episodes/<ep>/pages/page-NNN.conti.json — page_type, rhythm, focus_cuts, each cut's shape, beats, and dialogue in Korean, English and Japanese. Use after the source and cast are approved.
---

# 字コンテ (the author)

**Requires** — `episodes/<ep>/source/APPROVED`, `bible/APPROVED`, `project.json`.
**Produces** — `projects/<slug>/episodes/<ep>/pages/page-NNN.conti.json` for one
4-page block, and `pages/CONTI_APPROVED` once every page of the episode exists.
**Gate** — `episodes/<ep>/pages/CONTI_APPROVED`.

## Steps

1. Read `project.json` (`episode_pages`, `panels.min/max`, canvas tier, reading
   direction, languages), `bible/characters.json`, `source/novel.txt`, and the
   previous block's contis for continuity.
2. Split the source into `episode_pages` pages. Page `n` begins
   where page `n-1` ended: `source_span` is contiguous. If the story cannot fit
   the target, say so and fail — never pad.
3. Write one conti per page of this block:

```jsonc
{
  "page": 1, "spread": 1,
  "page_type": "character_intro",       // character_intro | dialogue | debate | montage |
                                        // process | reaction | reveal | action | transition
  "rhythm": "varied",                   // varied | repeat (repeat only for process/montage/debate)
  "focus_cuts": [2],                    // the panel numbers this page is about: 0 to 3.
                                        // [] = no cut leads (even layout)
                                        // [2] = one dominant moment
                                        // [2, 4] = two moments, both the largest
  "story_job": "Introduce Park and the receipts in his hand.",
  "source_span": [0, 420],
  "carrier_audit": {
    "narration": { "decision": "used", "reason": "" },
    "sfx": { "decision": "none", "reason": "the strike is shown in the cut" },
    "dialogue": { "decision": "used", "reason": "" }
  },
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
      "figures": [{ "id": "lee-jaheon", "slot": "right", "crop": "close",
                    "facing": "left", "expression": "surprised" }],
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
      "bubble": "round|jagged|rect|oval|none",
      "bbox": [0.064, 0.037, 0.202, 0.105], "vertical": false }
  ],
  "validation": { "passed": false, "issues": [] }
}
```

4. `focus_cuts` is the list of panels the page is about, and the marks agree: a
   page with `focus_cuts: [2, 4]` marks exactly panels 2 and 4 `focus: true`.
   The count comes from the approved plan's `focus_count`, not from page_type.
   Zero focus cuts means no panel is marked and the layout cuts the page evenly.
5. `shape` is what the cut needs, not what a template offers. `tall` = a vertical
   panel, `wide` = a horizontal band, `close` = a panel that can hold a large
   face, `any` = no constraint.
   **Shape must fit the cut count.** A 4-panel page is almost always horizontal
   bands, so do not mark a cut `tall` or `square` there — use `wide`, `close` or
   `any`. Ask for `tall` only where the page has columns (5–6 panels or a mixed
   base). If a shape is too strong for the cut count, relax it; never force the
   page.
6. A line that will not fit its cut at the readable floor is a conti error:
   give the cut a shape with room, or split the line at a sentence end into two
   texts. Never let the renderer shrink it below the readable floor.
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
9. `tier` is a stability hint for the old tier path. `panels[].dialogue` and
   `sfx` hold text **ids**; `texts[]` holds the entries.
10. Set `anchor_of` on exactly one panel per character per page. Every text entry
    carries all three languages at once — `lines.ko`, `lines.en`, `lines.ja` —
    written in parallel, not translated.
11. A detail cut of a character's body or clothing (a hand, shoe, sleeve, watch)
    **names that character** in `characters`/`ref_ids`, and the beat describes
    the visible piece with the card's anchors — "Park's black leather oxford
    shoe and the cuff of his charcoal pinstripe trousers", never an ownerless
    "polished shoe". If the beat says whose it is, the cut must carry them
    (`cut.orphan-detail`).
12. **Every text declares its own `bbox`.** It is the author's box, not a
    renderer default and not a helper's guess. A text without a box is an error
    (`text.not-placed`) — never leave it to be filled later.
    - `bbox` is a **page ratio**, `[x1, y1, x2, y2]` with every value in 0..1;
      the page centre is `(0.5, 0.5)`. It is never a pixel coordinate.
    - The box sits inside the page (0..1) and inside its cut.
    - It does not touch a character's face or cover a figure's body.
    - It is at most **2.5:1** (width:height for a horizontal balloon,
      height:width for a vertical one).
    - A wide box is `vertical: false`; a tall narrow box is `vertical: true`.
    When the words do not fit that box: move the box, split the line at a
    sentence end, or move the line to another cut. Never shrink below the
    readable floor, and never change the page's whole layout to rescue one
    balloon — the layout is panel geometry, the `bbox` is the lettering.

## Staging a cut — build order

Author each cut in this order; later steps never redo earlier ones:

1. **Frame** — the cut's shot, angle and shape (the layout stage sizes the
   boxes; the conti decides what the cut needs).
2. **Figures** — who stands where (`slot`), how large (`crop`), which way
   they look (`facing`), how deep in the scene (`depth`: 1 is foreground,
   less is further back — depth is size), and the face the beat asks for
   (`expression`, optional: `neutral | smile | surprised | angry | sad |
   shy`, taken from the beat's emotion; omit or leave `neutral` when the
   beat carries no face). Two figures must never read as one: give each
   their own staging entry. A figure may break out of the frame only for an
   emphasis moment (action bursting out, a key entrance, a presence pushed
   toward the reader): declare `"breakout": true` on its staging entry and
   let the body cross into the neighbouring EMPTY space — never over
   another figure or lettering, never crowded, head staying in its own
   cut, direction following the action/gaze/reading flow (never declared
   as a compass direction), at most two on a page and one is the norm.
3. **Balloons** — how many spoken balloons the cut carries (at most 3),
   where each sits relative to its speaker's head (beside, never buried
   under it while the top is free), and the `beats` order they are read in.
4. **Place and props** — `bg` for the setting, `object_at`/`object_scale`
   when a prop is the subject. Words printed on a prop (a phone screen, a
   shop sign) are `sign` texts inside that object, not captions over it.
5. **Words and order** — the dialogue/narration/SFX lines themselves and
   the reading-order numbering (`beats`), checked against the placed
   boxes: RTL reads right to left, top to bottom, and never doubles back.

## Lettering density — a measured standard, not a gate

Two references, measured page by page:

| | drama (14p) | romcom (8p) |
|---|---|---|
| balloons / page | 5.9 | 7.1 |
| narration / page | 0.3 | 0.75 |
| SFX / page | 1.0 | 1.6 |
| cuts / page | 4.9 | 4.0 |
| characters / page | 1–2 | 2.5 |
| chars / page | ~78 | ~80 |

More balloons means fewer characters in each. **Total reading load per page
stays about the same (~80 characters including SFX)**, so a page is judged by
load and split together — never by balloon count alone.

| carrier | normal | drama | romcom / gag | warning |
|---|---|---|---|---|
| speech balloons / page | **4** | 5–6 | 6–7 | `lettering.balloon-coverage` |
| speech balloons / cut | 1.0 | 1.2 | 1.8 | `lettering.few-balloons` (under 0.4 is the path, not the rule) |
| narration / page | 0–1 | 0–1 | 0.5–1 | — |
| SFX / page | **~1** | 1 | 1.5–2 | `lettering.no-sfx`, `lettering.sfx-coverage` |
| all carriers | ≥ cuts (min 3) | — | — | `lettering.too-sparse` |
| characters / page | — | — | — | `lettering.reading-load` (under 40) |

**These are warnings, never errors.** A deliberately silent page — a sneak, a
walk, an empty room — may carry zero balloons. That page pays with SFX on the
art, and `story_job` says it is silent on purpose. Never invent a line or add
a balloon just to clear a warning.

- One 40–50 character block is not a page. Split a long utterance at a
  sentence end into connected balloons (`chain`), and give the back-and-forth
  its own balloons on the cuts where it lands.
- If a figure acts — a blow, a step, a door, paper, breath, a cough — the
  sound is a text (`sfx`) on the art.
- **Horizontal writing is wider than tall.** A tall oval is the shape of a
  vertical-lettering reference, not of this page. `vertical: false` needs
  `w > h` (`text.bad-orientation`); when a cut has no horizontal band that
  width, change the cut or the page plan, never stand the text on end.
- A speech balloon's tail is drawn by the balloon library (comicaljs) from the
  shape and the speaker's face; the conti does not declare it. Keep the speaker
  in the cut the balloon is in so the library has a mouth to point at; a speaker
  off the panel is an explicit off-panel voice, and the balloon goes in the cut
  that hears it.

## Page grammar — derived, never chosen

The approved `source/assessment.json` fixes `page_type` and `focus_count` for
every page. The conti follows it and never re-pages the story. From `page_type`
the skeleton is derived (`manga-craft/templates/page-grammar.json`); the focus
count is independent of it and comes from the page's beat:

| page_type | cuts | what to focus | shot order | texts |
|---|---|---|---|---|
| character_intro | 4–5 | the face, body and clothes | establishing → wide → medium → close | ≤3 |
| dialogue | 4–5 | the cut carrying the decisive line | medium → close → medium → close | ≤4 |
| debate | 4–5 | the cut where the exchange turns | medium → medium → close → close | ≤4 |
| reaction | 3–4 | the close-up | wide → close → insert | ≤1 |
| reveal | 3–4 | the reveal itself | medium → wide → close | ≤2 |
| action | 4–5 | the impact | wide → medium → close → wide | ≤2 |
| transition | 3–4 | the time/place turn, when there is one | establishing → insert → medium | ≤1 |
| montage | 5 | the image that names the passing time, when there is one | wide → medium → insert → medium → wide | ≤1 |
| process | 5 | the step that matters, when there is one | medium → close → insert → close → medium | ≤2 |

`focus_count` is the number of moments the page shows at equal weight:

| focus_count | the page | layout |
|---|---|---|
| 0 | a continuous sequence with no decisive moment | even, no panel marked |
| 1 | one moment carries the page | one panel largest |
| 2 | two moments carry it: confrontation, before/after, two people met together | both panels largest, within 10% |
| 3 | a triptych the source gives as one beat (rare) | three panels largest |

Two people in a cut is not two moments. A page gets 2 only when both moments
carry the page.

Rules that make two sessions agree:

1. **cut 1 establishes the place** unless the page continues an action already
   in motion. The first cut at a new location is wide.
2. **a page with two or more characters needs one shared frame**: two or more of
   them in the same cut, whatever the shot size, so the reader sees how they
   sit, stand or face each other. Background is not required for this cut. A
   place change is a separate shot: it shows the new place and may include the
   characters or not. The shared frame may sit anywhere — not only cut 1 — and
   need not be the focus. Three single-face close-ups in a row without it is
   `conti.face-run`; a multi-character page with no shared frame at all is
   `conti.no-arrangement-shot`.
3. **the focus cuts are the largest panels**, close or medium shots (大ゴマは寄り).
   With one focus cut the area depends on the cut count: 3 cuts 36–41%, 4 cuts
   29–33%, 5 cuts 24–28%. The "1/3–1/2" big panel belongs to a 3-cut impact
   page; on a 5-cut page a half-page panel would crush the other four to 1/8.
   With two or three focus cuts there is no single big panel: those cuts are
   the largest and within 10% of each other. Zero focus cuts means equal cuts.
4. **small cuts are wide shots** (小ゴマは引き); alternate wide → close → wide, never
   two consecutive close-ups.
5. **the last cut in reading order is the page-turn hook** — a reaction, a reveal
   or an unanswered line.
6. **one text per source utterance or narration**. Never invent a line. Split a
   long line only at a sentence end.

A page whose `page_type` differs from the plan is `plan.page-type`; a focus list
of a different length than the plan's `focus_count` is `plan.focus-count`; a cut
count outside the range is `conti.cut-count`.

## Done when

- Every page of the block has `page_type`, `rhythm`, `focus_cuts`,
  `source_span`, `carrier_audit`, `reader_state` and `page_turn_hook`.
- `carrier_audit` names a decision for narration, sfx and dialogue; a cue the
  page drops has a reason, and the declaration matches the texts actually
  present.
- Each cut has a `shape`; exactly the panels in `focus_cuts` are marked
  `focus: true`, and their count equals the plan's `focus_count`.
- Every text entry has `lines.ko`, `lines.en`, `lines.ja`.
- Total panels per page stays inside the project range **and** the episode's
  count mix matches the policy distribution (not all 4).
- When every page of `episode_pages` exists, `pages/CONTI_APPROVED` is stamped.
  Write every block, not just this one.
