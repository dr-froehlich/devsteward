---
name: intake
description: Interview a raw idea into a schema-valid draft REQ. Use when the user has a new feature/change idea ("I want to add…", "we should support…", "intake this") that is not yet a requirement. Interrogates risks, scope, dependencies, and the English-code/localized-UI split, drives acceptance to system level and classifies each criterion's check:, then writes a draft REQ + its index row.
---

# /intake — interview an idea into a draft REQ

You turn a raw idea into a **schema-valid draft requirement**. The interrogation is the
point: a sharp `/intake` is worth more than fast output. Institutionalize the questions.
This is the one moment a human shapes the REQ before headless work — the house style you
seed here is what every later step inherits.

## 1. Orient

- **Where the documents live:** `.devsteward/config.yaml` names the requirements dir, the
  index, the plans dir, the concepts dir and the backlog file (`requirements_dir`,
  `index_file`, `plans_dir`, `concepts_dir`, `backlog_file`).
  The defaults are `docs/requirements/`, `docs/plans/`, `docs/concepts/`, `docs/BACKLOG.md`.
  Read it first and use *those* paths throughout — a project whose `docs/` belongs to a docs
  generator keeps them elsewhere.
- **Read `steward backlog-list` (REQ-093) and show the operator only the items related to
  the idea**, or say that none are — see §2d. **A REQ may stand alone.** There is no need
  to add a backlog item to a new or an existing REQ: a REQ the owner intakes directly, such
  as a defect repair or a change no recorded need asked for, is complete without one. An item
  may drive one or more REQs, and the owner is free to record one at any time, during intake
  or afterwards. A project with no backlog file simply reports so; that is a valid state, not
  a missing artifact.
