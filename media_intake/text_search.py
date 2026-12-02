#!/usr/bin/env python3
"""Search the text in photos and the local captions: what `media-intake search --text` and the gallery's
"Text in photos" search both run (docs/search.md, "Text in photos" and "Local captions").

find(query) lists library files (<state>/index.json, on disk now) whose kept photo text (ocr_index.py) or
local caption (captions.py, in the sidecar) holds every word of the query, as [(score, path)], best first;
the score is how often the words appear in both. Content flagged, quarantined, erased or trashed
(ocr_index.refused_shas) never appears, whether it matched by its text or by its caption.
Read-only: the text index is opened read-only and nothing is written. Stdlib only, so the gallery calls it in
its own process (no venv, no model).
"""
import json, os, sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.append(HERE)
import captions  # noqa: E402  (search: captions in sidecars; stdlib only at import)
import ocr_index  # noqa: E402  (words, search, refused_shas: stdlib only)

Unreadable = ocr_index.sqlite3.DatabaseError  # the text index can't be read: callers say so


def library(state):
    """{path: entry} of the library index (index.json); {} when there is none yet."""
    try:
        with open(os.path.join(state, "index.json")) as f:
            lib = json.load(f) or {}
    except (FileNotFoundError, ValueError):
        return {}
    return lib if isinstance(lib, dict) else {}


def find(query, state=None, keep=None):
    """[(score, path)] of library files whose photo text or caption holds every word of query, best first
    (ties by path). keep(path) -> bool narrows the files further (search --text's --photos/--videos).
    Raises Unreadable when the text index can't be read."""
    state = state or ocr_index.state_dir()
    if not ocr_index.words(query):
        return []
    hits = ocr_index.search(query, state)
    lib = library(state)
    refused = ocr_index.refused_shas(state)
    cap = captions.search(query, list(lib))  # read-only: sidecars of library files
    out = []
    for p, e in lib.items():
        s = e.get("sha") if isinstance(e, dict) else None
        if (s not in hits and p not in cap) or s in refused or not os.path.isfile(p):
            continue
        if keep is not None and not keep(p):
            continue
        out.append((float(hits.get(s, 0) + cap.get(p, 0)), p))
    out.sort(key=lambda x: (-x[0], x[1]))
    return out
