#!/usr/bin/env python3
"""On this day (on_this_day.py, and the gallery's On this day view over it) on synthetic dates and media.

  python3 -I -m unittest discover -s tests -p test_on_this_day.py

The module's rules: the same month and day in a past year, Feb 29 shown on Feb 28 of a year without one, "today"
the local date. Then App.matches with the day= filter (no server), and a real gallery server over a throwaway
library: /api/list?day=YYYY-MM-DD lists the matching items newest year first, a sidecar's date wins over the
file name's, an erased file stays hidden, and /api/facets counts today's items. Needs Pillow, no exiftool.
"""
import datetime, hashlib, os, re, shutil, sys, tempfile, unittest, unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config)
import test_gallery as G  # noqa: E402  (the server wrapper, img)

import on_this_day as T  # noqa: E402  (test_gallery put media_intake/ on sys.path)

D = datetime.date


class RulesTest(unittest.TestCase):
    def test_same_month_and_day_in_past_years_only(self):
        day = D(2026, 12, 2)
        for date, want in (("2025-12-02 10:15", True), ("2019-12-02 00:00", True), ("2026-12-02 09:00", False),
                           ("2027-12-02 09:00", False), ("2025-12-01 23:59", False), ("2025-12-03 00:00", False),
                           ("2025-11-02 10:00", False), ("", False), ("garbage", False), (None, False)):
            self.assertEqual(T.matches(date, day), want, date)

    def test_feb_29_shows_on_feb_28_in_a_year_without_one(self):
        self.assertEqual(T.month_days(D(2027, 2, 28)), {(2, 28), (2, 29)})
        self.assertTrue(T.matches("2024-02-29 12:00", D(2027, 2, 28)))
        self.assertTrue(T.matches("2026-02-28 12:00", D(2027, 2, 28)))
        self.assertFalse(T.matches("2024-02-29 12:00", D(2027, 3, 1)))
        # a leap year has its own Feb 29: Feb 28 shows only Feb 28
        self.assertEqual(T.month_days(D(2028, 2, 28)), {(2, 28)})
        self.assertFalse(T.matches("2024-02-29 12:00", D(2028, 2, 28)))
        self.assertTrue(T.matches("2024-02-29 12:00", D(2028, 2, 29)))
        self.assertFalse(T.matches("2023-02-28 12:00", D(2028, 2, 29)))
        # 2100 is not a leap year (century rule)
        self.assertTrue(T.matches("2096-02-29 12:00", D(2100, 2, 28)))

    def test_target_is_the_local_date_or_a_given_one(self):
        self.assertEqual(T.today(), datetime.date.today())  # the local date
        with mock.patch.object(T, "today", return_value=D(2030, 6, 15)):
            self.assertEqual(T.target("today"), D(2030, 6, 15))
            self.assertEqual(T.target(""), D(2030, 6, 15))
            self.assertEqual(T.target(None), D(2030, 6, 15))
        self.assertEqual(T.target("today", now=D(2031, 1, 2)), D(2031, 1, 2))
        self.assertEqual(T.target("2024-02-29"), D(2024, 2, 29))
        for bad in ("2023-02-29", "12-02", "tomorrow", "2024-13-01", "2024-1-1"):
            with self.assertRaises(ValueError, msg=bad):
                T.target(bad)

    def test_by_year_newest_first(self):
        dates = ["2019-12-02 08:00", "2025-12-02 10:00", "2025-12-02 18:00", "2025-12-03 10:00", "2026-12-02 07:00"]
        self.assertEqual(T.by_year(dates, D(2026, 12, 2)),
                         {2025: ["2025-12-02 18:00", "2025-12-02 10:00"], 2019: ["2019-12-02 08:00"]})
        self.assertEqual(list(T.by_year(dates, D(2026, 12, 2))), [2025, 2019])


class MatchesFilterTest(unittest.TestCase):
    """App.matches with day=: the same function every view filters through (gone items never match)."""

    def test_day_filter(self):
        import gallery
        app = gallery.App([])
        it = dict(gone=False, tags=[], media="photo", date="2024-02-29 12:00", ctime=0)
        self.assertTrue(app.matches(it, {"day": "2027-02-28"}))
        self.assertFalse(app.matches(it, {"day": "2027-03-01"}))
        self.assertFalse(app.matches(it, {"day": "not-a-day"}))
        self.assertFalse(app.matches(dict(it, gone=True), {"day": "2027-02-28"}))
        self.assertFalse(app.matches(it, {"day": "2027-02-28", "kind": "video"}))  # with the other filters
        self.assertTrue(app.matches(it, {}))


