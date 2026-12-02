#!/usr/bin/env python3
"""Tests for best-shot's eyes-open weighting (eyes.py and best_shot.py's eye_factors): a fake face detector and
synthetic grey arrays stand in for YuNet and photos; no model is loaded and no library is read.

  python3 -I -m unittest discover -s tests -p test_best_shot_eyes.py
"""
import os, sys, tempfile, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config; puts media_intake/ on sys.path)

import best_shot  # noqa: E402
import eyes  # noqa: E402

try:
    import numpy as np
except ImportError:  # pragma: no cover  the recognition extras are optional
    np = None

BOX = (20.0, 20.0, 60.0, 60.0)
LMK = [35.0, 40.0, 65.0, 40.0, 50.0, 55.0, 40.0, 65.0, 60.0, 65.0]  # right eye, left eye, nose, mouth corners


def face(eyes_open, size=100):
    """A grey frame: a mid-grey face box with mild texture; open eyes are a white patch with a black pupil,
    shut ones a thin dark lid line on skin."""
    g = np.full((size, size), 60.0, dtype=np.float32)
    g[20:80, 20:80] = 140.0
    g[70:74, 40:60] = 90.0  # mouth: some contrast in the face box
    for x, y in ((35, 40), (65, 40)):
        if eyes_open:
            g[y - 3:y + 4, x - 7:x + 8] = 235.0
            g[y - 3:y + 4, x - 2:x + 3] = 15.0
        else:
            g[y:y + 1, x - 7:x + 8] = 100.0
    return g


class FakeDetector:
    """detect(rgb) -> the faces given for that frame (rgb is the frame key here)."""

    def __init__(self, faces):
        self.faces = faces

    def detect(self, rgb):
        return self.faces.get(rgb, [])


@unittest.skipIf(np is None, "numpy not installed")
class Openness(unittest.TestCase):
    def test_open_beats_shut(self):
        o = eyes.face_openness(face(True), BOX, LMK)
        c = eyes.face_openness(face(False), BOX, LMK)
        self.assertIsNotNone(o)
        self.assertIsNotNone(c)
        self.assertGreater(o, c)

    def test_lowest_face_counts(self):
        # three faces, one blinking: the frame takes the lowest; a face without a value is skipped
        with mock.patch.object(eyes, "face_openness", side_effect=[3.0, 1.5, None, 2.0]):
            self.assertEqual(eyes.frame_openness(face(True), [(BOX, 0.9, LMK)] * 4), 1.5)

    def test_no_face_or_tiny_eyes(self):
        g = face(True)
        self.assertIsNone(eyes.frame_openness(g, []))
        close = [50.0, 40.0, 52.0, 40.0] + LMK[4:]
        self.assertIsNone(eyes.face_openness(g, BOX, close))

    def test_patch_off_image(self):
        self.assertIsNone(eyes.eye_patch_std(face(True), -50, -50, 20))

    def test_make_scorer_fake_detector(self):
        frames = {"open.jpg": "A", "shut.jpg": "B", "noface.jpg": "C", "bad.jpg": None}
        grey = {"A": face(True), "B": face(False), "C": face(True)}
        det = FakeDetector({"A": [(BOX, 0.95, LMK)], "B": [(BOX, 0.95, LMK)]})
        with mock.patch.object(eyes, "grey_of", side_effect=lambda k: grey[k]):
            score = eyes.make_scorer(det, load=frames.get)
            self.assertGreater(score("open.jpg"), score("shut.jpg"))
            self.assertIsNone(score("noface.jpg"))
            self.assertIsNone(score("bad.jpg"))

    def test_detector_error_is_not_weighed(self):
        class Boom:
            def detect(self, rgb):
                raise RuntimeError("model failed")
        self.assertIsNone(eyes.make_scorer(Boom(), load=lambda p: np.zeros((4, 4, 3), np.uint8))("x.jpg"))


