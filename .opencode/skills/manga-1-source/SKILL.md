---
name: Manga 1 Source
description: Run once per episode. Creates the episode record at projects/<slug>/episodes/<ep>/episode.json and locks its story into episodes/<ep>/source/novel.txt — either the user's own prose, or prose authored from a premise, a genre or an outline — then stamps the source gate. Use when starting a new episode or replacing an episode's story.
---

# Source

**Requires** — `wizard.json`, and an episode id.
**Produces** — `projects/<slug>/episodes/<ep>/episode.json`,
`projects/<slug>/episodes/<ep>/source/novel.txt`,
`projects/<slug>/episodes/<ep>/source/APPROVED`.
**Gate** — `episodes/<ep>/source/APPROVED`.

This skill owns one episode's record and its source text, and nothing else.

## Steps

### 1 — Which road

Read `wizard.json` for the road already chosen, or ask if it is absent:

```
Do you have this episode's story, or only an idea?
  1. I have it — I'll paste the text            [default]
  2. Only a premise — you write it
  3. Only a genre and mood — you invent it
  4. An outline — you expand it into prose
```

Both roads end at the same artifact. A provided story is **split** into pages
later; an idea is **grown** into a story here.

### 2 — Get the text

**Road 1 — the user has it.** Take the paste exactly as given, keeping the
separators, the scene breaks and the speaker labels. Go to step 4.

**Roads 2, 3, 4 — author it.** Write a **treatment** first: a one-paragraph
premise plus a beat list. Show it and wait.

```
Is this the story you want?
  a. yes, write it out in full      [default]
  b. change the premise
  c. change the beat list
  d. start over
```

On approval, expand the treatment into prose. Then show the prose and wait for
approval before writing.

### 3 — Page count is judged, not assumed

Do this for **every** road, before the project settings are finished. The novel
decides the size; a default of 12 is not an answer.

1. Save the story first (step 4 below writes `novel.txt`).
2. Call `projects_assessment_run {slug, ep, dry:true}`. It returns the measured
   character count, the dialogue share and the density.
3. Read the story and count the **distinct beats** — one user-visible change each
   (a demand, refusal, reveal, reversal, reaction, or a location/time cut that
   carries new information). A paragraph is not a beat.
4. Compute the guideline band with
   `../manga-craft/templates/story-pacing.json`:
   `target = ceil4(chars / chars_per_page)`,
   `floor = ceil4(beats / 2)`,
   `ceiling = min(32, ceil4(beats))`,
   `recommended = clamp(target, floor, ceiling)`.
5. Write a page-by-page breakdown at the count you are proposing, then **report
   the actual count** and ask:

```
이 원고는 5,902자, 대사 27%(balanced)입니다.
권장 밴드는 하한 12 · 표준 16 · 상한 24페이지이고,
제 브레이크다운은 실제로 16페이지입니다.
16페이지로 갈까요, 아니면 다른 수(4의 배수, 4~32)로 할까요?
```

The band is **advice**, not a gate. The only hard rules are a multiple of 4 and
4..32. If the user asks for 30, say it is not a multiple of 4 and offer 28 or 32.
If they choose another count, rewrite the breakdown to exactly that count and say
so. Never report one number while writing another.

6. Post it with `projects_assessment_run {reply, apply:true}`. This writes
   `source/assessment.json` and copies `episode_pages` + `panel_range` into
   `project.json` for the human to see in the settings step.

### 4 — Write and stamp

1. If the gate exists, say so and stop. Replace a source only when asked to.
2. Write `episodes/<ep>/episode.json`:

```jsonc
{
  "id": "ep02",
  "title": { "ko": "두 번째 밤", "en": "The Second Night", "ja": "二夜目" },
  "source_origin": "provided",
  "cast": [],
  "page_budget": "estimate",
  "page_total": null
}
```

`cast` is filled once the cast for this episode is known; `page_total` is
written when the page count is set.

3. Write `episodes/<ep>/source/novel.txt`.
4. Stamp `episodes/<ep>/source/APPROVED` with a one-line note: which road, and
   the date.

## Done when

- `episode.json` exists with an id and a 3-language title.
- `source/novel.txt` is the approved story.
- `source/APPROVED` exists and names the road.

## Hand over

Say the episode's source is locked and the page count has been judged and
approved (show the page number and the band).
