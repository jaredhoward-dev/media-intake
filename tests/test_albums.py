#!/usr/bin/env python3
"""Albums (albums.py, the gallery's Albums): Album|<name> sidecar tags, list, add, remove, rename, merge and
Share album (docs/gallery.md, "Albums").

  python3 -I -m unittest discover -s tests -p test_albums.py

Synthetic only, in a throwaway folder. The pure functions run as they are. The gallery side runs gallery.App in
process with exiftool swapped for a fake that applies each block's HierarchicalSubject edits to the item's tag
list (and the library lock for a no-op), so every rule is checked without exiftool. One end-to-end test drives a
real gallery server over HTTP on generated images and needs exiftool (skipped without it).
"""
import contextlib, os, shutil, sys, tempfile, unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config; puts media_intake/ on sys.path)
import albums  # noqa: E402

support.check_hermetic()
HAVE_EXIFTOOL = shutil.which("exiftool") is not None


class NamesTest(unittest.TestCase):
    def test_check_name(self):
        self.assertEqual(albums.check_name("  Summer   at the  coast "), "Summer at the coast")
        self.assertEqual(albums.check_name("x" * albums.NAME_MAX), "x" * albums.NAME_MAX)
        for bad in ("", "   ", "a|b", "-o", "x" * (albums.NAME_MAX + 1), "a​b", "a\nb", "a@@sep@@b", None, 3):
            with self.assertRaises(ValueError, msg=repr(bad)):
                albums.check_name(bad)
        self.assertLessEqual(len(albums.tag_of("x" * albums.NAME_MAX)), 64)

    def test_albums_of_and_counts(self):
        tags = ["Event|hike", "Album|Best of", "Album|Card", "Album|Best of", "Album|", "Owner|keep"]
        self.assertEqual(albums.albums_of(tags), ["Best of", "Card"])
        self.assertEqual(dict(albums.counts([tags, ["Album|Card"], []])), {"Best of": 1, "Card": 2})

    def test_find_like(self):
        have = {"Summer trip", "card"}
        self.assertEqual(albums.find_like("Summer trip", have), "Summer trip")
        self.assertEqual(albums.find_like("summer-trip", have), "Summer trip")
        self.assertEqual(albums.find_like("SUMMER_TRIP", have), "Summer trip")
        self.assertIsNone(albums.find_like("winter", have))

    def test_moves(self):
        self.assertEqual(albums.moves(["Album|a", "Event|x"], {"a"}, "b"), (["Album|b"], ["Album|a"]))
        self.assertEqual(albums.moves(["Album|a", "Album|b"], {"a"}, "b"), ([], ["Album|a"]))  # already in b
        self.assertEqual(albums.moves(["Album|c"], {"a"}, "b"), ([], []))  # not in a: left alone
        self.assertEqual(albums.moves(["Album|a", "Album|c"], {"a"}, None), ([], ["Album|a"]))


