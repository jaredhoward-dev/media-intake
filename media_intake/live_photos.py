#!/usr/bin/env python3
"""iPhone Live Photos: the still (HEIC/HEIF/JPG) and its short MOV, paired so one half is never deleted alone.

  python3 -I media_intake/live_photos.py RECORDS.json   (prints {rel: partner rel} as JSON)

pairs() takes records (dicts; no file is opened):

  rel         the file's path in its batch (its folder and name are read)
  date        naive ISO local time (plan's "date")
  device      device id or None
  content_id  Apple's ContentIdentifier (dates.content_id) or None

A Live Photo's still and MOV carry one Apple ContentIdentifier (exiftool: the still's MakerNotes
ContentIdentifier, called MediaGroupUUID as an XAttr; the MOV's QuickTime Keys ContentIdentifier,
com.apple.quicktime.content.identifier). Pairing:

1. Same ContentIdentifier (case-insensitive): the MOV pairs with every still that has it, and each still
   names the MOV. The MOV names the still in its own folder with its own stem, else the first by rel
   (a HEIC and a JPG export of it share the id).
2. Fallback, for files with no id on either side or only one: same folder, same stem (IMG_1234.HEIC +
   IMG_1234.MOV, case-insensitive), capture times at most GAP apart, and the same device when both
   know theirs. Two different ids never pair.

partners() reads every batch's plan.json for the deletion guard (refusals()): trash and forget refuse to
delete one half of a pair while the other half stays on disk, unless the caller splits it on purpose.
library_groups() reads the same records for the gallery, which shows a pair as one tile (docs/gallery.md).
"""
import datetime, json, os, re, sys

STILL_EXT = {".heic", ".heif", ".jpg", ".jpeg"}
VIDEO_EXT = {".mov"}
GAP = datetime.timedelta(seconds=3)  # the MOV starts ~1.5 s before the still; 3 s leaves room, not more
BATCH_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*$")


def kind(rel):
    ext = os.path.splitext(rel)[1].lower()
    return "still" if ext in STILL_EXT else "video" if ext in VIDEO_EXT else None


def _when(r):
    try:
        return datetime.datetime.fromisoformat(r.get("date") or "")
    except (TypeError, ValueError):
        return None


def _key(rel):
    d, n = os.path.split(rel)
    return d, os.path.splitext(n)[0].casefold()


def pairs(records):
    """{rel: partner rel} for every half of a Live Photo pair in records (see the module doc)."""
    out = {}
    by_id = {}
    for r in records:
        k, cid = kind(r["rel"]), r.get("content_id")
        if k and cid:
            by_id.setdefault(cid.casefold(), {"still": [], "video": []})[k].append(r)
    for g in by_id.values():
        if len(g["video"]) != 1 or not g["still"]:
            continue  # no MOV, or two MOVs with one id (a copy): not a pair we can name for sure
        v = g["video"][0]
        stills = sorted(g["still"], key=lambda s: s["rel"])
        own = [s for s in stills if _key(s["rel"]) == _key(v["rel"])]
        out[v["rel"]] = (own or stills)[0]["rel"]
        for s in stills:
            out[s["rel"]] = v["rel"]
    # Fallback: name and clock, never across two different ids.
    cands = {}
    for r in records:
        k = kind(r["rel"])
        if k and r["rel"] not in out:
            cands.setdefault(_key(r["rel"]), {"still": [], "video": []})[k].append(r)
    for g in cands.values():
        if len(g["still"]) != 1 or len(g["video"]) != 1:
            continue  # IMG_1234.HEIC and IMG_1234.JPG both unpaired: which one is the Live Photo is unknown
        s, v = g["still"][0], g["video"][0]
        a, b = s.get("content_id"), v.get("content_id")
        if a and b and a.casefold() != b.casefold():
            continue
        ts, tv = _when(s), _when(v)
        if ts is None or tv is None or abs(ts - tv) > GAP:
            continue
        if s.get("device") and v.get("device") and s["device"] != v["device"]:
            continue
        out[s["rel"]], out[v["rel"]] = v["rel"], s["rel"]
    return out


