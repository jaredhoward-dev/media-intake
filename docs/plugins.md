# Plugins

A plugin adds project-specific steps without forking the tool: registering
filed clips in your own catalogue, an extra review tab in the gallery, and so
on. It is a Python module you list in the config:

```toml
[plugins]
paths = ["~/src/my-media-plugin"]   # appended to sys.path (after the stdlib and the package)
modules = ["my_media_plugin"]
```

A plugin runs in-process with your user's rights. List only code you wrote or
read. Every hook is optional; the tool calls each hook on every listed module
that defines it (`media_intake/plugins.py`).

## `after_tag(files)`

Called by `media-intake tag BATCH` after the sidecars are written.
`files` is a list of dicts for the batch's filed files, never a file the
sensitive scan flagged, quarantined or erased:

```python
{"path": "/abs/path/clip.mp4", "project": "Run Club", "event": "park-race", "date": "2026-05-01"}
```

`project` is `Personal` for files outside every project folder; `event` and
`date` may be `None`. Use it to write your own registry rows for a project's
clips, for example.

## `after_erase(shas, paths)` and `after_trash(shas, paths)`

Called after files are deleted, so a plugin can drop its own records of them
(the registry rows `after_tag` wrote, for example):

| Hook | Called by |
| --- | --- |
| `after_erase` | `erase BATCH`, `forget FILE...`, `to-records --finish` (each erases through the same path), and `sweep-erased --yes` when it deleted something |
| `after_trash` | `trash ... --yes` (also `--from-digikam`) when it deleted something |

The gallery's Trash, Erase and Suggested junk Apply, and the review page's
trash and erase decisions, all run these commands, so they call the hooks too.

- `shas`: a sorted list of the sha256 checksums of the content deleted. For
  `erase`, content you released from the quarantine is not in it (only its
  quarantined copy went).
- `paths`: a sorted list of the absolute paths the command deleted or
  forgot: library files and their quarantine copies, copies the home and
  drive sweeps found, and phone originals. Match on the ones you know and
  ignore the rest.

Each hook is called **once per command**, after every delete has happened,
never before and never on a dry run (`trash` and `sweep-erased` without
`--yes`). A plugin that raises (or calls `sys.exit`), or that fails to
load (no longer importable, a syntax error, an error raised at import), never
stops or undoes the delete: the command prints one line naming
the plugin and the error's type (never its message, which may name a file),
writes the traceback to `plugin-errors.log` (0600) in the state folder, and
goes on. `erase` and `forget` count it in the coverage report's "left" as
"plugins that failed after_erase"; `sweep-erased` prints the count. The exit
code is not changed. A command stopped partway (a crash, Ctrl-C) never gets
to its hook, so a plugin that also drops rows for files no longer on disk
catches up on its own.

## `promote_target(path, project)` and `after_promote(moves)`

`media-intake promote FILE... --to PROJECT` moves library files into a
project folder ([intake.md](intake.md#promoting-files-into-a-project-folder)).

- `promote_target(path, project)` is asked for each file when no `--into` is
  given, on the dry run too: return the subfolder of the project folder the
  file goes to (relative, e.g. `"2026-05-01-race/phone"`), or `None` to let
  the next plugin answer. `path` is the file's absolute path, `project` the
  project's key in the config. With no answer the file goes in the project
  folder itself. An answer outside the project folder (absolute, `..`), or a
  plugin that raises, refuses that file (the traceback goes to
  `plugin-errors.log`); the other files still move.
- `after_promote(moves)` is called once per `promote --yes` and
  `promote --undo --yes` that moved something, after the moves, never on a dry
  run. `moves` is a sorted list of `(old, new)` absolute paths of the files
  moved (each `.xmp` sidecar moved with its file; it is not listed). Use it to
  move your own records of the files. Failures are handled as for
  `after_erase`: one line, the traceback in `plugin-errors.log`, the moves
  stay done, and the exit code is not changed.

## `gallery_views()`

Returns a list of extra gallery tabs, shown in the sidebar's views after Trash
suggestions. Each is a dict:

| Key | Type | What |
| --- | --- | --- |
| `id` | slug (`[a-z0-9-]`, up to 32) | The tab id; its routes live under `/plugin/<id>/` |
| `title` | str | The tab label |
| `script` | str | JavaScript, inlined into the page, that sets `window.mediaIntakeViews[id] = {render(el, ctx)}` |
| `get` | `callable(rest, query) -> (status, json) or None` | `GET /plugin/<id>/<rest>`; `None` is a 404 |
| `post` | `callable(rest, body) -> (status, json) or None` | `POST /plugin/<id>/<rest>` with a JSON object body |
| `post_read_only` | `True`, optional | Declares that `post` never writes the library: it is called without the library lock (below) |
| `media` | `callable(rest) -> {"path", "mime"} or None` | `GET /plugin/<id>/media/<rest>`, served with Range support |

`render(el, ctx)` gets the tab's container element and `ctx` with
`ctx.api(path, body)` (GET without a body, POST with one, relative to the
plugin's routes), `ctx.media(path)` (a URL for the plugin's media route) and
`ctx.el(tag, class, text)`.

The gallery's own guards run before any plugin route: the session cookie,
the Host and Origin checks and, for POST, the CSRF header and a JSON body of
at most 1 MiB. A `media` file is served only if it is a regular file (no
symlink) outside the state folder and not flagged, quarantined or erased;
otherwise the route answers 404. The page's Content-Security-Policy still
applies: no external scripts, styles or connections.

### Plugin POSTs hold the library lock

A `post` handler may write sidecars or other library files, so the gallery
calls it inside the library lock ([intake.md](intake.md), "One writer at a
time"), the same `writing()` guard that Keep, my tags and Rotate use. The
lock is taken before your handler runs and released after it returns; it is
never waited on. While anything else holds it (a Trash or Erase job, a
review run, a CLI `apply` or `erase`, another gallery's write), the request
gets `409 {"error": "the library is busy: <holder> ..."}` at once and your
handler is not called. So a handler:

- must not take the library lock itself (it is already held; a second
  `flock` on the lock file from the same process would be refused), and must
  not start a `media-intake` subcommand that takes it;
- should return quickly: Keep and the CLI get 409 (or wait, for the CLI)
  while it runs;
- can set `post_read_only=True` on the view when none of its POSTs ever
  write the library (a search, a preview, writing only to its own files
  outside the library). It is then called without the lock and never gets
  the 409. Only the literal `True` counts.

`get` and `media` never take the lock: reading is never locked.

A minimal plugin is in `tests/test_gallery.py` (`TOY_PLUGIN`, with a
`post_read_only` view too).
