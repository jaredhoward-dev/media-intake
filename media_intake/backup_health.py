#!/usr/bin/env python3
"""Backup health: when `backup` last ran, to which drive, and how many library files are not on it yet.

Read-only. It reads the records `backup` keeps on the laptop (<state>/backup/<drive id>.json, docs/backup.md)
and lists the library the way `backup` does (backup.walk_library: names and sizes, no hashing). It never
writes anything, never mounts, probes or reads a drive (no findmnt): "not on it yet" comes from the records
alone, so a file copied by hand or a copy gone bad on the drive is not seen here (`backup --verify` sees it).

  python3 media_intake/backup_health.py      the summary as JSON (the gallery's /api/backup)

Per drive record:
  on        library files the record lists and that still look as recorded (size and modification time)
  changed   recorded, but the library file's size or time differs now (the next run compares or copies it)
  missing   library files the record does not list (new since, skipped with --skip, failed or differed)
  todo      changed + missing: what the next `backup` run to that drive would at most copy
A record that can't be read (not JSON, another version) is listed under "unreadable" with why; nothing
here raises for it. Output is counts and paths of the records and mounts only, never file contents.
"""
import datetime, json, os, shlex, stat, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import backup  # noqa: E402
import config  # noqa: E402

PLACEHOLDER = "/run/media/$USER/<label>"


def command(mount=None):
    """The command to copy what is missing: the recorded mount when known, else the placeholder."""
    return f"media-intake backup {shlex.quote(mount) if mount else PLACEHOLDER}"


def _when(rec, path):
    """(ISO UTC time, whether the record said so): records from before `ran` was kept use the file's time."""
    ran = rec.get("ran")
    if isinstance(ran, str):
        try:
            datetime.datetime.fromisoformat(ran.replace("Z", "+00:00"))
            return ran, True
        except ValueError:
            pass
    t = datetime.datetime.fromtimestamp(os.stat(path).st_mtime, datetime.timezone.utc).replace(microsecond=0)
    return t.isoformat().replace("+00:00", "Z"), False


def _library(cfg):
    """{destination relative path: (size, mtime_ns)} of every file `backup` would copy."""
    out = {}
    for src, rel in backup.walk_library(cfg):
        try:
            st = os.lstat(src)
        except OSError:
            continue
        if stat.S_ISREG(st.st_mode):
            out[rel] = [st.st_size, st.st_mtime_ns]
    return out


def summary(cfg=None, now=None):
    """dict(drives=[...] newest run first, unreadable=[{record, why}], library=N, last=drives[0] or None,
    command=the command for the last drive (or the placeholder), checked=epoch seconds)."""
    cfg = cfg or config.get()
    now = time.time() if now is None else now
    bdir = os.path.join(cfg["state"], "backup")
    try:
        names = sorted(n for n in os.listdir(bdir) if n.endswith(".json") and not n.startswith("."))
    except FileNotFoundError:
        names = []
    except OSError as e:
        return dict(drives=[], unreadable=[dict(record=bdir, why=e.strerror or str(e))], library=None,
                    last=None, command=command(), checked=now)
    drives, unreadable, lib = [], [], _library(cfg)
    for n in names:
        p = os.path.join(bdir, n)
        try:
            with open(p, encoding="utf-8") as f:
                rec = json.load(f)
        except (OSError, ValueError) as e:
            unreadable.append(dict(record=n, why="not JSON" if isinstance(e, ValueError)
                                   else e.strerror or type(e).__name__))
            continue
        if not isinstance(rec, dict) or rec.get("version") != backup.MANIFEST_VERSION \
                or not isinstance(rec.get("files"), dict):
            unreadable.append(dict(record=n, why="not a backup record of this version"))
            continue
        files = rec["files"]
        on = changed = 0
        for rel, cur in lib.items():
            e = files.get(rel)
            if not isinstance(e, dict):
                continue
            if e.get("src") == cur:
                on += 1
            else:
                changed += 1
        try:
            ran, exact = _when(rec, p)
        except OSError as e:
            unreadable.append(dict(record=n, why=e.strerror or type(e).__name__))
            continue
        mount = rec.get("mount") if isinstance(rec.get("mount"), str) and rec.get("mount") else None
        age = now - datetime.datetime.fromisoformat(ran.replace("Z", "+00:00")).timestamp()
        missing = len(lib) - on - changed
        drives.append(dict(id=n[:-5], ran=ran, ran_exact=exact, age_days=max(0, int(age // 86400)),
                           mount=mount, label=os.path.basename(mount.rstrip("/")) if mount else None,
                           on=on, changed=changed, missing=missing, todo=changed + missing,
                           command=command(mount)))
    drives.sort(key=lambda d: d["ran"], reverse=True)
    last = drives[0] if drives else None
    return dict(drives=drives, unreadable=unreadable, library=len(lib), last=last,
                command=last["command"] if last else command(), checked=now)


def main(argv=None):
    json.dump(summary(), sys.stdout, indent=1)
    print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
