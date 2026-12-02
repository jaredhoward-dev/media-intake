#!/usr/bin/env python3
"""captions.py on videos: a local stub stands in for Ollama and a fake frame sampler for ffmpeg/GStreamer.

  python3 -I -m unittest discover -s tests -p test_captions_video.py

The clips are a few zero bytes; the fake sampler (vlm_trash.video_jpegs, replaced in a small driver the test
writes to its throwaway dir) gives two synthetic JPEG frames, raises for a clip named *broken* and gives no
frame for one named *empty*, and logs each clip it was asked for. The cases that write sidecars need exiftool
(CI has it); the rest need only the standard library and Pillow.
"""
import http.server, io, json, os, shutil, subprocess, sys, tempfile, threading, unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config)
import captions  # noqa: E402
from test_captions import Stub, img, reply, sha  # noqa: E402  (helpers only, no TestCase)

PY = sys.executable
HAVE_EXIFTOOL = bool(shutil.which("exiftool"))
NEEDS_EXIFTOOL = unittest.skipUnless(HAVE_EXIFTOOL, "exiftool missing (captions are written with it; CI has it)")

DRIVER = """import io, os, sys
sys.path.insert(0, {pkg!r})
import captions, vlm_trash
from PIL import Image


def fake_frames(path):
    with open(os.environ["FAKE_FRAMES_LOG"], "a") as f:
        f.write(path + "\\n")
    name = os.path.basename(path)
    if "broken" in name:
        raise OSError("a frame could not be read")
    if "empty" in name:
        return []
    out = []
    for c in ((10, 20, 30), (200, 210, 220)):
        b = io.BytesIO()
        Image.new("RGB", (64, 48), c).save(b, "JPEG")
        out.append(b.getvalue())
    return out


vlm_trash.video_jpegs = fake_frames
sys.exit(captions.main(sys.argv[1:]))
"""


def clip(path):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(b"\0" * 64)
    return path


def jpeg(color):
    from PIL import Image
    b = io.BytesIO()
    Image.new("RGB", (32, 24), color).save(b, "JPEG")
    return b.getvalue()


class Unit(unittest.TestCase):
    def test_ask_sends_every_frame_in_one_request(self):
        import vlm_trash
        sent = []

        def call(host, path, body=None, timeout=600):
            sent.append(body)
            return reply({"caption": "Waves on a beach"})

        frames = [jpeg((1, 2, 3)), jpeg((4, 5, 6)), jpeg((7, 8, 9))]
        with mock.patch.object(vlm_trash, "_call", call):
            self.assertEqual(captions.ask("http://127.0.0.1:1", frames, captions.VIDEO_PROMPT), "Waves on a beach")
            self.assertEqual(captions.ask("http://127.0.0.1:1", frames[0]), "Waves on a beach")
            self.assertIsNone(captions.ask("http://127.0.0.1:1", [], captions.VIDEO_PROMPT))  # nothing to send
        self.assertEqual(len(sent), 2)
        self.assertEqual((len(sent[0]["images"]), sent[0]["prompt"]), (3, captions.VIDEO_PROMPT))
        self.assertEqual((len(sent[1]["images"]), sent[1]["prompt"]), (1, captions.PROMPT))
        self.assertEqual(sent[0]["format"], captions.SCHEMA)

    def test_video_prompt_keeps_the_photo_rules(self):
        self.assertIn("video", captions.VIDEO_PROMPT)
        self.assertIn("Do not copy out any text, numbers, names or addresses", captions.VIDEO_PROMPT)
        self.assertIn('{"caption": "..."}', captions.VIDEO_PROMPT)

    def test_a_failed_frame_read_gives_no_frames(self):
        import vlm_trash
        for fake in (mock.Mock(side_effect=OSError("bad frame")), mock.Mock(side_effect=ValueError("too big")),
                     mock.Mock(return_value=[])):
            with mock.patch.object(vlm_trash, "video_jpegs", fake):
                self.assertIsNone(captions.video_jpegs("/x/clip.mp4"))
        with mock.patch.object(vlm_trash, "video_jpegs", mock.Mock(return_value=[b"a", b"b"])):
            self.assertEqual(captions.video_jpegs("/x/clip.mp4"), [b"a", b"b"])

    def test_media_jpeg_routes_videos_to_the_frame_sampler(self):
        import vlm_trash
        with mock.patch.object(vlm_trash, "video_jpegs", mock.Mock(return_value=[b"f"])) as vj, \
                mock.patch.object(vlm_trash, "image_jpeg", mock.Mock(return_value=b"p")) as ij:
            self.assertEqual(captions.media_jpeg("/x/clip.MOV"), ([b"f"], captions.VIDEO_PROMPT))
            self.assertEqual(captions.media_jpeg("/x/a.jpg"), (b"p", captions.PROMPT))
        vj.assert_called_once_with("/x/clip.MOV")
        ij.assert_called_once_with("/x/a.jpg")


