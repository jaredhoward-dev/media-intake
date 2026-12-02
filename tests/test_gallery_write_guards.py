#!/usr/bin/env python3
"""The gallery's newer endpoints refuse a request without the token, and its album writes refuse a POST without
the CSRF value; album edits never write the original and land in the .xmp sidecar.

  python3 -I -m unittest discover -s tests -p test_gallery_write_guards.py

A real gallery server on generated images (Pillow) in a throwaway HOME. The refusals need no exiftool; the album
round trip (each step's original sha256 unchanged, the sidecar holding the Album| tag) needs exiftool and is
skipped without it.
"""
import os, shutil, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config; puts media_intake/ on sys.path)

support.check_hermetic()
try:
    import test_gallery as G  # noqa: E402  (the server wrapper; needs Pillow)
except ImportError as e:  # pragma: no cover
    G, WHY = None, f"needs Pillow ({e})"
else:
    WHY = ""
from sidecar_xmp import read_xmp  # noqa: E402

HAVE_EXIFTOOL = shutil.which("exiftool") is not None

READS = ("/api/map", "/api/space", "/api/backup")
ALBUM_WRITES = ("/api/album/add", "/api/album/remove", "/api/album/rename", "/api/album/merge", "/api/album/share")


class Base(unittest.TestCase):
    def setUp(self):
        if G is None:
            self.skipTest(WHY)
        self.tmp = tempfile.mkdtemp(prefix="gallery-guards-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        home = os.path.join(self.tmp, "home")
        state = os.path.join(home, ".local/share/media-intake")
        lib = os.path.join(home, "Pictures/library")
        os.makedirs(state)
        self.env = dict(os.environ, HOME=home, MEDIA_INTAKE_STATE=state, PHOTO_LIBRARY=lib,
                        PERSONAL_FOOTAGE=os.path.join(home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=support.write_config(os.path.join(home, "Videos/demo-footage")))
        self.env.pop("MEDIA_REVIEW_INTAKE", None)
        self.share = os.path.join(self.tmp, "share-out")
        self.p = {n: os.path.join(lib, f"2026/2026-11/{n}.jpg") for n in ("a", "b")}
        for i, p in enumerate(self.p.values()):
            G.img(p, (60 * i, 90, 160))
        self.sums = {p: G.sha(p) for p in self.p.values()}
        self.s = G.Server(self.env, "--share-out", self.share)
        self.addCleanup(self.s.stop)
        self.ids = {i["n"]: i["id"] for i in self.s.get("/api/list?limit=500")["items"]}

    def bodies(self):
        ids = [self.ids["a.jpg"], self.ids["b.jpg"]]
        return {"/api/album/add": {"ids": ids, "album": "Trip"},
                "/api/album/remove": {"ids": ids, "album": "Trip"},
                "/api/album/rename": {"from": "Trip", "to": "Trip two"},
                "/api/album/merge": {"from": ["Trip"], "into": "Card"},
                "/api/album/share": {"album": "Trip"}}

    def untouched(self):
        self.assertEqual({p: G.sha(p) for p in self.p.values()}, self.sums, "originals never written")
        for p in self.p.values():
            self.assertFalse(os.path.exists(p + ".xmp"), "a refused request writes no sidecar")
        self.assertFalse(os.path.exists(self.share), "a refused share copies nothing")


class Refusals(Base):
    def test_reads_need_the_token(self):
        for path in READS:
            with self.subTest(path=path):
                r, _ = self.s.req("GET", path, token=False)
                self.assertIn(r.status, (401, 403))

    def test_album_writes_need_the_token_and_the_csrf_value(self):
        for path, body in self.bodies().items():
            with self.subTest(path=path):
                r, _ = self.s.req("POST", path, token=False, headers={"X-CSRF": self.s.csrf()}, body=body)
                self.assertIn(r.status, (401, 403), "no token")
                r, _ = self.s.req("POST", path, body=body)
                self.assertEqual(r.status, 403, "no CSRF value")
                r, _ = self.s.req("POST", path, headers={"X-CSRF": "wrong"}, body=body)
                self.assertEqual(r.status, 403, "a wrong CSRF value")
        self.untouched()


@unittest.skipUnless(HAVE_EXIFTOOL, "needs exiftool (album edits write sidecars with it)")
class AlbumOriginals(Base):
    def album_tags(self, p):
        return sorted(t for t in read_xmp(p + ".xmp").get("tags", []) if t.startswith("Album|"))

    def step(self, path, body, want):
        code, j = self.s.post(path, body)
        self.assertEqual(code, 200, (path, j))
        self.assertEqual({p: G.sha(p) for p in self.p.values()}, self.sums, f"{path} never writes the original")
        self.assertEqual({n: self.album_tags(p) for n, p in self.p.items()}, want, path)

    def test_add_remove_rename_merge_leave_the_originals(self):
        a, b = self.ids["a.jpg"], self.ids["b.jpg"]
        self.step("/api/album/add", {"ids": [a, b], "album": "Trip"}, {"a": ["Album|Trip"], "b": ["Album|Trip"]})
        self.step("/api/album/add", {"ids": [b], "album": "Card"}, {"a": ["Album|Trip"], "b": ["Album|Card", "Album|Trip"]})
        self.step("/api/album/remove", {"ids": [a], "album": "Trip"}, {"a": [], "b": ["Album|Card", "Album|Trip"]})
        self.step("/api/album/rename", {"from": "Trip", "to": "Coast"}, {"a": [], "b": ["Album|Card", "Album|Coast"]})
        self.step("/api/album/merge", {"from": ["Card"], "into": "Coast"}, {"a": [], "b": ["Album|Coast"]})


if __name__ == "__main__":
    unittest.main()