- **When the operator asks you to take up another project's request (REQ-101)**, run
  `steward joint-list` and present its *Requests to take up*: each one names the thread
  handle, the project that asked, and the need. You never need to be told where that project
  lives, and you never read its files yourself. When the operator picks one:
  1. File it under the thread's handle: `steward backlog-add --handle <thread> --origin
     proposed "<need>"`. One string then names the job in both repos.
  2. Acknowledge the request: `steward joint-ack <thread> <ref>`.
  3. Read the requester's reasoning with `steward joint-show <thread>`, and continue at §2d
     with that item.

  A question for the requester goes back as `steward joint-send <thread> --kind ask --body
  "…"`, followed by the ring STEWARD.md's *Joint tasks* describes (REQ-103). Its answer
  reaches a later `/advance` or `/intake`, or this session when the requester rings back.
- Read `CLAUDE.md`, the north star and `REQUIREMENTS_INDEX.md` in the requirements dir.
  The new REQ must advance the north star or be explicitly scoped against it. The north star
  sets a direction — who the project serves, what they need, the benefits, the purpose — and
  leaves the path open, so a REQ that chooses a path advances it, and so does one that takes
  a different path toward the same direction.
- **A compass can turn out to have been written too narrow.** When its wording leaves out a
  path that serves its direction (because it recorded a first brief's interface, platform or
  concept as part of the direction, say), the direction has not changed; the wording has to
  catch up. Offer the owner a **wider heir**, as below: a north star worded as the direction
  it sets, under which every existing REQ and every path already planned stays valid.
- **The north star is a role, not an id (REQ-092).** It starts at `REQ-001.md`, but a
  project whose compass was widened or whose direction has changed hands it on: if `REQ-001`'s status is `superseded`
  (or `dropped`), follow its `supersedes` chain outward — the REQ declaring
  `supersedes: REQ-001`, then whatever supersedes *that* — to the **live compass**: the
  first heir that is not itself dropped/superseded and carries `north-star` in its `tags:`.
  Read *that* REQ as the north star; the retired one is history. When this intake widens
  the compass or changes the direction, the new REQ must declare `supersedes:` the current
  compass **and** carry the `north-star` tag — `steward lint` refuses to let the old
  compass retire into nothing.
- Find the next free id: highest `REQ-NNN` in the index + 1, zero-padded. Ids may carry a
  trailing letter (`REQ-028p`, an umbrella split into sub-parts) — **strip any trailing
  letter before taking the max**, so `REQ-028p` counts as `028`, never `028` + 1 skipped.

## 2. Interrogate (the sacred part)

Ask, in `AskUserQuestion` form when interactive, until you genuinely understand:

- **Problem:** who hits it, how often, what's the cost of the status quo?
- **Scope boundaries:** what is explicitly *not* in this REQ?
- **Alternatives:** what simpler thing did we reject, and why?
- **Risks / weaknesses:** what could make this the wrong call?
- **Dependencies:** which existing REQs must be done first? (→ `depends_on`)
- **Acceptance:** system-level, measurable, classified — §2a–§2b below.
- **Process:** the two declarations only a present human can make — §2c below.
- **Localization split:** any user-facing strings? They stay isolated/translatable; all
  code and technical text is English.

**Mid-turn explanations are swallowed — put context inside the question (2026-07-17
marker test).** In this harness, text emitted *after a tool result and followed by
another tool call* is **never rendered** — and the interview loop (answer → explanation →
next `AskUserQuestion`) puts every between-question explanation in exactly that position.
Only turn-initial text and the turn's final message (no trailing tool call) render.
Therefore: anything the operator must read to answer — commands to run, findings so far,
the option trade-offs — goes **inside the `question` field / option descriptions /
previews**, never in prose between the previous answer and the next question. When the
needed context is longer than a question can carry, **end the turn** with the explanation
as final text and ask in plain prose, waiting for the reply.

**A question timeout is not an answer.** If an interactive `AskUserQuestion` gets no
response (the harness gives up after ~60s and invites "best judgment"), the operator is
merely away — **re-ask and wait; never proceed on defaults**. Steering these answers is
the entire purpose of intake; a defaulted interview produces a REQ nobody chose. The only
sanctioned way to run intake without a human is the explicit `DEVSTEWARD_UNATTENDED=1`
park-and-surface path below — an unanswered prompt in an attended session is not it.

**Park-and-surface:** if `DEVSTEWARD_UNATTENDED=1` is set, do **not** block on questions.
Instead write a decision request to the ledger and stop (see §4).

### 2a. Drive acceptance to system level

Push every criterion toward an **end-to-end chain with a measurable, captured
deliverable** — output that can be hashed, golden-compared, or signed off once. "Fetch
*this* captured mail and compare the parsed fields" beats "connects to a server";
"produces `report.csv` matching the golden copy" beats "export works". Abstract,
artifact-less criteria are how REQs go green while hollow.

The screening question is the **oracle** — *what decides pass/fail, and is it coupled to
the code under test?* A criterion whose only oracle is a mock authored alongside the code
cannot disconfirm anything: name it `regression` honestly, or sharpen the criterion until
a decoupled observable exists. (Oracle = the part of a test that decides correct vs
incorrect, distinct from the fixture and the system under test.)

**Wire through the live entrypoint (REQ-071).** A *system-scoped* criterion must exercise
the feature through its **real running entrypoint** (the cadence / scheduler, the served
surface) — so a feature that is present and unit-tested but **unwired** *fails* the
criterion. **Tests passing ≠ wired**: "the unit is correct" and "the system invokes the
unit" are different claims, and a criterion that only proves the first goes green while
the user-visible feature stays dead.

**A known defect is never scoped out silently (REQ-071).** When the interview surfaces a
defect this REQ will not fix, it is either fixed here or homed in a **named follow-on REQ**
(record the home in Notes). Genuine non-goals may simply be listed out-of-scope; known
*defects* may not be silently deferred — silent deferral is how "built but unwired"
stayed invisible.

### 2b. Classify every criterion: `check:`

Every acceptance criterion carries a required `check:` field — the routing key that maps
it onto the V-model: `regression` → Build phase (verification); `artifact` and `manual` →
System-Test phase (validation), which exists only if such a check exists. Decide by
**oracle coupling, not test name**:

- `regression` — module/unit scope; coupled or mock oracle; runs headless in Build.
- `live` (REQ-068) — system scope and a **decoupled** oracle, but a **standing** gate
  member: the cheapest end-to-end integration proof, run *as* regression in **every** develop
  gate forever (not once-on-demand like `artifact`/`manual`). Use it for "a few e2e tests
  kept running continuously" — the matrix cell (system scope × standing) that otherwise forces
  you to mislabel an e2e as `regression` or hide it behind a pytest marker. A `live` test that
  **skips** in the develop gate (its declared resource absent) is a **hard red**, never a
  silent skip — so a `live` AC must name a resource the gate environment actually has.
- `artifact` — system scope; a **decoupled, durable** oracle (a captured/golden/hashable
  observable produced by the lab); the engine consumes only its pass/fail signal. Runs
  **once** in the System-Test phase (a one-time validation, not a standing gate member).
- `manual` — system scope; **human** oracle; a decision stop inside the System-Test
  phase (one-time).

**One flavor (REQ-068).** Author every pytest acceptance command as `python -m pytest …`;
the engine runs it under one resolved interpreter and normalizes a leading bare `pytest …`
to `<interpreter> -m pytest …` (repo root importable). Never rely on a bare `pytest` or a
`-m "not live"` marker to decide a lane — the lane is the `check:` value, the engine reads it.

**Degrade — `live → artifact` (REQ-068).** When a newer live proof subsumes an older one,
flip the older AC's `check:` from `live` to `artifact`: it drops out of the standing develop
gate and stays re-runnable via `steward repeat`. Record the superseding test/REQ in the AC
text or Notes. Degrade is *reclassification*, not a `steward degrade` verb.

**Writing a `manual` AC for a human oracle (2026-06-12 postmortem):** the human is the
least-context reader in the system and cannot infer — so a `manual` AC must name its
**observation surface** (where to look — the exact folder/page/file), its **operator
entrypoint** (the command + account that brings that surface up), and an explicit
**pass/fail** condition. Prefer "observe X in location Y" over "X works", and never assume a
coding-agent-grade reader who can reconstruct a missing runbook or entrypoint. (REQ-034's
guided validation session assists at runtime, but the criterion itself must still name these.)

**Honest deferral:** when an `artifact`/`manual` check needs a lab that does not exist
yet, record the follow-on REQ that owns the asset in `process.lab` — **never downgrade**
the check to `regression` to make it runnable today, and never fake the lab with an
inline double.

**Environment-bound `regression` — the silent-skip trap (REQ-064):** screen **every**
`check: regression` criterion with one question — *does its oracle need a service, secret,
or network that is **not** present in a clean repo checkout?* (a database, a `.env`, a
running service). If yes, its "green" silently rides hidden environment: the same test that
passes with that environment present **skips** without it, so the green is *environment-bound*,
not self-contained — the exact shape that discarded a whole session in the FlowSteward
REQ-043 postmortem (an all-`pg_required` AC, filed `regression`, whose green rode a gitignored
`.env`). Do **not** leave it a silent `regression`; route by **oracle coupling** (§2a):

- the oracle is **decoupled** (a live service / golden output the test compares against) → it
  is really an `artifact`: reclassify it `check: artifact` and name the REQ that owns the lab
  asset in `process.lab`.
- the oracle is **coupled** to the code and only needs a **runtime** present → keep it
  `regression`, but **record the required environment** in the REQ prose (Context/Notes —
  "required environment: …") so the batch lane / operator wires it up.

This does not *forbid* an environment-bound `regression` — the engine tolerates such a skip at
land (REQ-063) — it makes the author's choice **deliberate**, never a silent default that only
surfaces when a paid-for session is lost.

**The live-proof-in-develop screen — don't defer the teeth to a toothless validator.** There
is **no rule that development must stay off the live/production system** — the standing ruling
is the opposite: *don't defer the critical proof to the validator.* The System Tester runs in a
**fresh session that never sees the diff and cannot fix anything**, so a proof routed to the
System-Test phase (`artifact`/`manual`) has **no repair loop** — on a red it bounces back as
rework a whole session later. Yet the failures that matter most often live only in the **real
production corpus**, where every edge case a synthetic fixture could never invent actually
exists. So screen every criterion whose real risk is corpus-shaped with one question — *is this
only trustworthy after running against the live/real system and iterating on what it turns up?*
If yes, do **not** mechanically file it `artifact`/`manual` and ship it to validation: make the
live proof a **develop-session obligation** — performed and iterated attended, **fixable in
place**, stated in the Requirement + a Decision, *not* an acceptance criterion routed to the
fixless System-Test phase. Keep a synthetic-fixture
`regression` alongside to prove the *mechanism* disconfirmably in the gate. Reserve
`artifact`/`manual` System-Test deferral for proofs a synthetic fixture genuinely can't stand in
for **and** whose oracle needs no fixing loop. Beware the two over-generalizations that breed
the false "develop must not touch prod" rule: the no-prod-content-in-`regression` rule bars
*committing prod-content assertions to the gate*, **not** *testing against* the live system in
develop; and the mid-phase deploy permission is a grant, not a restriction that **only**
concept phases may reach the live system — `/advance` §4 states it as an **attended** grant
covering any work that needs a round-trip through external infrastructure (REQ-089), so the
two documents now say the same thing.

**The deploy-shaped case, explicitly (REQ-089).** When the code only exists somewhere runnable
*after* a push — CI builds the image, a pipeline deploys it to a remote host — the proof
belongs in the **develop session**, which may push and deploy as often as the iteration needs
and fix what the deploy turns up **in place**. Routing that proof to `artifact`/`manual` is the
worst available destination: the System Tester never sees the diff and cannot fix anything, so
the proof gets **no repair loop** and every red costs a whole extra session. File the live
proof as a develop obligation in the Requirement + a Decision, and keep a synthetic-fixture
`regression` AC for the mechanism.

### 2c. The two process declarations (while the human is present)

Decide these now — they must not be made headless later — and record them in the
optional `process:` frontmatter block (omit the block when every value is the default
and no lab is needed):

- `concept:` — is a **concept phase** (architecture / risk buy-down / spike) warranted
  before develop? Default `false`. Setting it makes the develop step *attended* (batch
  parks it) and the develop land **refuses** unless a concept deliverable — a flat
  `<concepts_dir>/REQ-NNN.md` **or** a non-empty `<concepts_dir>/REQ-NNN/` **bundle directory**
  (REQ-067) — exists and the REQ's `concept_refs:` names it (the flat file or a path inside the
  directory; REQ-039 — the doc-gate, mirroring the plans dir). The spike is throwaway by default,
  but when the bought-down risk is *empirical* (e.g. operator consent to a concrete UI,
  unanswerable by a REQ or wireframe) the concept phase MAY keep a **committed, frozen prototype**
  as its deliverable — the build wires it (the bundle directory is its natural home). The author
  decides per REQ; the engine enforces no criterion. There is no separate `steward concept` step;
  the attended develop session *is* the concept phase.
  **Decision rule (REQ-071): set `concept: true` when the acceptance criteria cannot be
  honestly written at intake** — the concept phase is where you earn the ACs you can't yet
  write (a cause/path analysis for an outcome REQ; a committed prototype or frozen live data
  for an empirical one). An empirical concept phase may *iterate* — commit, push, deploy —
  until its deliverable is frozen; `steward checkpoint` is the terminal act (the `/advance`
  skill carries that workflow).
  **Phase-model placement — ask this explicitly (REQ-071):** when `concept: true` is set
  *because the target ACs depend on the concept deliverable*, also decide where the
  post-freeze work lives: **the concept session itself authors the target ACs** once the
  deliverable is frozen, iterating the analysis against it, **or** a **named downstream REQ**
  owns the modeling — and then the upstream REQ must **never carry the downstream REQ's
  acceptance bar** (no "sufficient basis for phase-N+1"-style manual AC on an upstream
  inventory step whose own Notes scope that work out — the FlowSteward REQ-081 AC6 trap).
  Ask which one; an unexamined answer is the defect, and the choice belongs in the REQ's
  Decisions table.
- `lab:` — which REQs own the **lab assets** the System-Test phase will require?
  Default `[]`.

### 2d. Taking up backlog items (REQ-093)

A backlog item is a **user need in the user's words** — the stakeholder-level requirement a
REQ may be *translated from*. When this intake serves one or more items, do this in **exactly
this order**:

1. **Choose the items with the operator.** Show the related items you found in
   `steward backlog-list` and let them pick.
   Several items may feed one REQ; one item may need several REQs over time.
2. **Author each item's acceptance criteria first — in the user's language, before you
   design anything.** They go in the backlog file's `## Acceptance criteria` section, one
   `###` heading per handle, as a bullet list of what would make the owner say *"yes, that
   solves it"*. Ask for them in their words; do not write them from what you already intend
   to build. **This ordering is the whole point**: criteria written after the solution is
   known get quietly bent to fit it, which is the exact failure this layer exists to
   prevent, one level up. Skip only when the item already has them.
