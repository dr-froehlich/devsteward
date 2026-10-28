# REQ-106 — One request at a time, an unreadable REQ shrinks, criteria when adding

Plan for `REQ-106:develop`. Requirement: `docs/requirements/REQ-106.md` (8 decisions, two
`live` and two `regression` ACs, no concept phase, no System-Test phase). Decision 1 was
amended during develop: a per-request lock instead of `threaded=False` (measurements in the
REQ).

## 1. One request at a time (Decision 1)

`devsteward/dashboard/app.py`

- `_WRITE_LOCK` becomes `_REQUEST_LOCK`, still one module-level `threading.Lock`.
- `create_app` wraps `app.wsgi_app` in a function that holds the lock while it calls the inner
  WSGI app **and** drains its response iterable into a list. A view renders its template before
  it returns, but draining inside the lock makes "until the response is fully rendered" true
  for any response shape, not only for the views of today.
- `_run` no longer takes the lock itself: the request it runs in already holds it. A second
  `with` on a non-reentrant lock would deadlock.
- The wrapper sits on the app, not on the server, so the Flask test client and `steward
  dashboard` both run under it.

`devsteward/cli.py` keeps `threaded=True`: a thread per connection, so a browser's idle
connection only ties up its own thread. A comment there says why it must stay threaded.

## 2. An unreadable REQ shrinks to an error line (Decision 2)

`devsteward/dashboard/model.py::load_project`

```
reqs = None
try:    reqs = load_reqs(...)              -> view.reqs
except: view.error = "requirements: <exc>"
if reqs is not None:
    try:    status, attention              (with reqs: no re-parse)
    except: view.error += "status: <exc>"
backlog:
    reqs is None   -> view.backlog_error = "backlog states cannot be derived without the REQs
                                            (see the requirements error)"
    else try bits(cfg, reqs).standings()
         except Exception -> view.backlog_error
```

Status is skipped when the corpus failed. Its executor needs the corpus, so it would re-parse
every REQ and fail on the same file: a duplicate error and a second parse of each file, which
AC3 forbids. `steward status` fails on such a project too, so the page now matches the CLI.
The backlog part catches any exception, like the other parts of `load_project` do; that is the
function's own promise, not a catch-all for the app (Decision 3).

`templates/project.html`: the "No items yet" line shows only when there is no
`backlog_error`, because with an error it would claim the project keeps no items.

## 3. Criteria when adding (Decision 4)

- `backlog.add(cfg, need, *, handle, origin, template, criteria=None)`: after `append_item`,
  a non-empty `criteria` goes through `set_criteria(new_text, handle, criteria)`. The
  read-back gets the stored criteria (`one_line` per bullet, empties dropped), the same
  expression `edit` uses. A shared private helper `_stored(criteria)` serves both.
- CLI `backlog-add` gains `--criterion` (repeatable), with the same help wording as
  `backlog-edit` minus the "replaces" clause, and echoes the criteria like `backlog-edit` does.
- `app.py`: `_criteria_from_box(raw) -> list[str] | None` is the one parser of the criteria
  textarea (one per line, leading `-`/`*` stripped, blanks dropped). `backlog_edit` and
  `backlog_add` both call it. On add, an empty box means no criteria.
- `project.html` add form: an *"Acceptance criteria (one per line)"* textarea, the same label
  as the edit form's.

## 4. Docs (Decisions 5 and 6, REQ-094 same commit)

- STEWARD.md "The backlog": the "A REQ may stand alone" text replaces the existing sentence.
  The code sketch shows `[--criterion "…"]…` on `backlog-add`. The verb-table `backlog-add`
  row names `--criterion`.
- `/intake` §1 (`.claude/skills/intake/SKILL.md`, one inode with its template): the same text
  replaces the existing sentence.
- Handbook `_01-format.qmd` §backlog: the same text as prose. Its verb-table `backlog-add` row
  names `--criterion`.

## 5. Tests

| AC | File | How |
|---|---|---|
| AC1 `live` | `tests/test_req106_served_dashboard.py` | Spawn `<sys.executable> -c "from devsteward.cli import main; main()" dashboard --root R --port P` as a subprocess. R holds two stamped projects with a backlog and 150 REQs each, enough for an overview load of about a second. Thread clients loop over `/`, `/p/a`, `/p/b`; one client posts the edit form 5× (need + criteria together). Assert every GET is 200 and every POST is 302 (no redirect follow), then `steward backlog-list` (CliRunner, cwd=a) shows the last need and criteria. An idle socket stays open throughout. |
| AC2 `live` | same file | With an idle socket open, thread 1 starts `GET /`; once the server has accepted it (a short sleep), thread 2 requests `/p/a`. Record each response's completion time; assert the project page completed after the overview. |
| AC3 | `tests/test_req106_unreadable_req.py` | A root with A (invalid frontmatter), B (empty REQ file), C (healthy), each with a backlog. Flask test client: `/` is 200 and names A, B, C; `/p/a` and `/p/b` are 200 with the file name and the parse error, the backlog error line, and no "No items yet"; `/p/c` shows its states. A counting `parse_req` proves no file is parsed twice per page load. |
| AC4 | `tests/test_req106_add_with_criteria.py` | Two identical projects. CLI `backlog-add --handle h --criterion A --criterion B "need"` in one; the dashboard add form with `need`, `handle=h` and `criteria="A\r\n\r\n- B\r\n"` in the other. The two files are byte-identical; `backlog-list` shows A and B. A criterion with an embedded line break folds. An add without criteria writes no `### h` block. |

**The develop obligation (REQ Requirement):** write AC1 and AC2 first and run them against the
unfixed code, five runs each, then record the red rate in the REQ's Notes.
