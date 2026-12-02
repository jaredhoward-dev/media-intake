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
        _mods = []
        for name in cfg["plugin_modules"]:
            try:
                _mods.append(importlib.import_module(name))
            except ImportError as e:
                raise SystemExit(f"plugin {name}: {e}")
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
    try:
        mods = modules()
    except SystemExit as e:  # a plugin that no longer imports: the files are gone all the same
        _log(hook, "(loading plugins)", str(e))
        print(f"plugins not told ({hook}): a plugin could not be loaded; see {ERROR_LOG} in the state folder")
        return 1
    failed = 0
    for m in mods:
        f = getattr(m, hook, None)
        if not callable(f):
            continue
        try:
            f(list(shas), list(paths))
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
