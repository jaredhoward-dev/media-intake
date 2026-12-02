#!/usr/bin/env python3
"""The gallery's picture of a RAW photo (DNG, GPR) from the preview JPEG it embeds (raw_preview.py).

  python3 -I -m unittest discover -s tests -p test_raw_preview.py

Synthetic only: the "RAW" files are a few bytes with a .dng / .gpr name, and a stand-in `exiftool` first on
PATH (a Python script) answers `-j -b` as the real one does, with base64 JPEGs made here by Pillow, and logs
its argv. The thumbnail cache is a temp folder (intake.THUMBS patched), so the real ~/.cache is never touched.
"""
import base64, io, json, os, shutil, stat, sys, tempfile, unittest
import unittest.mock as mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config)

support.check_hermetic()

from PIL import Image  # noqa: E402

import cache_prune  # noqa: E402
import gallery  # noqa: E402
import intake  # noqa: E402
import raw_preview  # noqa: E402

FAKE = """#!{py}
import json, os, sys
with open(os.environ["FAKE_EXIF_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\\n")
with open(os.environ["FAKE_EXIF_OUT"]) as f:
    sys.stdout.write(f.read())
"""


def jpeg(w, h, color=(200, 30, 30)):
    b = io.BytesIO()
    Image.new("RGB", (w, h), color).save(b, "JPEG")
    return b.getvalue()


class RawPreviewTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="media-intake-raw-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.thumbs = os.path.join(self.d, "cache", "media-intake", "thumbs")
        p = mock.patch.object(intake, "THUMBS", self.thumbs)
        p.start()
        self.addCleanup(p.stop)
        self.bin = os.path.join(self.d, "bin")
        os.makedirs(self.bin)
        self.log = os.path.join(self.d, "exif.log")
        self.out = os.path.join(self.d, "exif.json")
        exe = os.path.join(self.bin, "exiftool")
        with open(exe, "w") as f:
            f.write(FAKE.format(py=sys.executable))
        os.chmod(exe, 0o700)
        env = mock.patch.dict(os.environ, PATH=self.bin, FAKE_EXIF_LOG=self.log, FAKE_EXIF_OUT=self.out)
        env.start()
        self.addCleanup(env.stop)
        self.raw = os.path.join(self.d, "lib", "IMG_0001.DNG")
        os.makedirs(os.path.dirname(self.raw))
        with open(self.raw, "wb") as f:
            f.write(b"II*\x00not really a raw")
        self.orig = self.read_raw()
        self.sha = intake.sha256(self.raw)

    def read_raw(self):
        with open(self.raw, "rb") as f:
            return f.read()

    def answer(self, orientation=1, **tags):
        row = {"SourceFile": self.raw, "Orientation": orientation}
        row.update({k: "base64:" + base64.b64encode(v).decode() for k, v in tags.items()})
        with open(self.out, "w") as f:
            json.dump([row], f)

    def calls(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log) as f:
            return [json.loads(x) for x in f]

    def test_largest_embedded_jpeg_upright_scaled_and_cached_privately(self):
        self.answer(orientation=6, PreviewImage=jpeg(160, 120), JpgFromRaw=jpeg(2400, 1600))
        p = raw_preview.preview(self.raw, self.sha)
        self.assertEqual(p, os.path.join(self.thumbs, self.sha + "-raw.jpg"))
        self.assertEqual(p, intake.gallery_raw_preview_path(self.sha))
        with Image.open(p) as im:
            self.assertEqual(im.format, "JPEG")
            self.assertEqual(im.size, (1067, 1600))  # the 2400x1600 one, turned upright (6: 90 clockwise), max 1600
            self.assertNotIn(274, im.getexif())  # no orientation left to apply twice
        self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(os.stat(self.thumbs).st_mode), 0o700)
        self.assertEqual(self.read_raw(), self.orig)  # the original is only read
        argv = self.calls()
        self.assertEqual(argv, [["-j", "-b", "-Orientation#", "-PreviewImage", "-JpgFromRaw", "-OtherImage",
                                 os.path.abspath(self.raw)]])
        self.assertEqual(raw_preview.preview(self.raw, self.sha), p)
        self.assertEqual(len(self.calls()), 1)  # cached: exiftool runs once per content

    def test_path_starting_with_dash_is_passed_absolute(self):
        os.chdir(os.path.dirname(self.raw))
        self.addCleanup(os.chdir, support.ROOT)
        os.rename(self.raw, "-x.gpr")
        self.answer(PreviewImage=jpeg(64, 48))
        self.assertTrue(raw_preview.preview("-x.gpr", self.sha))
        self.assertEqual(self.calls()[0][-1], os.path.join(os.path.dirname(self.raw), "-x.gpr"))

    def test_no_exiftool_no_preview_and_no_cache(self):
        os.remove(os.path.join(self.bin, "exiftool"))
        self.assertIsNone(raw_preview.preview(self.raw, self.sha))
        self.assertFalse(os.path.exists(intake.gallery_raw_preview_path(self.sha)))

    def test_nothing_usable_embedded(self):
        self.answer(PreviewImage=b"not a jpeg", OtherImage=b"\xff\xd8 broken")
        self.assertIsNone(raw_preview.preview(self.raw, self.sha))
        with open(self.out, "w") as f:
            f.write("garbage")
        self.assertIsNone(raw_preview.preview(self.raw, self.sha))
        self.assertFalse(os.path.exists(intake.gallery_raw_preview_path(self.sha)))

    def test_not_raw_or_bad_sha_never_runs_exiftool(self):
        jpg = os.path.join(self.d, "a.jpg")
        with open(jpg, "wb") as f:
            f.write(jpeg(10, 10))
        self.answer(PreviewImage=jpeg(64, 48))
        self.assertIsNone(raw_preview.preview(jpg, self.sha))
        self.assertIsNone(raw_preview.preview(self.raw, "../x"))
        self.assertEqual(self.calls(), [])
        self.assertEqual(raw_preview.RAW_EXT, {".dng", ".gpr"})

    def test_gallery_thumbnail_and_large_view_come_from_the_preview(self):
        self.answer(PreviewImage=jpeg(1200, 800))
        with Image.open(io.BytesIO(gallery.image_jpeg(self.raw, gallery.THUMB_PX, 0, self.sha))) as im:
            self.assertEqual(im.size, (320, 213))
        with Image.open(io.BytesIO(gallery.image_jpeg(self.raw, gallery.THUMB_PX, 90, self.sha))) as im:
            self.assertEqual(im.size, (213, 320))  # a sidecar turn on top
        with Image.open(io.BytesIO(gallery.image_jpeg(self.raw, gallery.PREVIEW_PX, 0, self.sha))) as im:
            self.assertEqual(im.size, (1200, 800))
        self.assertEqual(len(self.calls()), 1)

    def test_gallery_without_exiftool_keeps_the_old_path(self):
        os.remove(os.path.join(self.bin, "exiftool"))
        seen = []
        with mock.patch.object(gallery, "ffmpeg_frame", lambda *a, **k: seen.append(a) or None):
            self.assertIsNone(gallery.image_jpeg(self.raw, gallery.THUMB_PX, 0, self.sha))
        self.assertEqual(seen[0][0], self.raw)  # today's fallback, on the original
        self.assertFalse(os.path.exists(intake.gallery_raw_preview_path(self.sha)))

    def test_trash_forget_erase_and_verify_gone_cover_it(self):
        self.answer(PreviewImage=jpeg(64, 48))
        p = raw_preview.preview(self.raw, self.sha)
        self.assertIn(p, intake.gallery_cache_paths(self.sha))  # what verify-gone checks
        self.assertEqual(intake.gallery_thumb_forget(self.sha), 1)  # what trash / forget / erase call
        self.assertFalse(os.path.exists(p))

    def test_prune_cache_names(self):
        name = self.sha + "-raw.jpg"
        self.assertEqual(cache_prune.thumb_reason(name, {}, True), cache_prune.GONE_THUMB)
        self.assertIsNone(cache_prune.thumb_reason(name, {self.sha: {90}}, True))
        self.assertIsNone(cache_prune.thumb_reason(name, {}, False))  # library unknown: keep
        self.assertEqual(cache_prune.thumb_reason(self.sha + ".jpg", {}, False), cache_prune.LEGACY)
        self.assertIsNone(cache_prune.thumb_reason(self.sha + "-rawx.jpg", {}, True))


if __name__ == "__main__":
    unittest.main()
