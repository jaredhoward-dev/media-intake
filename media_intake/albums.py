#!/usr/bin/env python3
"""Albums: hand-picked collections that cross dates and events (docs/gallery.md, Albums).

An album is an Album|<name> tag in each member's XMP sidecar (XMP-lr:HierarchicalSubject, with the name as its
dc:Subject leaf), the same way events are Event|<slug> and places Place|<name>. There is no album file: the list
of albums is the set of Album| tags on live items, so an album survives a re-index, travels with the sidecars in
a backup, and an item that is trashed, erased or forgotten leaves every album with its sidecar (an album whose
last item went is simply not listed any more). Originals are never written.

The first half is pure functions over tag lists (no I/O, stdlib only); AlbumsMixin is the gallery's App side:
list, add, remove, rename, merge and Share album, each under the library lock, journalled for Undo (UNDO kind
"album": only Album| tags change). It imports no other module of the package, so gallery.py mixes it in without
a cycle and intake.py never needs it.
"""
import collections, re, unicodedata

PREFIX = "Album|"
NAME_MAX = 64 - len(PREFIX)  # the whole tag stays within the gallery's 64-character tag limit
_BAD = re.compile(r"[|\x00-\x1f\x7f]")
SHARE_MAX = 5000  # the most items one gallery action takes (gallery.MAX_TARGETS): a bigger album is shared in parts


def tag_of(name):
    return PREFIX + name


def is_album_tag(t):
    return isinstance(t, str) and t.startswith(PREFIX) and len(t) > len(PREFIX)


def albums_of(tags):
    """The albums one item is in (its Album| tags), in tag order, without repeats."""
    return list(dict.fromkeys(t[len(PREFIX):] for t in tags if is_album_tag(t)))


def look_key(s):
    """Two album names with the same key would look alike: case, width, spacing, and a dash or underscore read as
    a space (the same rule as event display names and people's names)."""
    return " ".join(unicodedata.normalize("NFKC", s).casefold().replace("-", " ").replace("_", " ").split())


def check_name(name, what="album name"):
    """An album name as typed: 1-NAME_MAX visible characters on one line, runs of spaces as one, no "|" (it
    would make a deeper tag), no leading "-" (an exiftool option), no invisible format characters."""
    if not isinstance(name, str):
        raise ValueError(f"the {what} is text")
    name = unicodedata.normalize("NFC", name)
    invisible = any(unicodedata.category(ch) in ("Cc", "Cf", "Co", "Cs") for ch in name)  # newline, tab, zero-width
    name = " ".join(name.split())
    if invisible or not name or len(name) > NAME_MAX or _BAD.search(name) or name.startswith("-") \
            or "@@sep@@" in name:
        raise ValueError(f"an {what} is 1-{NAME_MAX} visible characters on one line, without | and not "
                         "starting with -")
    return name


def find_like(name, existing):
    """The existing album that looks like name (look_key), preferring the exact one; None when none does."""
    if name in existing:
        return name
    k = look_key(name)
    return next((a for a in sorted(existing) if look_key(a) == k), None)


def counts(tag_lists):
    """{album: how many items are in it} over many items' tag lists."""
    c = collections.Counter()
    for tags in tag_lists:
        c.update(albums_of(tags))
    return c


def moves(tags, drop, into):
    """What moving one item out of the albums in drop and into `into` (None: out only) changes in its tags:
    (add, remove). An item in none of drop is left alone (([], [])); one already in `into` only loses drop."""
    have = set(albums_of(tags))
    out = sorted(have & set(drop) - ({into} if into else set()))
    if not (have & set(drop)):
        return [], []
    add = [tag_of(into)] if into and into not in have else []
    return add, [tag_of(a) for a in out]


