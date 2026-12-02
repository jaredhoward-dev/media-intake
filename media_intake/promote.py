#!/usr/bin/env python3
"""Promote library files into a project folder: move each, with its .xmp sidecar, into a configured project.

  media-intake promote FILE... --to KEY [--into SUB]   a dry run: each file's old and new place
  media-intake promote FILE... --to KEY --yes          move them
  media-intake promote --undo [ID] [--yes]             put one earlier promote back (a dry run until --yes)

KEY is a project in the config ([projects.KEY]); any other name is refused. Each file goes to
<project folder>/<SUB>/<its name>: SUB is --into, else what a plugin's promote_target(path, KEY) says, else
none (the project folder itself). SUB is relative and stays inside the project folder. The move is refile's
(refile.move_pair): a rename on the same filesystem, a hard link then an unlink so nothing at the destination is
replaced, a taken name gets the next free <stem>_<n>; a destination on another drive is refused, never copied
and deleted. The file's bytes are never read or written. Every record naming the old path is rekeyed
(refile.records) and each run is logged in refiles.json with kind "promote", so `promote --undo` puts it back
and erase, forget, trash and sweep-erased drop it as they do a refile. After the moves (never on a dry run) every
plugin's after_promote([(old, new)]) is called through plugins.notify_moves. Runs under the library lock
(intake.LOCKED). Output is paths and counts. docs/intake.md, "Promoting files into a project folder".
"""
import datetime, os, secrets, sys, traceback

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)
import intake  # noqa: E402
import datecheck  # noqa: E402
import label  # noqa: E402
import refile  # noqa: E402

KIND = "promote"


def subfolder(sub):
    """sub as a clean relative path inside a project folder, or None when it would leave it (absolute, ..)."""
    if not isinstance(sub, str):
        return None
    if sub in ("", "."):
        return ""
    norm = os.path.normpath(sub)
    if os.path.isabs(sub) or norm == ".." or norm.startswith(".." + os.sep) or "\0" in sub:
        return None
    return norm


def plugin_target(path, key):
    """(subfolder, refusal): the first plugin's promote_target answer that is not None."""
    import plugins
    for m in plugins.modules():
        f = getattr(m, "promote_target", None)
        if not callable(f):
            continue
        try:
            sub = f(path, key)
        except (Exception, SystemExit) as e:  # noqa: BLE001  a plugin bug refuses that file, never the run
            plugins._log("promote_target", m.__name__, traceback.format_exc())
            return None, (f"plugin {m.__name__}.promote_target failed ({type(e).__name__}); "
                          f"see {plugins.ERROR_LOG} in the state folder")
        if sub is None:
            continue
        clean = subfolder(sub)
        if clean is None:
            return None, f"plugin {m.__name__}.promote_target gave a folder outside the project folder"
        return clean, ""
    return "", ""


def plan(files, key, into=None, state=None):
    """(moves [dict(src, dst, wanted)], refused {path: why}). Writes nothing. Exits on an unknown project or a
    bad --into (nothing to plan)."""
    state = state or intake.STATE
    if key not in intake.PROJECTS:
        sys.exit(f"promote: no project {key!r} in the config (known: {', '.join(sorted(intake.PROJECTS)) or 'none'})")
    folder = os.path.abspath(intake.PROJECTS[key]["folder"])
    if into is not None and subfolder(into) is None:
        sys.exit(f"promote: --into {into!r}: a folder inside the project folder (relative, no '..')")
    paths, refused, seen = [], {}, set()
    for f in files:
        p = os.path.abspath(f)
        if p in seen:
            continue
        seen.add(p)
        if os.path.islink(p) or not os.path.isfile(p):
            refused[p] = "not a file (a symlink, a folder or gone)"
        elif p.lower().endswith(".xmp"):
            refused[p] = "a sidecar: give its photo or video (the sidecar moves with it)"
        elif not datecheck.in_library(p):
            refused[p] = "not in the library, videos or a project folder"
        else:
            paths.append(p)
    for p in label.refused(paths, state):
        refused[p] = "quarantined, staged or flagged by scan (never touched)"
    moves, taken = [], set()
    for p in paths:
        if p in refused:
            continue
        sub, why = (subfolder(into), "") if into is not None else plugin_target(p, key)
        if why:
            refused[p] = why
            continue
        dest = os.path.join(folder, sub) if sub else folder
        if not datecheck.under(dest, folder) or (os.path.lexists(dest) and not os.path.isdir(dest)):
            refused[p] = "its destination is not a folder inside the project folder"
            continue
        dst = os.path.join(dest, os.path.basename(p))
        if dst == p:
            refused[p] = "already there"
            continue
        if refile._dev_of(dst) != os.stat(p).st_dev:
            refused[p] = "the project folder is on another drive (a move would be a copy): refused"
            continue
        final = refile.free(dst, taken)
        taken.add(final)
        moves.append(dict(src=p, dst=final, wanted=dst))
    return moves, refused


def _told(done):
    import plugins
    if plugins.notify_moves("after_promote", done):
        print("(a plugin failed after the moves; the files are moved all the same)")


def cmd_promote(a):
    state = intake.STATE
    if a.undo is not None:
        if a.files or a.to or a.into is not None:
            sys.exit("promote --undo takes no files, --to or --into")
        return refile.cmd_undo(a, state, kind=KIND, after=_told)
    if not a.files or not a.to:
        sys.exit("promote: give the files and --to PROJECT (a [projects.PROJECT] key in the config)")
    moves, refused = plan(a.files, a.to, a.into, state)
    print(f"promote: {intake.plural(len(moves), 'file')} to move into project {a.to}"
          + ("" if a.yes else " (dry run: nothing moved)") + ":")
    for mv in moves:
        note = "  (the name was taken: a free one)" if mv["dst"] != mv["wanted"] else ""
        print(f"  {intake.shown_path(mv['src'])} -> {intake.shown_path(mv['dst'])}{note}")
    for p, why in sorted(refused.items()):
        print(f"  refused {intake.shown_path(p)}: {why}")
    if not moves:
        if refused:
            sys.exit(1)
        return
    if not a.yes:
        print("Run again with --yes to move them, each with its .xmp sidecar (promote --undo puts them back).")
        return
    done, failed, recs = refile.run_moves([(mv["src"], mv["dst"]) for mv in moves])
    for src, why in failed.items():
        print(f"  not moved {intake.shown_path(src)}: {why}")
    if not done:
        sys.exit("promote: nothing was moved")
    pid = secrets.token_hex(4)
    log = refile.load_log(state)
    log["refiles"].append(dict(id=pid, kind=KIND, project=a.to, at=datecheck.iso(datetime.datetime.now()),
                               undone=None, moves=[{"from": s, "to": d} for s, d in done]))
    intake.private_dir(state)
    datecheck.save_private(refile.log_path(state), log)
    print(f"moved {intake.plural(len(done), 'file')} (promote {pid}); records rekeyed:")
    refile._print_records(recs)
    print(f"Undo: media-intake promote --undo {pid} --yes. To give them the project's tag now: "
          "media-intake tag-files on their new paths. The backup drive keeps its copy under the old path; "
          "the next backup copies each file to its new one.")
    _told(done)
    if failed:
        sys.exit(1)