class PastMidnightTest(unittest.TestCase):
    def test_the_page_rereads_the_counts_when_the_local_date_changes(self):
        """The sidebar count follows the date on a page left open past midnight: a timer compares the local date
        and re-reads /api/facets (loadFacets) when it changes."""
        import gallery
        m = re.search(r"let dayNow=new Date\(\)\.toDateString\(\);setInterval\(\(\)=>\{(.*?)\},(\d+)\);", gallery.PAGE)
        self.assertIsNotNone(m, "the date watch is on the page")
        self.assertIn("if(d!==dayNow){dayNow=d;loadFacets()", m.group(1))
        self.assertLessEqual(int(m.group(2)), 60000, "within a minute")


def sidecar_date(p, when):
    """A sidecar with only exif:DateTimeOriginal, as fix-dates leaves one (plain XMP: no exiftool needed)."""
    with open(p + ".xmp", "w", encoding="utf-8") as f:
        f.write("<?xpacket begin='﻿' id='W5M0MpCehiHzreSzNTczkc9d'?>\n<x:xmpmeta xmlns:x='adobe:ns:meta/'>\n"
                "<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'>\n"
                "<rdf:Description rdf:about='' xmlns:exif='http://ns.adobe.com/exif/1.0/'>\n"
                f"<exif:DateTimeOriginal>{when}</exif:DateTimeOriginal>\n"
                "</rdf:Description>\n</rdf:RDF>\n</x:xmpmeta>\n<?xpacket end='w'?>\n")


class GalleryViewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="on-this-day-test-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.lib = os.path.join(self.home, "Pictures/library")
        os.makedirs(self.state, mode=0o700)
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=support.write_config(os.path.join(self.home, "Videos/demo-footage")))
        self.env.pop("MEDIA_REVIEW_INTAKE", None)
        self.servers = []
        self.addCleanup(lambda: [s.stop() for s in self.servers])

    def photo(self, name, colour, folder="misc"):
        p = os.path.join(self.lib, folder, name)
        G.img(p, colour)
        return p

    def test_view_lists_past_years_hides_erased_and_counts_today(self):
        self.photo("IMG_20251202_101500.jpg", (200, 0, 0))
        self.photo("IMG_20191202_080000.jpg", (0, 200, 0))
        self.photo("IMG_20261202_070000.jpg", (0, 0, 200))           # this year: not "past"
        self.photo("IMG_20251203_101500.jpg", (200, 200, 0))         # the next day
        moved = self.photo("IMG_20210704_120000.jpg", (0, 200, 200))  # its sidecar says Dec 2: the sidecar wins
        sidecar_date(moved, "2021-12-02T09:30:00")
        wrong = self.photo("IMG_20221202_120000.jpg", (200, 0, 200))  # its sidecar moved it off Dec 2
        sidecar_date(wrong, "2022-07-04T12:00:00")
        gone = self.photo("IMG_20231202_120000.jpg", (90, 90, 90))    # erased: never in any view
        with open(gone, "rb") as f:
            digest = hashlib.sha256(f.read()).hexdigest()
        with open(os.path.join(self.state, "erase-log.txt"), "w") as f:
            f.write(f"erased sha256:{digest} size:{os.path.getsize(gone)}\n")
        now = datetime.date.today()
        past = now.year - (4 if (now.month, now.day) == (2, 29) else 1)
        mine = f"IMG_{past}{now:%m%d}_120000.jpg"
        self.photo(mine, (10, 120, 10))  # on today's date last year (local time)

        s = G.Server(self.env)
        self.servers.append(s)
        out = s.get("/api/list?day=2026-12-02&limit=500")
        out["items"] = [i for i in out["items"] if i["n"] != mine]  # it is there too when the test runs on Dec 2
        self.assertEqual([(i["n"], i["d"][:10]) for i in out["items"]],
                         [("IMG_20251202_101500.jpg", "2025-12-02"), ("IMG_20210704_120000.jpg", "2021-12-02"),
                          ("IMG_20191202_080000.jpg", "2019-12-02")])
        self.assertEqual(out["total"], 3 + (mine[4:12] == "20251202"))
        self.assertFalse(out["ranked"])  # time order: bursts stack, the page heads each year
        self.assertEqual(s.get("/api/list?day=bad")["total"], 0)
        names = [i["n"] for i in s.get("/api/list?day=today&limit=500")["items"]]
        self.assertIn(mine, names)
        self.assertNotIn("IMG_20231202_120000.jpg", [i["n"] for i in s.get("/api/list?limit=500")["items"]])
        self.assertEqual(s.get("/api/facets")["counts"]["day"], len(names))


if __name__ == "__main__":
    unittest.main()