class Factors(unittest.TestCase):
    S = [(100.0, 0.0), (120.0, 0.0), (90.0, 0.0)]

    def test_eyes_turn_the_pick(self):
        self.assertEqual(best_shot.best(self.S), 1)
        # frame 1 is sharpest but blinks; frame 0 has the most open eyes and wins
        self.assertEqual(best_shot.best(self.S, [1.0, 0.3, 0.9]), 0)

    def test_sharpness_still_counts(self):
        # eyes about equal: the sharpest still wins
        self.assertEqual(best_shot.best(self.S, [1.0, 0.98, 1.0]), 1)

    def test_any_frame_without_a_face_means_no_eyes(self):
        self.assertIsNone(best_shot.eye_factors(self.S, [1.0, None, 0.9]))
        self.assertEqual(best_shot.best(self.S, [1.0, None, 0.9]), 1)

    def test_unscored_frame_needs_no_face(self):
        s = [None, (100.0, 0.0), (120.0, 0.0)]
        f = best_shot.eye_factors(s, [None, 1.0, 0.2])
        self.assertEqual(f[0], 1.0)
        self.assertEqual(f[1], 1.0)
        self.assertAlmostEqual(f[2], best_shot.EYES_FLOOR + (1 - best_shot.EYES_FLOOR) * 0.2)
        self.assertEqual(best_shot.best(s, [None, 1.0, 0.2]), 1)

    def test_none_or_zero(self):
        self.assertIsNone(best_shot.eye_factors(self.S, None))
        self.assertIsNone(best_shot.eye_factors(self.S, [0.0, 0.0, 0.0]))
        self.assertIsNone(best_shot.eye_factors(self.S, [1.0, 1.0]))

    def test_exposure_still_first(self):
        s = [(100.0, 0.5), (50.0, 0.0)]  # frame 0 badly exposed, eyes wide open
        self.assertEqual(best_shot.best(s, [1.0, 0.1]), 1)


class Plan(unittest.TestCase):
    def burst(self, n=3):
        return [dict(path=f"/lib/b{k}.jpg", media="photo", burst=1, tags=[]) for k in range(n)]

    def scores(self):
        vals = {"/lib/b0.jpg": (100.0, 0.0), "/lib/b1.jpg": (120.0, 0.0), "/lib/b2.jpg": (90.0, 0.0)}
        return vals.get

    def test_eyes_change_the_cover(self):
        e = {"/lib/b0.jpg": 1.0, "/lib/b1.jpg": 0.2, "/lib/b2.jpg": 0.9}
        changes, c = best_shot.plan(self.burst(), {}, self.scores(), protected=set(), eyes=e.get)
        self.assertEqual(changes["/lib/b0.jpg"][1], best_shot.COVER)
        self.assertEqual(changes["/lib/b1.jpg"][1], best_shot.NOT_BEST)
        self.assertEqual(c["eyes"], 1)
        self.assertIn("1 sets weighed by open eyes", best_shot.summary(c, len(changes)))

    def test_a_frame_without_a_face_keeps_the_old_pick(self):
        calls = []

        def e(p):
            calls.append(p)
            return {"/lib/b0.jpg": 1.0, "/lib/b1.jpg": None, "/lib/b2.jpg": 0.9}[p]
        changes, c = best_shot.plan(self.burst(), {}, self.scores(), protected=set(), eyes=e)
        self.assertEqual(changes["/lib/b1.jpg"][1], best_shot.COVER)
        self.assertEqual(c["eyes"], 0)
        self.assertNotIn("/lib/b2.jpg", calls)  # stops at the first frame without a face
        self.assertNotIn("open eyes", best_shot.summary(c, len(changes)))

    def test_no_detector_is_the_old_behaviour(self):
        changes, c = best_shot.plan(self.burst(), {}, self.scores(), protected=set(), eyes=None)
        self.assertEqual(changes["/lib/b1.jpg"][1], best_shot.COVER)
        self.assertEqual(c["eyes"], 0)


class Scorer(unittest.TestCase):
    def test_no_model_installed_is_none(self):
        with tempfile.TemporaryDirectory() as state:
            self.assertIsNone(eyes.scorer(state))

    def test_wrong_checksum_is_none(self):
        import people
        with tempfile.TemporaryDirectory() as state:
            _, path, _ = people.model_files(state)[0]
            os.makedirs(os.path.dirname(path))
            with open(path, "wb") as f:
                f.write(b"not the model")
            self.assertIsNone(eyes.scorer(state))

    def test_survey_falls_back_without_models(self):
        with mock.patch.object(eyes, "scorer", return_value=None) as sc, \
                mock.patch.object(best_shot, "plan", return_value=({}, {})) as pl, \
                mock.patch("gallery.scan_library", return_value=([], {})):
            best_shot.survey()
        sc.assert_called_once()
        self.assertIsNone(pl.call_args.kwargs["eyes"])


if __name__ == "__main__":
    unittest.main()