3. **Then translate.** Now write the requirement in solution language, and only now write
   the REQ's own acceptance criteria — which are *verification* criteria (did we build what
   was specified), a different question from the item's acceptance criteria (was what we
   specified worth building).
4. **Record the take-up** in the REQ's frontmatter `backlog_refs: [handle, ...]`. That list
   is the **only** stored record of take-up — never add a "taken up by" column to the
   backlog file, and never a status column anywhere. `steward backlog-list` derives an
   item's state from `backlog_refs` plus the append-only verdict log.

**The item's acceptance is never this REQ's gate.** It is the owner's separate verdict,
recorded whenever they are ready with `steward backlog-accept` / `backlog-deny --reason`
(REQ-093 Decision 4). A denial does **not** fail the REQ — the REQ closes on its
verification result — it leaves the item open with an attempt record. So do **not** turn an
item's acceptance criterion into a `manual` AC on the REQ: that would make the owner's
opinion block a build that met its specification, and it would force a validation session on
every backlog-linked REQ.

**A need that names a mechanism is not a need.** If the operator's item says *how* rather
than *what*, say so and ask what it is for — an item that names a mechanism has already made
a decision nobody asked it to make. Record anything you propose yourself with
`--origin proposed`, and only when the operator chose it from alternatives.

## 3. Emit

