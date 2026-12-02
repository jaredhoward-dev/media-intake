#!/usr/bin/env python3
"""The gallery's People & Pets sidebar (/api/facets "rec") with one name in two spellings ("Rex" and "rex").

  python3 -I -m unittest discover -s tests -p test_gallery_facets_case.py

Older stores can hold one name in spellings that differ only in case, width, spacing or a dash (recog.name_key).
The sidebar lists them as one entry, as the Named view does (gallery.named_heads): the spelling most clusters
carry, a capital first on a tie, with the counts together and the other spellings in the kind's "alias". A click
(?who=) shows the files of every spelling. RecFacetTest runs on a hand-made store with the stdlib only; the
HTTP test needs numpy and Pillow (tests/test_recog.py's mock detector) and exiftool, as test_gallery_people.py.
"""
import os, shutil, sqlite3, sys, tempfile, unittest, urllib.parse
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config)

support.check_hermetic()
import gallery  # noqa: E402
import recog  # noqa: E402


class WhoKeyTest(unittest.TestCase):
    def test_spellings_share_a_key(self):
        self.assertEqual(gallery.who_key("Pets|Rex"), gallery.who_key("Pets|rex"))
        self.assertEqual(gallery.who_key("People|Mary-Jo"), gallery.who_key("People|mary  jo"))
        self.assertNotEqual(gallery.who_key("People|Rex"), gallery.who_key("Pets|Rex"), "the kind stays apart")
        self.assertNotEqual(gallery.who_key("Pets|Rex"), gallery.who_key("Pets|Rexy"))


class RecFacetTest(unittest.TestCase):
    """Rec.facet over an in-memory store: one entry per name_key, counts summed, the shown spelling as named_heads."""

    def setUp(self):
        self.c = sqlite3.connect(":memory:")
        self.c.row_factory = sqlite3.Row
        self.c.executescript(recog.SCHEMA)
        self.rec = gallery.Rec()
        p = mock.patch.object(gallery.Rec, "conn", lambda s: self.c)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.c.close)

    def add(self, kind, cluster, name, how="cluster", n=1):
        for _ in range(n):
            self.c.execute("INSERT INTO detections(kind, cluster, name, how) VALUES (?, ?, ?, ?)",
                           (kind, cluster, name, how))

    def names(self, kind, tagged):
        k = next(x for x in self.rec.facet(tagged)["kinds"] if x["kind"] == kind)
        return k["names"], k["alias"]

    def test_tie_shows_the_capital_and_sums(self):
        self.add("pet", 1, "Rex", n=2)
        self.add("pet", 2, "rex")
        self.add("pet", 2, "rex", how="confirmed")
        self.add("pet", None, "rex", how="suggested", n=3)
        self.add("pet", None, "REX", how="suggested")  # a suggestion-only spelling: counted, never shown
        self.add("pet", 3, "Bo")
        tagged = {gallery.who_key("Pets|Rex"): 5, gallery.who_key("Pets|Bo"): 1}
        names, alias = self.names("pet", tagged)
        self.assertEqual(names, [["Rex", 5, 2, 4], ["Bo", 1, 1, 0]], "name, files tagged, clusters, suggestions")
        self.assertEqual(alias, {"Rex": ["rex"]})

    def test_another_spelling_has_its_own_counts(self):
        """spell: each other spelling's own clusters and suggestions, so "Merge rex into Rex" says what rex holds,
        not the name's total."""
        self.add("pet", 1, "Rex", n=2)
        self.add("pet", 4, "Rex")
        self.add("pet", 2, "rex")
        self.add("pet", None, "rex", how="suggested", n=3)
        self.add("pet", None, "REX", how="suggested")  # suggestion-only: no alias, no spell
        k = next(x for x in self.rec.facet({})["kinds"] if x["kind"] == "pet")
        self.assertEqual(k["names"], [["Rex", 0, 3, 4]])
        self.assertEqual(k["spell"], {"rex": [1, 3]})
        self.add("face", 1, "Ann")
        k = next(x for x in self.rec.facet({})["kinds"] if x["kind"] == "face")
        self.assertEqual(k["spell"], {})

    def test_most_clusters_wins(self):
        self.add("face", 1, "Ann")
        self.add("face", 2, "ann")
        self.add("face", 3, "ann")
        names, alias = self.names("face", {gallery.who_key("People|ann"): 3})
        self.assertEqual(names, [["ann", 3, 3, 0]])
        self.assertEqual(alias, {"ann": ["Ann"]})

    def test_one_spelling_has_no_alias(self):
        self.add("face", 1, "Ann")
        names, alias = self.names("face", {})
        self.assertEqual((names, alias), ([["Ann", 0, 1, 0]], {}))


