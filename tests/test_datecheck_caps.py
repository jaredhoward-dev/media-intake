#!/usr/bin/env python3
"""datecheck.CAPS: the per-model capability months (10-bit, HLG, PQ a model gained after launch).

  python3 -I -m unittest discover -s tests -p test_datecheck_caps.py

In-process on crafted records only (no file is read). Guards that every CAPS row names a family the era table
can produce, is never before that family's first sale, and uses a known feature; and that the models checked in
docs/dates.md ("Capabilities a model gained later") as having 10-bit or HDR from launch are not flagged for it.
"""
import datetime, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402,F401  (hermetic config)

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "media_intake"))
import datecheck  # noqa: E402
from test_datecheck import rec  # noqa: E402

D = datetime.datetime
# One EXIF (Make, Model) per CAPS family, so each row is checked against the family first_sale() really gives.
# A new CAPS row adds its family here.
SAMPLES = {"DJI Osmo Action 4": ("DJI", "Osmo Action 4")}
FEATURES = {"10bit", "hlg", "pq"}


class CapsTableTest(unittest.TestCase):
    def test_every_row_is_reachable_and_not_before_launch(self):
        self.assertTrue(datecheck.CAPS)
        for family, feats in datecheck.CAPS.items():
            self.assertIn(family, SAMPLES, f"add a (Make, Model) for {family} to SAMPLES")
            got = datecheck.first_sale(*SAMPLES[family])
            self.assertIsNotNone(got, family)
            (y, m), fam = got
            self.assertEqual(fam, family)  # a typo in the key would silently never match
            for feat, cap in feats.items():
                self.assertIn(feat, FEATURES, (family, feat))
                self.assertEqual(len(cap), 3, (family, feat))
                self.assertTrue(1 <= cap[1] <= 12, (family, feat))
                self.assertGreaterEqual(cap[:2], (y, m), (family, feat))  # a month before launch means nothing
                self.assertTrue(cap[2], (family, feat))

    def test_osmo_action_4_launch_row_moves_nothing(self):
        """The one row is the launch-day firmware: a 10-bit clip is judged by first sale (2023-08) as any file."""
        base = dict(video=True, ext=".mp4", make="DJI", model="Osmo Action 4", bits=10)
        self.assertIsNone(datecheck.check_era(rec(used=D(2023, 5, 2), **base)))  # within the three months' slack
        f = datecheck.check_era(rec(used=D(2023, 4, 1), **base))
        self.assertIn("first sold in August 2023", f["reason"])  # the first-sale words: the row did not move it
        self.assertEqual(datecheck.format_horizon("DJI", "Osmo Action 4"), D(2023, 8, 1))


class LaunchFeaturesTest(unittest.TestCase):
    """Models whose maker shows 10-bit or HDR from launch (docs/dates.md): no row, judged by first sale only."""

    CASES = (  # (make, model, a date in its launch month, features shown at launch)
        ("DJI", "Osmo Pocket 3", D(2023, 10, 26), ((10, "arib-std-b67"), (10, None))),
        ("DJI", "Osmo Action 5 Pro", D(2024, 9, 20), ((10, "arib-std-b67"), (10, None))),
        ("GoPro", "HERO13 Black", D(2024, 9, 12), ((10, "arib-std-b67"), (10, None))),
        ("Google", "Pixel 7 Pro", D(2022, 10, 14), ((10, "arib-std-b67"), (10, "smpte2084"))),
        ("Apple", "iPhone 12", D(2020, 10, 24), ((10, "arib-std-b67"),)),
    )

    def test_launch_month_files_are_not_flagged(self):
        for make, model, used, feats in self.CASES:
            self.assertNotIn(datecheck.first_sale(make, model)[1], datecheck.CAPS, model)
            for bits, transfer in feats:
                r = rec(video=True, ext=".mp4", make=make, model=model, used=used, bits=bits, transfer=transfer)
                self.assertIsNone(datecheck.check_era(r), (model, bits, transfer))
                self.assertIsNone(datecheck.check_codec(r), (model, bits, transfer))

    def test_before_launch_is_still_the_first_sale_finding(self):
        """With no row, an HLG Pocket 3 clip dated long before launch gets the plain first-sale reason."""
        r = rec(video=True, ext=".mp4", make="DJI", model="Osmo Pocket 3", used=D(2022, 1, 1), bits=10,
                transfer="arib-std-b67")
        f = datecheck.check_era(r)
        self.assertEqual((f["kind"], f["confidence"]), ("era", "high"))
        self.assertIn("first sold in October 2023", f["reason"])
        self.assertNotIn("recorded in", f["reason"])


if __name__ == "__main__":
    unittest.main()
