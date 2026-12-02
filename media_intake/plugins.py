"""Plugin hooks: project-specific steps without forking the core (docs/plugins.md).

A plugin is a Python module named in the config's [plugins] modules list,
importable from [plugins] paths. Every hook is optional:

  after_tag(files)    called by `media-intake tag BATCH` once the sidecars are
                      written. files: [{"path", "project", "event", "date"}] for
                      the batch's filed, unflagged files (date "YYYY-MM-DD").
  gallery_views()     a list of extra gallery tabs, each a dict:
                        {"id": "slug", "title": "Tab label",
                         "script": "JS source defining window.mediaIntakeViews[id] =
                                    {render(el, api)}",
                         "get":  callable(path, query) -> (status, json-able) | None,
                         "post": callable(path, body) -> (status, json-able) | None,
                         "post_read_only": True (optional: post never writes the library),
                         "media": callable(path) -> {"path", "mime"} | None}
                      Its routes live under /plugin/<id>/...; the gallery's own
                      token, Host, Origin and CSRF checks run before any of them.
                      A post runs inside the library lock (409 at once while a job
                      or the CLI holds it) unless the view sets post_read_only.
  after_erase(shas, paths)
  after_trash(shas, paths)
                      called once per erase / forget / to-records --finish /
                      sweep-erased --yes (after_erase) or trash --yes
                      (after_trash), after the deletes, never on a dry run, so a
                      plugin can drop its own records of them. shas: sorted
                      sha256s of the content gone; paths: sorted absolute paths
                      deleted or forgotten. Through notify(): a plugin that
                      raises never stops or undoes the delete.
  promote_target(path, project)
                      asked by `media-intake promote` (the dry run too) when no
                      --into is given: the subfolder of the project folder
                      (relative, no "..") a library file goes to, or None to
                      let the next plugin answer (none: the folder itself).
                      project: the project's config key. A plugin that raises
                      refuses that file.
  after_promote(moves)
                      called once per promote --yes or promote --undo --yes,
                      after the moves, never on a dry run. moves: [(old, new)]
                      absolute paths of the files moved (each sidecar moved
                      with its file). Same failure handling as after_erase.

A plugin runs with your user's rights: list only modules you wrote or read.
"""
import datetime, importlib, os, sys, traceback

import config

_mods = None


def modules():
    global _mods
    if _mods is None:
        cfg = config.get()
        for p in cfg["plugin_paths"]:
            if p not in sys.path:
                sys.path.append(p)  # after the stdlib and the package: a plugin never shadows them
        mods = []
        for name in cfg["plugin_modules"]:
            try:
                mods.append(importlib.import_module(name))
            except ImportError as e:
                raise SystemExit(f"plugin {name}: {e}")
        _mods = mods  # only once every module loaded: a failed load is tried again, never cached half done
    return _mods


def call(hook, *args):
    """Call hook on every plugin that defines it; returns their results in order."""
    return [getattr(m, hook)(*args) for m in modules() if callable(getattr(m, hook, None))]


ERROR_LOG = "plugin-errors.log"  # in the state folder, 0600: notify()'s tracebacks (they may name files)


def notify(hook, shas, paths):
    """after_erase / after_trash: call hook(shas, paths) on every plugin that defines it, after the deletes.
    A plugin that fails to load or raises is skipped: the delete has happened and stays done. Each failure is
    one line on stdout (the module and the error's type, never its message: erase output names no files) and
    its traceback in <state>/plugin-errors.log. Returns the number of plugins that failed."""
    shas, paths = sorted(set(shas)), sorted({os.path.abspath(p) for p in paths})
    return _notify(hook, (shas, paths))


def notify_moves(hook, moves):
    """after_promote: hook([(old, new)]) on every plugin that defines it, after the moves; failures as notify()'s.
    Returns the number of plugins that failed."""
    moves = sorted({(os.path.abspath(o), os.path.abspath(n)) for o, n in moves})
    return _notify(hook, (moves,))


def _notify(hook, args):
    """Call hook(*copies of args) on every plugin that defines it; a failure is logged and counted, never raised."""
    try:
        mods = modules()
    except (Exception, SystemExit) as e:  # noqa: BLE001  (missing, a SyntaxError, a raise at import: the files are gone all the same)
        _log(hook, "(loading plugins)", traceback.format_exc())
        print(f"plugins not told ({hook}): a plugin could not be loaded ({type(e).__name__}); "
              f"see {ERROR_LOG} in the state folder")
        return 1
    failed = 0
    for m in mods:
        f = getattr(m, hook, None)
        if not callable(f):
            continue
        try:
            f(*(list(x) for x in args))
        except (Exception, SystemExit) as e:  # noqa: BLE001  (any plugin bug or exit: logged, counted, never raised into the delete)
            failed += 1
            _log(hook, m.__name__, traceback.format_exc())
            print(f"plugin {m.__name__}.{hook} failed ({type(e).__name__}); its own records may keep these files; "
                  f"see {ERROR_LOG} in the state folder")
    return failed


def _log(hook, name, text):
    state = config.get()["state"]
    try:
        os.makedirs(state, mode=0o700, exist_ok=True)
        fd = os.open(os.path.join(state, ERROR_LOG), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
        with os.fdopen(fd, "a") as f:
            f.write(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {hook} {name}\n{text.rstrip()}\n")
    except OSError:
        pass  # the stdout line still says it failed