# ---------------------------------------------------------------- deletion guard
def _real(p):
    return os.path.realpath(p)


def partners(state):
    """{real path: set of partner paths} for every Live Photo half a batch's plan.json placed: its filed
    place (dst), its review copy (dst) and its library place once released (lib_dst). A broken plan.json is
    skipped (it guards nothing, as it stacks nothing in the gallery)."""
    out = {}
    bdir = os.path.join(state, "batches")
    try:
        names = sorted(os.listdir(bdir))
    except OSError:
        return out
    for b in names:
        if not BATCH_RE.match(b):
            continue
        try:
            with open(os.path.join(bdir, b, "plan.json")) as f:
                plan = json.load(f)
        except (OSError, ValueError):
            continue
        if not isinstance(plan, list):
            continue
        rows = {p["rel"]: p for p in plan if isinstance(p, dict) and isinstance(p.get("rel"), str)}
        for p in rows.values():
            q = rows.get(p.get("live_pair"))
            if not q:
                continue
            mine = [x for x in (p.get("dst"), p.get("lib_dst")) if isinstance(x, str) and x]
            theirs = [x for x in (q.get("dst"), q.get("lib_dst")) if isinstance(x, str) and x]
            for x in mine:
                out.setdefault(_real(x), set()).update(theirs)
            for y in theirs:  # both ways: a MOV whose live_pair names another still still guards this one
                out.setdefault(_real(y), set()).update(mine)
    return out


def library_groups(paths, state):
    """{path: [its partners among paths]} for the gallery: each Live Photo half in paths (a library file) and
    the other halves of its pair that are in paths too, from the same plan.json records as the deletion guard
    (partners(); refile rekeys them, so a pair survives filing and re-filing). A MOV that pairs a HEIC and its
    JPG export makes one group of three. A half alone in paths is in no group. Matched by real path; no file
    is opened."""
    pm = partners(state)
    if not pm:
        return {}
    real = {}
    for p in paths:
        real.setdefault(_real(p), p)
    out, seen = {}, set()
    for rp in real:
        if rp in seen or rp not in pm:
            continue
        comp, todo = set(), [rp]
        while todo:
            x = todo.pop()
            if x not in comp:
                comp.add(x)
                todo.extend(_real(y) for y in pm.get(x, ()))
        seen |= comp
        mem = sorted(real[x] for x in comp if x in real)
        if len(mem) > 1:
            for m in mem:
                out[m] = [y for y in mem if y != m]
    return out


def refusals(files, state):
    """[(file, partner)] for each file whose Live Photo partner exists on disk and is not in files too."""
    pm = partners(state)
    if not pm:
        return []
    chosen = {_real(f) for f in files}
    out = []
    for f in files:
        for y in sorted(pm.get(_real(f), ())):
            if _real(y) not in chosen and _real(y) != _real(f) and os.path.isfile(y) and not os.path.islink(y):
                out.append((f, y))
    return out


def refusal_message(hits, verb, flag=None):
    """One plain message naming each half that would be left behind."""
    lines = [f"not {verb} anything: {len(hits)} of these files are half of an iPhone Live Photo "
             "(a still and its short video):"]
    lines += [f"  {os.path.basename(f)} goes with {y}" for f, y in hits[:20]]
    if len(hits) > 20:
        lines.append(f"  ... and {len(hits) - 20} more")
    lines.append("Select both halves to delete the Live Photo whole"
                 + (f", or pass {flag} to delete only the half you named." if flag else "."))
    return "\n".join(lines)


def main():
    if len(sys.argv) != 2:
        sys.exit("usage: live_photos.py RECORDS.json  (a JSON list of {rel, date, device, content_id})")
    with open(sys.argv[1]) as f:
        print(json.dumps(pairs(json.load(f)), indent=1, sort_keys=True))


if __name__ == "__main__":
    main()
