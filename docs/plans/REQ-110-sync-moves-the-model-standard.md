# REQ-110 — `steward sync` moves a project to the current model standard

Plan for `REQ-110:develop`. Requirement: `docs/requirements/REQ-110.md` (10 decisions, five
`regression` ACs, no concept phase, no System-Test phase).

## 1. The judgement — new module `devsteward/modelstd.py`

Pure: it knows the config file and the standard, not the lock. Values are flat dotted keys
relative to `claude:` (`model`, `effort`, `steps.repair.model`, …).

- `standard(templates_root)` — the values of the template's `config.yaml.tmpl`; `{}` when the
  template ships none, and then nothing is judged or recorded.
- `shipped_before_records()` — the two standards of Decision 6, from
  `devsteward/schema/model_standards.yaml` (inside `schema/**/*` package-data, outside
  `templates/`, so never stamped).
- `classify(root, templates_root, record)` → one `Value(key, value, standard, state)` per key,
  state `in-sync` / `behind` / `custom`. The record is the only baseline when there is one; the
  shipped list applies only without one. Empty (`model:`, `null`, `""`) counts as missing, as
  `Config.model` already reads it.
- `move(root, values)` — the in-place edit.

## 2. The edit (Decision 9)

`YAML().compose()` gives each scalar's character offset, for flow and block style alike and
through anchors and aliases. Only that token is replaced (quotes and anchor kept), on the
decoded bytes, so line endings and comments stay. The file is written, loaded back from disk and
compared **as a whole document** with the original document plus the intended values. Any
mismatch — e.g. an anchor shared with another key — restores the original bytes.

## 3. The record — `devsteward/skillsync.py`

- `stamped.lock` gains one key, `model-standard`, holding the flat map. `read_lock` keeps
  returning artifact hashes only; `read_model_record` returns the record; `write_lock` preserves
  the record unless given a new one, so pruning cannot drop it.
- `seed_lock` writes it (`steward new`); `sync` refreshes it for every value after the config
  is written. A failed edit leaves the old record, so the values stay *behind*, not custom.
- `drift()` appends `model standard: stale` while a value is behind. `steward status` and the
  dashboard both read `drift()`, so both follow with no code of their own. Custom is not drift.
- `SyncResult.models` carries moved, custom and error; `cli.sync` prints them.

## 4. Text (same commit)

`STEWARD.md` (artifact section, `sync` row), the handbook's engine chapter, the comment above
`claude:` in `config.yaml.tmpl`, `sync --help`.

## 5. Tests — `tests/test_req110_model_standard.py`

One per AC, through the CLI, with a mutable template copy as the "upgraded engine".
`test_req091_model_surfacing.py` gets the named exemption for the data file.

## 6. Proof

Run the new sync on scratch copies of the governed projects' `config.yaml` and `stamped.lock`;
outcome per project into the REQ's Notes.
