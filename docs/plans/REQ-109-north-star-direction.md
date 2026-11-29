# Plan — REQ-109: the north star sets a direction and stays open on the path

[REQ-109](../requirements/REQ-109.md), backlog item `north-star-role`. Text only: five
documents change, one test's answer table follows the template's new placeholders. No engine,
lint, schema or `STEWARD.md` change (Decisions 4, 9).

## Files

| File | Change |
|---|---|
| `devsteward/templates/.claude/skills/bootstrap/SKILL.md` (one inode with `.claude/skills/bootstrap/SKILL.md`) | §1: the interview asks for who the project serves, what they need, the benefits, the purpose — replacing "the single north-star outcome". "Interrogate like `/intake` does — a vague north star poisons everything downstream" becomes guidance that sharpens the direction and tests it for openness, and that welcomes the brief's path as the first path to explore, carried to the close. §2: "tight" goes; "frozen" is explained as superseded, never edited in place, by a wider heir or a new one. §3: the closing move names the brief's path as the first `/intake`. Park-and-surface unchanged. |
| `devsteward/templates/docs/requirements/REQ-001.md.tmpl` | Context: the north star as long-term direction, open on the path, narrowing left to later REQs and backlog items, superseded not edited (wider / new). Decision 1 becomes a fixed row about how the direction is set. Requirement: four labelled slots. Notes: the brief's paths go to the first `/intake`. AC1 and its Notes untouched. |
| `devsteward/templates/CLAUDE.md.tmpl` | Lines 10–11 rewritten to the same statement. |
| `devsteward/templates/.claude/skills/intake/SKILL.md` (one inode with `.claude/skills/intake/SKILL.md`) | §1: a REQ that chooses a path, or a different path toward the same direction, advances the north star; a compass whose wording leaves out a path serving its direction was written too narrow, and the remedy is a wider heir keeping every REQ and the roadmap. The supersede sentence covers "widens the compass or changes the direction". "live compass" and "north-star" stay (REQ-092's test reads them). |
| `devsteward/handbook/_00-method.qmd` | Rule 2 restated. |
| `devsteward/handbook/_04-skills.qmd` | The `/bootstrap` paragraph says what bootstrap co-authors and where the brief's path goes. |
| `tests/test_req087_north_star_bootstrap.py` | `ANSWERS`: `NORTH_STAR_GOAL` / `_OUTCOME` / `_USER` replaced by the four new slots. |

## Placeholders

`{{NORTH_STAR_USERS}}`, `{{NORTH_STAR_NEEDS}}`, `{{NORTH_STAR_BENEFITS}}`,
`{{NORTH_STAR_PURPOSE}}` — one per item of the direction, so bootstrap's interview, the
template and the owner's criteria name the same four things. The old three are removed
everywhere (template and the test's answer table); nothing else fills them.

## Wording rule

Positive throughout (Decision 6): each text says what the north star states and where a path
goes. No new "never" sentences; the existing "never weakened in place" stays as it was.

## Verification

AC1 (`test_stamped_skeleton_lands_req001_via_checkpoint`): a stamped skeleton filled from the
answer table — the new slots included — lands REQ-001 through `steward checkpoint`. The
rest of `test_req087_north_star_bootstrap.py` and `test_req092_compass_handoff.py` must stay
green (they read the template and both skills). Full suite via the develop gate. No proof of
the guidance's effect (Decision 7).