class AlbumsMixin:
    """The gallery App's albums (needs App's items, lock, writing, targets, tag_block, run_exiftool, refresh,
    snapshots, journal and share)."""

    def album_names(self):
        """(With self.lock held.) Every album some live item is in."""
        return {a for it in self.items if not it["gone"] for a in albums_of(it["tags"])}

    def album_ids(self, names):
        """(With self.lock held.) The live items in any of the albums in names."""
        names = set(names)
        return [i for i, it in enumerate(self.items) if not it["gone"] and names & set(albums_of(it["tags"]))]

    def _album_write(self, ids, plan, kind_msg, album):
        """(Under the library lock and self.lock.) Each item's (add, remove) from plan(it), written as one
        exiftool batch through tag_block, then journalled (undoable). The reply names the album the items are in
        now (album), so the page can show it under the name the server settled on."""
        before = self.snapshots(ids)
        blocks = []
        for i in ids:
            add, remove = plan(self.items[i]["tags"])
            if add or remove:
                blocks.append(self.tag_block(self.items[i], add=add, remove=remove))
        self.run_exiftool(blocks)
        self.refresh(ids)
        out = self.journal("album", before, kind_msg(len(blocks)))
        return dict(out, album=album) if isinstance(out, dict) else dict(result=out, album=album)

    @staticmethod
    def _album_arg(name, what="album"):
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"which {what}?")
        return " ".join(unicodedata.normalize("NFC", name).split())

    def album_add(self, ids, name):
        """Add the selection to an album, new or existing. A name that looks like an existing album (case or
        spacing aside) joins that album rather than making a second one that looks the same."""
        name = check_name(name)
        with self.writing("add to album"), self.lock:
            ids = self.targets(ids)
            name = find_like(name, self.album_names()) or name
            return self._album_write(ids, lambda tags: ([tag_of(name)], []) if name not in albums_of(tags)
                                     else ([], []), lambda n: f"added {n} to the album {name!r}", name)

    def album_remove(self, ids, name):
        """Take the selection out of one album. The files and every other tag stay."""
        name = self._album_arg(name)
        with self.writing("remove from album"), self.lock:
            ids = self.targets(ids)
            if name not in self.album_names():
                raise ValueError("no such album")
            return self._album_write(ids, lambda tags: moves(tags, {name}, None),
                                     lambda n: f"took {n} out of the album {name!r}", name)

    def rename_album(self, old, new):
        """Rename an album in every sidecar that has it (Album|old -> Album|new). The new name must not look like
        another album (joining one that exists is a merge); a change of case or spacing of its own name is fine."""
        old = self._album_arg(old)
        new = check_name(new, "new name")
        if new == old:
            raise ValueError("that is already its name")
        with self.writing("rename album"), self.lock:
            names = self.album_names()
            if old not in names:
                raise ValueError("no such album")
            other = find_like(new, names - {old})
            if other:
                raise ValueError(f"another album already looks like that ({other!r}): use Merge to join the two")
            return self._album_write(self.album_ids({old}), lambda tags: moves(tags, {old}, new),
                                     lambda n: f"renamed the album {old!r} to {new!r}: {n} sidecars", new)

    def merge_albums(self, sources, into):
        """Merge albums into an existing one: every item of each source album moves into `into`."""
        if isinstance(sources, str):
            sources = [sources]
        if not isinstance(sources, list) or not sources or len(sources) > 200:
            raise ValueError("which albums?")
        sources = {self._album_arg(s) for s in sources}
        into = self._album_arg(into, "album to merge into")
        with self.writing("merge albums"), self.lock:
            names = self.album_names()
            into = find_like(into, names) or into
            if into in sources:
                raise ValueError("an album can't be merged into itself")
            if into not in names or not sources <= names:
                raise ValueError("no such album")
            what = ", ".join(sorted(map(repr, sources)))
            return self._album_write(self.album_ids(sources), lambda tags: moves(tags, sources, into),
                                     lambda n: f"merged {what} into {into!r}: {n} sidecars", into)

    def share_album(self, name):
        """Share album: share-safe copies (all metadata and GPS stripped) of every live item in the album, into
        one new folder, through the same job as Share on a selection."""
        name = self._album_arg(name)
        with self.lock:
            if name not in self.album_names():
                raise ValueError("no such album")
            ids = self.album_ids({name})
        if len(ids) > SHARE_MAX:
            raise ValueError(f"the album has {len(ids)} items, more than one Share takes ({SHARE_MAX}); "
                             "select them in parts and use Share")
        out = self.share(ids)
        return dict(out, result=f"album {name!r}: {out.get('result', '')}", album=name, ids=ids)
