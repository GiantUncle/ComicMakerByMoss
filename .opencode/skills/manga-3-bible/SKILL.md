---
name: Manga 3 Bible
description: Builds the project's cast pool at projects/<slug>/bible/characters.json — each character with a name-slug id, anchor terms, one signature, one canonical appearance-only descriptor and the parts that descriptor is made of — and stamps bible/APPROVED. Extends the pool for a new episode. Use after project.json exists.
---

# Cast bible

**Requires** — `episodes/<ep>/source/APPROVED`, `project.json`.
**Produces** — `projects/<slug>/bible/characters.json`,
`projects/<slug>/bible/APPROVED`, and the episode's `cast` list.
**Gate** — `bible/APPROVED`.

Character rules are in `../manga-craft/character-consistency.md` (R-A~R-E) and
`../manga-craft/authoring-spec.md` §7. This skill owns the cast; it does not draw
them.

## Steps

1. Read the episode's source — `episodes/<ep>/source/novel.txt` (manga) or
   `episodes/<ep>/source/brief.md` (comic) — and list every character who speaks
   or matters in it, plus the recurring props. Those already in the pool stay as
   they are; the new ones are the work of this pass. Ask the user to confirm,
   rename, add or remove.
2. Record the episode's cast subset in `episodes/<ep>/episode.json` — the pool
   members who appear in this episode, by slug.
3. Write the pool:

```jsonc
{
  "characters": [
    {
      "id": "sol-eum",                              // slug — also the folder name
      "name": { "ko": "김솔음", "en": "Kim Sol-eum", "ja": "キム・ソルム" },  // optional; omit or leave empty if unnamed
      "role": { "ko": "주임", "en": "junior officer", "ja": "主任" },
      "age_phrase": "a woman in her mid-twenties",
      "anchors": ["a soft oval face", "calm dark eyes", "a low ponytail"],
      "signature": "a small mole under the left eye",
      "body": "slender, held upright",
      "default_outfit": "a fitted charcoal studio suit over a crisp white shirt",
      "descriptor": "Apparent age group: young adult. She is a woman with a soft oval face, calm dark eyes and a small mole under the left eye, her sleek dark hair pulled into a low ponytail; she is slender and held upright, and wears a fitted charcoal studio suit over a crisp white shirt.",
      "identifier_label": "the young woman",
      "reference": { "sheet": null, "approved": false },
      "consistency_risk": "HIGH",
      "first_seen_episode": "ep01"
    }
  ],
  "objects": [ { "id": "rag-bear", "name": {…}, "descriptor": "…" } ]
}
```

**The example above is a shape, not content.** Never copy its names, anchors or
outfits — derive every card from the source. A card whose anchors match the
example instead of the story is wrong.

4. **`id` is a kebab-case slug of the character's name** — `sol-eum`, `brown`,
   `lee-jaheon`. It is the folder name and the wiring key.
   A walk-on with no name takes a slug of the role: `masked-chief`, `bus-driver`.
   **`identifier_label` carries the single strongest identifier** — the one
   adjective that tells this character from every other on the page (reference:
   `the bald traveler`, `the petite 15-year-old sailor-uniform schoolgirl`).
   `the young woman` / `the young man` is too weak: they differ only by the noun.

5. **`descriptor` is appearance only, and its shape is fixed by
   `../manga-craft/character-consistency.md` §9.** Write it as that contract
   says:

   - **Start with the apparent age group**, exactly one of `child · young
     teenager · older teenager · young adult · adult in their thirties ·
     middle-aged · elderly`, in the form `Apparent age group: young adult.`
   - then apparent sex, then **face shape · build · distinctive facial features
     (moles, freckles) · skin tone · eye shape, size and colour · hair (length,
     colour, style, bangs) · headwear · accessories · clothing (collar, sleeves,
     decorations)**.
   - **Clothing is the garment, not its current state.** A fastener is described
     as part of the garment (`a fitted jacket with a front zip`), never in a
     position the story will change (`zipped to the collar`, `sleeves pushed up`).
     The descriptor is pasted onto every page, so a baked state contradicts the
     action on the page where it changes.
   - Cover **each item in the §9 list, not just the easy ones.** The reference
     descriptors are long (a lead runs several sentences). In particular never
     drop: **skin tone** (`fair creamy peach-flushed skin`), **eye size and
     colour** (`bright expressive light-amber eyes`), **hair texture and style**
     (`silky dark-brown hair … airy translucent wisps of bangs`), the
     **jaw, chin and neck the head sits on** (`a softly tapered chin, a slender
     graceful neck`) — the silhouette, not just the front-of-face features — and
     the collar/sleeves of the clothing. A two-clause descriptor is what makes a
     face drift — write four or five.
   - **Guard the age against drift.** When the age group could be misread (a
     teenager, or a slight adult), pin the build in the descriptor the way the
     reference does: `with true adolescent grace — neither a big-headed
     10-year-old child nor a mature 20-year-old woman`. The guard is part of the
     descriptor, not an aside, and it is the one place a `neither … nor` clause
     is allowed (`authoring-spec.md` §11.4 excepts it: it bounds a proportion,
     it does not name a missing feature).
   - **A side is the character's OWN left/right**, never the viewer's:
     `a small mole under her left eye` means *her* left, which falls on the
     viewer's right when she faces the camera. State a side-specific mark once,
     from her body; it stays on that side and never doubles, however the shot is
     framed. Keep the signature to **one** such mark — a left/right feature is the
     easiest thing for a model to mirror.
   - **Never** pose, expression, gaze, camera angle, framing, lighting,
     background, art style or medium, a numeric age, or invented names,
     personality or backstory. If several figures are visible, describe one.
   - **Written as sentences, not a comma list** — 4 to 6 sentences, 70 to 110
     words. A list of nouns ("a soft oval face, a slender build, fair skin")
     names the parts but does not draw a person; the reference descriptors
     describe the silhouette — the chin, the neck, how the hair falls — in
     prose.
   - **Write positives only.** A descriptor never says what a figure lacks
     (`no hair`, `no skin tone`, `no accessories`): say what is there instead
     (`a bare CRT television head`, `unpainted metal`, `bare hands`). A
     "no X" sentence is mis-read as "X" by the drawing model
     (`../manga-craft/authoring-spec.md` §11.4).

   Style belongs to the project and is applied when the sheet is rendered;
   baking "gouache 2D illustration" into a character makes every character carry
   the same style sentence and says nothing about the face.

   **The `default_outfit` follows the story.** The descriptor is copied onto the
   frame that anchors the character, so it must match what the source/brief has
   them wearing (a uniform, a costume, a specific garment). If the brief puts the
   character in a high-neck zip dress, that is the `default_outfit` — not a
   generic cardigan. A deliberately different outfit is a per-frame change, not
   the card.
6. **`name` is optional.** If the story names the character, write the name in
   all three languages. If the story gives no name, **leave `name` empty** (all
   three empty, or omit the field) — do not invent one. A person is
   **described, not named**: identity is the `descriptor`, and `id` (the slug) is
   the wiring key. A name enters an image only where the name itself is drawn — a
   name tag, a sign, a title. `descriptor` stays in English.
7. Stamp `bible/APPROVED`.

## Done when

- Every card has a slug `id`, 2-4 anchors, exactly one signature, and an
  appearance-only `descriptor`. `name` is in all three languages **or empty**
  (a character the story never names).
- The episode's `cast` lists every character who appears in it, by slug.
- `bible/APPROVED` exists.

## Hand over

Say the cast is locked.