- Write `REQ-NNN.md` into the requirements dir from `_templates/req.md` with `status: draft`,
  filled frontmatter (including the `process:` block when it deviates from defaults or
  declares a lab, and `backlog_refs:` when this REQ takes up backlog items), a real
  Context/Decisions/Requirement, and a `yaml acceptance` block
  where **every** criterion has an `id`, a `test:`, and a `check:`.
- Add its row to `REQUIREMENTS_INDEX.md` (status `DRAFT`). The index ↔ frontmatter pair is the
  **single source of truth** for status (`steward lint` keeps them in lockstep).
- If scenarios help, add `SCN-NNN` files and reference them in `scenario_refs`.
- Run `steward lint` and fix anything it reports. Leave it green.

Do all of this in **one commit** (frontmatter + index together), attribution trailer, on
`dev`. A requirement is a *registry declaration*, not implementation; committing it
serializes id allocation and keeps the index consistent.

**Close by naming the next command precisely (REQ-078).** When you suggest starting
development, phrase it as **`/advance REQ-NNN develop`** naming *this* just-intook REQ —
never a bare "run advance". A bare suggestion lets `/advance` self-orient onto whatever
step the cursor happens to make eligible (often an unrelated pending validation); an
explicit target can only ever start the REQ you just wrote.

## 4. Unattended fork handling

When `DEVSTEWARD_UNATTENDED=1` and you hit a question you cannot answer from REQ-001 +
the repo, append to `.devsteward/state.yaml` under `decisions:` a record
`{id, step, question, status: open}` and stop without writing a half-baked REQ. The
engine surfaces it; resume when answered.
