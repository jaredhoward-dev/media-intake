#!/usr/bin/env python3
"""Select all N matching against the real listing (gallery.App.matching, GET /api/matching's work), with the cap
lowered by patching gallery.MAX_TARGETS: at the cap every id comes back, one over it the count only (too_many,
no ids), a filter that narrows the matches under the cap gets them all again, and an action handed more ids than
the cap is refused. Items are built in memory as tests/test_gallery.py's NotBestShotTest builds them: no files,
no sidecars, no server. (MatchingCapTest in test_gallery_bursts.py checks the request matching makes with a fake
listing; this one runs the real one.)

  python3 -I -m unittest discover -s tests -p test_gallery_matching.py
"""
import os, sys, unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402,F401  (hermetic config)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "media_intake"))
import gallery  # noqa: E402

CAP = 3


def item(name, media="photo", day=1):
    it = dict(path=f"/lib/2026/2026-11/{name}", root="/lib", tags=[], pick="", rating="", gone=False, media=media,
              date=f"2026-11-{day:02d} 10:00", size=1, burst=None, burst_pos=None)
    gallery.facts(it)
    return it


class MatchingCapTest(unittest.TestCase):
    def setUp(self):
        p = mock.patch.object(gallery, "MAX_TARGETS", CAP)
        p.start()
        self.addCleanup(p.stop)

    def app(self, *items):
        return gallery.App(list(items))

    def test_at_the_cap_every_id(self):
        app = self.app(*(item(f"p{k}.jpg", day=k + 1) for k in range(CAP)))
        j = app.matching({})
        self.assertEqual((j["total"], j["too_many"], j["most"]), (CAP, False, CAP))
        self.assertEqual(sorted(r["id"] for r in j["items"]), list(range(CAP)))
        self.assertEqual(sorted(r["n"] for r in j["items"]), [f"p{k}.jpg" for k in range(CAP)])

    def test_one_over_the_cap_gives_the_count_only(self):
        app = self.app(*(item(f"p{k}.jpg", day=k + 1) for k in range(CAP + 1)))
        # from any page the grid is on: the whole listing is counted, not the page
        for f in ({}, {"offset": "2", "limit": "1"}):
            self.assertEqual(app.matching(f), dict(total=CAP + 1, items=[], too_many=True, most=CAP), f)

    def test_a_filter_under_the_cap_gets_every_match_again(self):
        photos = [item(f"p{k}.jpg", day=k + 1) for k in range(CAP)]
        videos = [item(f"v{k}.mp4", media="video", day=k + 10) for k in range(2)]
        app = self.app(*photos, *videos)
        self.assertTrue(app.matching({})["too_many"])
        j = app.matching({"kind": "video"})
        self.assertEqual((j["total"], j["too_many"]), (2, False))
        self.assertEqual(sorted(r["n"] for r in j["items"]), ["v0.mp4", "v1.mp4"])
        self.assertEqual(sorted(r["n"] for r in app.matching({"kind": "photo"})["items"]), [f"p{k}.jpg" for k in range(CAP)])

    def test_gone_items_do_not_count(self):
        gone = item("gone.jpg", day=20)
        gone["gone"] = True
        app = self.app(*(item(f"p{k}.jpg", day=k + 1) for k in range(CAP)), gone)
        j = app.matching({})
        self.assertEqual((j["total"], j["too_many"]), (CAP, False))
        self.assertNotIn("gone.jpg", [r["n"] for r in j["items"]])

    def test_an_action_over_the_cap_is_refused(self):
        app = self.app(*(item(f"p{k}.jpg", day=k + 1) for k in range(CAP + 1)))
        with self.assertRaises(ValueError):
            app.targets(list(range(CAP + 1)))


if __name__ == "__main__":
    unittest.main()