class AppTest(unittest.TestCase):
    """The gallery's album actions on in-memory items; the fake exiftool applies each block to the tags."""

    def setUp(self):
        import gallery
        self.g = gallery
        self.tmp = tempfile.mkdtemp(prefix="albums-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.items = [self.item(n, t) for n, t in (
            ("a", ["Event|hike", "Album|Best of"]), ("b", ["Event|beach", "Album|Best of", "Album|Card"]),
            ("c", ["Owner|keep"]), ("d", ["Album|Card"]), ("e", ["Album|Old"]))]
        self.app = gallery.App(self.items)
        self.app.writing = lambda what: contextlib.nullcontext()
        self.app.refresh = lambda ids: None
        self.blocks = []
        self.app.run_exiftool = self.fake_exiftool

    def item(self, name, tags):
        p = os.path.join(self.tmp, name + ".jpg")
        open(p, "wb").close()
        return dict(path=p, tags=list(tags), tagslist=[], xevent="", gone=False)

    def fake_exiftool(self, blocks):
        by_x = {it["path"] + ".xmp": it for it in self.items}
        for b in blocks:
            self.blocks.append(b)
            it = by_x[b[-1]]
            for a in b:
                if a.startswith("-XMP-lr:HierarchicalSubject-="):
                    t = a.split("=", 1)[1]
                    it["tags"] = [x for x in it["tags"] if x != t]
                elif a.startswith("-XMP-lr:HierarchicalSubject+="):
                    it["tags"].append(a.split("=", 1)[1])

    def tags(self, i):
        return self.items[i]["tags"]

    def test_album_is_a_tool_namespace(self):
        self.assertFalse(self.g.owner_tag("Album|Card"))
        with self.assertRaises(ValueError):
            self.app.tag([0], "Album|Card", "add")
        self.assertIn('"album|"', self.g.PAGE)  # the page's own check refuses it too
        self.assertEqual(albums.SHARE_MAX, self.g.MAX_TARGETS)

    def test_list_and_ids_skip_gone_items(self):
        self.assertEqual(self.app.album_names(), {"Best of", "Card", "Old"})
        self.items[4]["gone"] = True  # trashed, erased or forgotten: its album goes with it
        self.assertEqual(self.app.album_names(), {"Best of", "Card"})
        self.items[3]["gone"] = True
        self.assertEqual(self.app.album_ids({"Card"}), [1])

    def test_matches_filters_by_album(self):
        self.assertEqual([i for i, it in enumerate(self.items) if self.app.matches(it, {"album": "Card"})], [1, 3])
        self.items[3]["gone"] = True
        self.assertEqual([i for i, it in enumerate(self.items) if self.app.matches(it, {"album": "Card"})], [1])

    def test_add_new_and_look_alike(self):
        out = self.app.album_add([2], "  New   one ")
        self.assertEqual(out["album"], "New one")
        self.assertIn("Album|New one", self.tags(2))
        self.assertIn("Owner|keep", self.tags(2))
        out = self.app.album_add([0, 2, 3], "best-OF")  # looks like Best of: joins it, writes only the new ones
        self.assertEqual(out["album"], "Best of")
        self.assertIn("added 2", out["result"])
        self.assertEqual(self.tags(0).count("Album|Best of"), 1)
        self.assertIn("Album|Best of", self.tags(3))
        self.assertNotIn("best-OF", self.app.album_names())
        for bad in ("", "a|b", "-x"):
            with self.assertRaises(ValueError):
                self.app.album_add([0], bad)

    def test_remove_only_that_album(self):
        out = self.app.album_remove([1], "Card")
        self.assertEqual(self.tags(1), ["Event|beach", "Album|Best of"])
        self.assertIn("took 1", out["result"])
        with self.assertRaises(ValueError):
            self.app.album_remove([1], "Nope")
        n = len(self.blocks)
        self.app.album_remove([2], "Best of")  # not in it: nothing written
        self.assertEqual(len(self.blocks), n)

    def test_rename(self):
        for old, new in (("Card", "best of"), ("Nope", "X"), ("Card", "Card"), ("Card", "a|b"), (None, "X")):
            with self.assertRaises(ValueError, msg=(old, new)):
                self.app.rename_album(old, new)
        self.assertEqual(self.blocks, [])  # a refusal writes nothing
        out = self.app.rename_album("Card", "Birthday card")
        self.assertEqual(out["album"], "Birthday card")
        self.assertIn("Album|Birthday card", self.tags(1))
        self.assertNotIn("Album|Card", self.tags(1) + self.tags(3))
        self.assertIn("Event|beach", self.tags(1))
        self.app.rename_album("Birthday card", "birthday card")  # its own name, another case: allowed
        self.assertIn("Album|birthday card", self.tags(3))

    def test_merge(self):
        for src, into in ((["Card"], "Card"), (["Card"], "Nope"), (["Nope"], "Card"), ([], "Card"), ("Card", None)):
            with self.assertRaises(ValueError, msg=(src, into)):
                self.app.merge_albums(src, into)
        out = self.app.merge_albums(["Card", "Old"], "best of")  # into by a look-alike name
        self.assertEqual(out["album"], "Best of")
        self.assertEqual(self.app.album_names(), {"Best of"})
        self.assertEqual(self.tags(1).count("Album|Best of"), 1)  # was in both: written once
        self.assertEqual(sorted(self.app.album_ids({"Best of"})), [0, 1, 3, 4])

    def test_share_album_uses_the_share_job(self):
        got = []
        self.app.share = lambda ids: got.append(ids) or dict(result="making 2", dest="~/x", job="j1")
        out = self.app.share_album("Card")
        self.assertEqual(got, [[1, 3]])
        self.assertEqual((out["job"], out["album"], out["ids"]), ("j1", "Card", [1, 3]))
        with self.assertRaises(ValueError):
            self.app.share_album("Nope")
        with mock.patch.object(albums, "SHARE_MAX", 1), self.assertRaises(ValueError):
            self.app.share_album("Card")

    def test_undo_scope_is_album_tags_only(self):
        old = dict(tags=frozenset({"Album|Card"}), subject=frozenset({"Card"}), orient=None, xevent="", rating=None)
        new = dict(old, tags=frozenset({"Album|New"}), subject=frozenset({"New"}))
        b = self.g.App.undo_block("album", old, new, "x.xmp")
        self.assertIn("-XMP-lr:HierarchicalSubject+=Album|Card", b)
        self.assertIn("-XMP-lr:HierarchicalSubject-=Album|New", b)
        with self.assertRaises(ValueError):
            self.g.App.undo_block("album", old, dict(new, tags=frozenset({"Owner|keep"})), "x.xmp")