class Run(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import vlm_trash
        cls.DIGEST = vlm_trash.DIGEST
        cls.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stub)
        cls.host = f"http://127.0.0.1:{cls.srv.server_address[1]}"
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.srv.shutdown()
        cls.srv.server_close()

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="cap-video-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.state = os.path.join(self.d, "state")
        os.makedirs(self.state, mode=0o700)
        self.lib = os.path.join(self.d, "Pictures", "library")
        self.vids = os.path.join(self.d, "Videos", "personal")
        self.log = os.path.join(self.d, "frames.log")
        self.driver = os.path.join(self.d, "drv", "driver.py")
        os.makedirs(os.path.dirname(self.driver))
        with open(self.driver, "w") as f:
            f.write(DRIVER.format(pkg=support.PKG))
        self.env = dict(os.environ, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib, PERSONAL_FOOTAGE=self.vids,
                        MEDIA_INTAKE_CONFIG=support.write_config(os.path.join(self.d, "footage")), HOME=self.d,
                        FAKE_FRAMES_LOG=self.log, http_proxy="http://203.0.113.1:9",
                        HTTP_PROXY="http://203.0.113.1:9", no_proxy="", NO_PROXY="")
        Stub.digest, Stub.requests, Stub.vram = self.DIGEST, [], 1.0
        Stub.reply = lambda body: reply({"caption": "A video of waves" if body["prompt"] == captions.VIDEO_PROMPT
                                         else "A red square"})

    def run_c(self, *args):
        r = subprocess.run([PY, "-I", self.driver, "--host", self.host, *args], env=self.env,
                           capture_output=True, text=True, timeout=300)
        last = r.stdout.strip().splitlines()[-1] if r.stdout.strip() else "{}"
        return r.returncode, json.loads(last) if last.startswith("{") else {}, r.stderr

    def gens(self):
        return [b for b in Stub.requests if "prompt" in b]

    def sampled(self):
        try:
            with open(self.log) as f:
                return f.read().splitlines()
        except FileNotFoundError:
            return []

    # ---- no exiftool needed
    def test_refused_videos_are_never_sampled_or_sent(self):
        ok = clip(os.path.join(self.vids, "2026", "ok.mp4"))
        erased = clip(os.path.join(self.vids, "2026", "erased.mp4"))
        with open(erased, "wb") as f:
            f.write(b"\1" * 80)
        with open(os.path.join(self.state, "erase-log.txt"), "w") as f:
            f.write(f"2026-12-01 sha256:{sha(erased)} size:{os.path.getsize(erased)}\n")
        quar = clip(os.path.join(self.state, "quarantine", "b1", "q.mp4"))
        staged = clip(os.path.join(self.state, "batches", "b1", "raw", "s.mp4"))
        outside = clip(os.path.join(self.d, "elsewhere", "o.mp4"))
        for bad in (erased, quar, staged, outside):
            code, _, err = self.run_c(ok, bad)
            self.assertEqual(code, 3, bad)
            self.assertIn("nothing sent", err)
        self.assertEqual((Stub.requests, self.sampled()), ([], []))
        code, c, _ = self.run_c("--all", "--dry-run")
        self.assertEqual((code, c["refused"], c["todo"]), (0, 1, 1))
        self.assertEqual((Stub.requests, self.sampled()), ([], []))  # a dry run samples nothing

    @NEEDS_EXIFTOOL  # a run with something to do checks for exiftool before any frame is read
    def test_a_failed_frame_read_leaves_the_video_uncaptioned(self):
        broken = clip(os.path.join(self.vids, "2026", "broken.mp4"))
        empty = clip(os.path.join(self.vids, "2026", "empty.mov"))
        code, c, err = self.run_c("--all")
        self.assertEqual((code, c["todo"], c["undecodable"], c.get("captioned", 0)), (0, 2, 2, 0), err)
        self.assertEqual(self.gens(), [])  # never captioned from nothing
        self.assertFalse(os.path.exists(broken + ".xmp") or os.path.exists(empty + ".xmp"))
        self.assertEqual(sorted(self.sampled()), sorted([broken, empty]))
        self.assertIn("2 undecodable", err)
        self.assertNotIn("broken", err)  # counts only, never a name
        code, c, _ = self.run_c("--all", "--dry-run")
        self.assertEqual(c["todo"], 2)  # tried again next run

    # ---- these write sidecars: exiftool (CI)
    @NEEDS_EXIFTOOL
    def test_video_gets_one_caption_from_its_frames_and_is_resumable(self):
        v = clip(os.path.join(self.vids, "2026", "GX010001.MP4"))
        p = img(os.path.join(self.lib, "2026", "a.jpg"))
        before = {f: sha(f) for f in (v, p)}
        code, c, err = self.run_c("--all")
        self.assertEqual((code, c["captioned"], c["todo"]), (0, 2, 2), err)
        self.assertNotIn("waves", err.lower())  # counts only
        self.assertEqual(captions.read(v), {"caption": "A video of waves", "model": "qwen3-vl:2b"})
        self.assertEqual(captions.read(p).get("caption"), "A red square")
        self.assertEqual({f: sha(f) for f in (v, p)}, before, "originals are never written")
        g = {len(b["images"]): b for b in self.gens()}
        self.assertEqual(sorted(g), [1, 2])  # the photo alone; the video's two frames in one request
        self.assertEqual(g[2]["prompt"], captions.VIDEO_PROMPT)
        self.assertEqual((g[2]["model"], g[2]["think"], g[2]["options"]["temperature"]), ("qwen3-vl:2b", False, 0))
        self.assertEqual(Stub.requests[-1], {"model": "qwen3-vl:2b", "keep_alive": 0})
        self.assertEqual(self.sampled(), [v])
        with open(os.path.join(self.state, "captions-progress.json")) as f:
            self.assertIn(v, json.load(f))
        # a second run samples and sends nothing; --redo captions the video again
        Stub.requests = []
        os.remove(self.log)
        code, c, _ = self.run_c("--all")
        self.assertEqual((code, c["todo"], c["already"]), (0, 0, 2))
        self.assertEqual((self.gens(), self.sampled()), ([], []))
        code, c, _ = self.run_c(v, "--redo")
        self.assertEqual((code, c["captioned"]), (0, 1))
        self.assertEqual(self.sampled(), [v])

    @NEEDS_EXIFTOOL
    def test_gpu_check_after_the_first_video(self):
        for i in range(2):
            clip(os.path.join(self.vids, "2026", f"{i}.mp4"))
        Stub.vram = 0.0
        code, c, _ = self.run_c("--all")
        self.assertEqual((code, c["stopped-not-on-gpu"], len(self.gens())), (0, 1, 1))
        self.assertEqual(Stub.requests[-1], {"model": "qwen3-vl:2b", "keep_alive": 0})


if __name__ == "__main__":
    unittest.main()