class WhoCountTest(unittest.TestCase):
    """App.facets counts a file once per name_key: one tagged Pets|Rex and Pets|rex is one file for Rex. Built from
    in-memory items (gallery.facts fills the rest), so it needs neither numpy nor exiftool."""

    @staticmethod
    def item(name, tags):
        it = dict(path=f"/lib/2026/2026-11/{name}", root="/lib", tags=list(tags), pick="", rating="", gone=False,
                  media="photo", date="2026-11-01 10:00", size=1, burst=None, burst_pos=None)
        gallery.facts(it)
        return it

    def test_both_spellings_on_one_file_count_once(self):
        app = gallery.App([self.item("a.jpg", ["Pets|Rex", "Pets|rex"]), self.item("b.jpg", ["Pets|rex"]),
                           self.item("c.jpg", ["People|Rex"]), self.item("d.jpg", ["Pets|Rex"])])
        app.items[3]["gone"] = True  # an erased file counts nowhere
        with mock.patch.object(app.rec, "facet", lambda who: dict(who)):  # the tagged counts Rec.facet is given
            who = app.facets()["rec"]
        self.assertEqual(who, {gallery.who_key("Pets|Rex"): 2, gallery.who_key("People|Rex"): 1})


try:
    import test_gallery as G  # noqa: E402
    import test_gallery_people as GP  # noqa: E402
    import test_recog as TR  # noqa: E402
    HAVE = bool(TR.np)
except ImportError:
    HAVE = False


@unittest.skipUnless(HAVE, "numpy or Pillow missing (python3-numpy, python3-pillow)")
class FacetSpellingsApiTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="gallery-facets-case-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.w = GP.RecLibrary(self.tmp, video=False)
        self.addCleanup(self.w.close)
        self.s = G.Server(self.w.env)
        self.addCleanup(self.s.stop)

    def sql(self, q, *a):
        c = sqlite3.connect(recog.db_path())
        try:
            c.execute(q, a)
            c.commit()
        finally:
            c.close()

    def name(self, run, cluster, name):
        code, r = self.s.post("/api/rec/name", dict(kind="face", run=run, cluster=cluster, name=name))
        self.assertEqual(code, 200, r)

    def ids_named(self, tag):
        j = self.s.get("/api/list?" + urllib.parse.urlencode(dict(who=tag, limit=500)))
        return sorted(i["n"] for i in j["items"])

    def face(self):
        return self.s.get("/api/facets")["rec"]["kinds"][0]

    def test_two_spellings_one_entry_one_filter(self):
        w = self.w
        run = self.s.get("/api/rec?kind=face")["run"]
        ann, like = w.cluster_of(w.ann[0]), w.cluster_of(w.like[0])
        # older data: the sidecars of one cluster say People|ann, of the other People|Ann (naming now keeps an
        # existing spelling, so the store is set aside under another name while the second is given)
        self.name(run, like, "ann")
        self.sql("UPDATE detections SET name='Zed' WHERE kind='face' AND name='ann'")
        self.name(run, ann, "Ann")
        self.sql("UPDATE detections SET name='ann' WHERE kind='face' AND name='Zed'")
        self.assertIn("People|ann", GP.hier(w.like[0]))
        self.assertIn("People|Ann", GP.hier(w.ann[0]))
        face = self.face()
        self.assertEqual(face["names"], [["Ann", 6, 2, 0]], "one entry: a tie, so the capital; counts together")
        self.assertEqual(face["alias"], {"Ann": ["ann"]})
        files = ["ann0.png", "ann1.png", "ann2.png", "both.png", "like0.png", "like1.png"]
        self.assertEqual(self.ids_named("People|Ann"), files, "a click shows every spelling's files")
        self.assertEqual(self.ids_named("People|ann"), files)
        self.assertEqual(self.ids_named("Pets|Ann"), [], "the kind still counts")
        code, r = self.s.post("/api/rec/merge-name", dict(kind="face", run=run, name="ann", into="Ann"))
        self.assertEqual(code, 200, r)
        face = self.face()
        self.assertEqual((face["names"], face["alias"]), ([["Ann", 6, 2, 0]], {}))


if __name__ == "__main__":
    unittest.main()