@unittest.skipUnless(HAVE_EXIFTOOL, "needs exiftool")
class EndToEndTest(unittest.TestCase):
    """A real gallery server on generated images: the API writes Album| tags into the sidecars (never the
    originals), the sidebar facet and ?album= filter follow, and Share album makes share-safe copies."""

    def setUp(self):
        import test_gallery as tg
        self.tg = tg
        self.tmp = tempfile.mkdtemp(prefix="albums-e2e-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        home = os.path.join(self.tmp, "home")
        state = os.path.join(home, ".local/share/media-intake")
        lib = os.path.join(home, "Pictures/library")
        os.makedirs(state)
        foot = os.path.join(home, "Videos/demo-footage")
        self.env = dict(os.environ, HOME=home, MEDIA_INTAKE_STATE=state, PHOTO_LIBRARY=lib,
                        PERSONAL_FOOTAGE=os.path.join(home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=support.write_config(foot))
        self.env.pop("MEDIA_REVIEW_INTAKE", None)
        self.share = os.path.join(self.tmp, "share-out")
        self.p = {n: os.path.join(lib, f"2026/2026-{m}/{n}.jpg") for n, m in (("a", "10"), ("b", "11"), ("c", "11"))}
        for i, p in enumerate(self.p.values()):
            tg.img(p, (40 * i, 90, 160))
        tg.write_tags(self.p["a"], ["Event|hike"])
        self.sums = {p: tg.sha(p) for p in self.p.values()}

    def test_album_round_trip(self):
        tg = self.tg
        s = tg.Server(self.env, "--share-out", self.share)
        self.addCleanup(s.stop)
        ids = {i["n"]: i["id"] for i in s.get("/api/list?limit=500")["items"]}
        code, j = s.post("/api/album/add", {"ids": [ids["a.jpg"], ids["c.jpg"]], "album": "Best of"})
        self.assertEqual(code, 200, j)
        self.assertIn("undo", j)
        self.assertIn("Album|Best of", tg.tags_of(self.p["a"])[0])
        self.assertIn("Event|hike", tg.tags_of(self.p["a"])[0])
        self.assertEqual(dict(map(tuple, s.get("/api/facets")["facets"]["album"])), {"Best of": 2})
        self.assertEqual(sorted(i["n"] for i in s.get("/api/list?album=Best+of&limit=500")["items"]), ["a.jpg", "c.jpg"])
        self.assertEqual(s.post("/api/tag", {"ids": [ids["b.jpg"]], "tag": "Album|x", "op": "add"})[0], 400)
        code, j = s.post("/api/album/rename", {"from": "Best of", "to": "Trip"})
        self.assertEqual((code, j.get("album")), (200, "Trip"), j)
        self.assertNotIn("Album|Best of", tg.tags_of(self.p["c"])[0])
        s.post("/api/album/add", {"ids": [ids["b.jpg"]], "album": "Card"})
        code, j = s.post("/api/album/merge", {"from": ["Card"], "into": "Trip"})
        self.assertEqual(code, 200, j)
        code, j = s.post("/api/album/remove", {"ids": [ids["a.jpg"]], "album": "Trip"})
        self.assertEqual(code, 200, j)
        self.assertEqual(tg.tags_of(self.p["a"])[0], ["Event|hike"])
        code, j = s.post("/api/album/share", {"album": "Trip"})
        self.assertEqual(code, 200, j)
        job = tg.until(lambda: (lambda x: x if x["done"] else None)(s.get("/api/job")), "the Share album job")
        self.assertTrue(job["ok"], job)
        out = [os.path.join(dp, f) for dp, _, fs in os.walk(self.share) for f in fs]
        self.assertEqual(sorted(os.path.basename(f) for f in out), ["b.jpg", "c.jpg"])
        self.assertEqual({p: tg.sha(p) for p in self.p.values()}, self.sums)  # originals never written


if __name__ == "__main__":
    unittest.main()
