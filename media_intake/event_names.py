#!/usr/bin/env python3
"""The gallery's display names for events: <state>/event-names.json (0600), one table per library, keyed by
a hash of the library's folders (docs/gallery.md, Events). Stdlib only, and imports no other module of the
package, so the gallery (which names events) and intake.py (whose commands can take an event's last file)
share one store without intake importing gallery."""
import hashlib, json, os, threading

EVENT_NAMES = "event-names.json"  # {"version": 1, "libraries": {<library key>: {<event>: <display name>}}}


def write_private_bytes(p, data):
    tmp = f"{p}.{os.getpid()}.{threading.get_ident()}.tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.chmod(tmp, 0o600)
    os.replace(tmp, p)


def library_key(roots):
    """Which library a display name belongs to: a hash of its folders (the library, videos, project folders),
    so two configs sharing one state folder keep their names apart. Never a path in the file."""
    rs = sorted({os.path.realpath(r) for r in roots})
    return hashlib.sha256("\0".join(rs).encode()).hexdigest()[:16]


def read_event_names(state):
    """The whole file: {library key: {event: display name}}. Missing: {}. Unreadable: None (then never
    overwritten: a write refuses, so another library's names aren't lost)."""
    p = os.path.join(state, EVENT_NAMES)
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        return None
    libs = d.get("libraries") if isinstance(d, dict) else None
    if not isinstance(libs, dict):
        return None
    return {k: {e: n for e, n in v.items() if isinstance(e, str) and isinstance(n, str)}
            for k, v in libs.items() if isinstance(k, str) and isinstance(v, dict)}


def _write(state, libs):
    os.makedirs(state, mode=0o700, exist_ok=True)
    write_private_bytes(os.path.join(state, EVENT_NAMES),
                        json.dumps({"version": 1, "libraries": libs}, ensure_ascii=False, indent=1).encode())


def save_event_names(names, state, roots):
    """Write this library's display names (0600, atomically: a temp file then rename), leaving every other
    library's as they are."""
    libs = read_event_names(state)
    if libs is None:
        raise RuntimeError(f"{EVENT_NAMES} in the state folder is unreadable; fix or remove it, then try again")
    key = library_key(roots)
    if names:
        libs[key] = dict(sorted(names.items()))
    else:
        libs.pop(key, None)
    _write(state, libs)


def prune_event_names(live, state, roots):
    """Drop this library's display names for events not in live (no file of the library is in them any more), so
    a name you typed never outlives its event, and an event made again later (apply, tag-files, Set event) starts
    with its default name. Returns the events dropped. An unreadable file is left alone (nothing is written)."""
    libs = read_event_names(state)
    if not libs:
        return set()
    key = library_key(roots)
    mine = libs.get(key) or {}
    stale = {e for e in mine if e not in live}
    if stale:
        names = {e: n for e, n in mine.items() if e not in stale}
        if names:
            libs[key] = names
        else:
            libs.pop(key)
        _write(state, libs)
    return stale
