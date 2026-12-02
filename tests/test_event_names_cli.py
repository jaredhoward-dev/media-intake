#!/usr/bin/env python3
"""Event display names and the CLI: every command that can take an event's last file (trash, forget's erase,
sweep-erased, near-duplicates moved by erase, tag with another event) drops that event's display name from
<state>/event-names.json, so an event made again later shows its default name (docs/gallery.md, Events).

  python3 -I -m unittest discover -s tests -p test_event_names_cli.py

Synthetic only: random bytes stand in for videos, sidecars are plain XMP text (no exiftool), in a throwaway
HOME. gio and localsearch are off (tests/support.py).
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config)
import library_lock  # noqa: E402  (WAIT_ENV, FD_ENV, EX_TEMPFAIL)
from test_intake import pattern, save_jpg  # noqa: E402  (helpers only; no test class is imported)

INTAKE = os.path.join(support.PKG, "intake.py")
PY = sys.executable
HAVE_EXIFTOOL = shutil.which("exiftool") is not None
HOLDER = ("import sys\nsys.path.insert(0, sys.argv[1])\nimport library_lock\n"
          "fd = library_lock.acquire('a test holder')\nprint('held', flush=True)\nsys.stdin.read()\n")


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def write(p, data):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "wb") as f:
        f.write(data)
    return p


def xmp(p, events=(), xevent=None):
    """p's sidecar as plain XMP text: Event|<e> for each of events, XMP-iptcExt:Event with xevent."""
    li = "".join(f"<rdf:li>Event|{e}</rdf:li>" for e in events)
    ev = f"<Iptc4xmpExt:Event>{xevent}</Iptc4xmpExt:Event>" if xevent else ""
    write(p + ".xmp", ("<?xpacket begin='﻿' id='W5M0MpCehiHzreSzNTczkc9d'?>\n"
                       "<x:xmpmeta xmlns:x='adobe:ns:meta/'>\n"
                       "<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'>\n"
                       "<rdf:Description rdf:about='' xmlns:lr='http://ns.adobe.com/lightroom/1.0/' "
                       "xmlns:Iptc4xmpExt='http://iptc.org/std/Iptc4xmpExt/2008-02-29/'>\n"
                       f"<lr:hierarchicalSubject><rdf:Bag>{li}</rdf:Bag></lr:hierarchicalSubject>{ev}\n"
                       "</rdf:Description>\n</rdf:RDF>\n</x:xmpmeta>\n<?xpacket end='w'?>\n").encode())


class Library(unittest.TestCase):
    """A throwaway library: hike (one video), picnic (two), and display names for them and for gone."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="intake-event-names-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.home = os.path.join(self.tmp, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.lib = os.path.join(self.home, "Pictures/library")
        self.vids = os.path.join(self.home, "Videos/personal")
        footage = os.path.join(self.home, "Videos/demo-footage")
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                        PERSONAL_FOOTAGE=self.vids, MEDIA_INTAKE_CONFIG=support.write_config(footage))
        self.env.pop(library_lock.FD_ENV, None)
        for d in (self.state, self.lib, self.vids, os.path.join(footage, "originals")):
            os.makedirs(d, mode=0o700, exist_ok=True)
        V = lambda *p: os.path.join(self.vids, *p)  # noqa: E731
        self.hike = write(V("2026/2026-10/hike.mp4"), os.urandom(3000))
        self.picnic = [write(V("2026/2026-09/picnic-1.mp4"), os.urandom(3001)),
                       write(V("2026/2026-09/picnic-2.mp4"), os.urandom(3002))]
        xmp(self.hike, ["hike"])
        for p in self.picnic:
            xmp(p, ["picnic"])
        r = subprocess.run([PY, "-I", "-c", "import sys; sys.path.insert(0, sys.argv[1]); import intake, gallery; "
                            "print(gallery.library_key(intake.LIB_ROOTS))", support.PKG],
                           env=self.env, capture_output=True, text=True, check=True)
        self.key = r.stdout.strip()
        # "gone" has no file already (emptied by hand): no command here took its last file, so it stays
        self.names({"hike": "Mountain walk", "picnic": "Lunch outside", "gone": "Old one"})

    def names(self, mine=None):
        p = os.path.join(self.state, "event-names.json")
        if mine is not None:
            with open(p, "w", encoding="utf-8") as f:
                json.dump({"version": 1, "libraries": {self.key: mine, "other-library": {"hike": "Theirs"}}}, f)
            return mine
        with open(p, encoding="utf-8") as f:
            libs = json.load(f)["libraries"]
        self.assertEqual(libs["other-library"], {"hike": "Theirs"}, "another library's names are never touched")
        return libs.get(self.key, {})

    def intake(self, *args, code=0, env=None):
        r = subprocess.run([PY, "-I", INTAKE, *args], env=env or self.env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(r.returncode, code, f"{args}\n{r.stdout}\n{r.stderr}")
        return r.stdout

class EventNamesCLI(Library):
    def test_trash_of_an_events_last_file_drops_its_name(self):
        out = self.intake("trash", self.hike)  # dry run: nothing deleted, no name dropped
        self.assertIn("would trash 1 files", out)
        self.assertEqual(set(self.names()), {"hike", "picnic", "gone"})
        out = self.intake("trash", self.hike, self.picnic[0], "--yes")
        self.assertIn("event display names dropped: 1", out)
        self.assertEqual(self.names(), {"picnic": "Lunch outside", "gone": "Old one"},
                         "picnic keeps a file; gone was emptied by no command here")
        self.intake("trash", self.picnic[1], "--yes")
        self.assertEqual(self.names(), {"gone": "Old one"})

    def test_forget_erase_drops_the_name(self):
        self.intake("forget", self.hike, "--yes")
        self.assertFalse(os.path.lexists(self.hike))
        self.assertEqual(set(self.names()), {"picnic", "gone"})

    def test_an_event_named_only_by_xmp_iptcext_event(self):
        xmp(self.hike, xevent="hike")
        self.intake("trash", self.hike, "--yes")
        self.assertEqual(set(self.names()), {"picnic", "gone"})

    def test_the_same_event_elsewhere_in_the_library_keeps_the_name(self):
        other = write(os.path.join(self.lib, "2026/2026-10/hike.jpg"), os.urandom(2000))
        xmp(other, ["hike"])
        self.intake("trash", self.hike, "--yes")
        self.assertEqual(set(self.names()), {"hike", "picnic", "gone"})

    def test_a_missing_library_folder_keeps_every_name(self):
        """A project folder on an unplugged drive may hold the event's other files: nothing is dropped."""
        shutil.rmtree(os.path.join(self.home, "Videos/demo-footage/originals"))
        out = self.intake("trash", self.hike, "--yes")
        self.assertIn("event display names kept", out)
        self.assertEqual(set(self.names()), {"hike", "picnic", "gone"})

    def test_sweep_erased_drops_the_name_of_a_swept_library_copy(self):
        data = os.urandom(4096)
        with open(os.path.join(self.state, "erase-log.txt"), "a") as f:
            f.write(f"2026-11-16 10:00 b1 sha256:{hashlib.sha256(data).hexdigest()} size:{len(data)}\n")
        copy = write(os.path.join(self.vids, "2026/2026-08/clip.mp4"), data)  # filed by hand, not in the index
        xmp(copy, ["beach"])
        self.names({"beach": "Seaside", "hike": "Mountain walk"})
        self.intake("sweep-erased")  # dry run
        self.assertEqual(set(self.names()), {"beach", "hike"})
        self.intake("sweep-erased", "--yes")
        self.assertFalse(os.path.lexists(copy))
        self.assertEqual(self.names(), {"hike": "Mountain walk"})

    # main()'s try/finally: a run that deletes and then exits 1 still drops; one refused first drops nothing

    def test_a_run_that_exits_1_after_its_delete_still_drops_the_name(self):
        outside = write(os.path.join(self.home, "Downloads/x.mp4"), os.urandom(100))
        out = self.intake("trash", self.hike, outside, "--yes", code=1)  # the outside file is refused
        self.assertFalse(os.path.lexists(self.hike))
        self.assertIn("event display names dropped: 1", out)
        self.assertEqual(set(self.names()), {"picnic", "gone"})

    def test_an_unconfirmed_forget_drops_nothing(self):
        self.intake("forget", self.hike, code=1)  # asks for ERASE; no answer on stdin
        self.assertTrue(os.path.isfile(self.hike))
        self.assertEqual(set(self.names()), {"hike", "picnic", "gone"})

    def test_a_busy_library_lock_drops_nothing(self):
        holder = subprocess.Popen([PY, "-I", "-c", HOLDER, support.PKG], env=self.env, stdin=subprocess.PIPE,
                                  stdout=subprocess.PIPE, text=True)
        self.addCleanup(holder.wait, 30)
        self.addCleanup(holder.stdout.close)
        self.addCleanup(holder.stdin.close)
        self.assertEqual(holder.stdout.readline().strip(), "held")
        self.intake("trash", self.hike, "--yes", code=library_lock.EX_TEMPFAIL,
                    env=dict(self.env, **{library_lock.WAIT_ENV: "0"}))
        self.assertTrue(os.path.isfile(self.hike))
        self.assertEqual(set(self.names()), {"hike", "picnic", "gone"})

    # live_events can't tell: every name is kept

    def test_an_unreadable_subfolder_keeps_every_name(self):
        if os.geteuid() == 0:
            self.skipTest("root reads any folder")
        locked = os.path.join(self.lib, "2025")
        write(os.path.join(locked, "x.jpg"), os.urandom(100))
        os.chmod(locked, 0)
        self.addCleanup(os.chmod, locked, 0o700)
        out = self.intake("trash", self.hike, "--yes")
        self.assertIn("event display names kept", out)
        self.assertEqual(set(self.names()), {"hike", "picnic", "gone"})

    def test_a_symlinked_folder_keeps_every_name(self):
        """Its files may be the event's other members (the gallery never lists them either)."""
        elsewhere = os.path.join(self.tmp, "elsewhere")
        os.makedirs(elsewhere)
        os.symlink(elsewhere, os.path.join(self.lib, "linked"))
        out = self.intake("trash", self.hike, "--yes")
        self.assertIn("event display names kept", out)
        self.assertEqual(set(self.names()), {"hike", "picnic", "gone"})

    # event-names.json itself

    def test_a_read_only_names_file_is_still_rewritten(self):
        """The write is a temp file then a rename, so a 0400 file (in a writable state folder) is replaced."""
        p = os.path.join(self.state, "event-names.json")
        os.chmod(p, 0o400)
        out = self.intake("trash", self.hike, "--yes")
        self.assertIn("event display names dropped: 1", out)
        self.assertEqual(set(self.names()), {"picnic", "gone"})

    def test_a_corrupt_names_file_is_left_as_it_is(self):
        p = os.path.join(self.state, "event-names.json")
        with open(p, "w") as f:
            f.write("{not json")
        out = self.intake("trash", self.hike, "--yes")  # exit 0: the trash itself went through
        self.assertFalse(os.path.lexists(self.hike))
        self.assertIn("event display names not dropped: event-names.json in the state folder could not be read", out)
        with open(p) as f:
            self.assertEqual(f.read(), "{not json", "an unreadable file is never overwritten")


@unittest.skipUnless(HAVE_EXIFTOOL, "tag-files writes sidecars with exiftool")
class RetagDropsTheOldEventsName(Library):
    """tag-files --event: a file given another event may leave its old event empty."""

    def setUp(self):
        super().setUp()
        L = lambda *p: os.path.join(self.lib, "2026/2026-07", *p)  # noqa: E731
        self.a1, self.b1 = L("a1.jpg"), L("b1.jpg")
        self.c = [L("c1.jpg"), L("c2.jpg")]
        self.d1 = L("d1.jpg")
        for i, (p, ev) in enumerate(((self.a1, "alpha"), (self.b1, "beta"), (self.c[0], "gamma"),
                                     (self.c[1], "gamma"), (self.d1, "delta"))):
            save_jpg(pattern(20 + i, (200, 150)), p, "2026:07:01 10:00:00")
            xmp(p, [ev])
        self.shas = {p: sha(p) for p in (self.a1, self.b1, *self.c, self.d1)}
        self.names({e: e.title() + " days" for e in ("alpha", "beta", "gamma", "delta")})

    def test_retag(self):
        out = self.intake("tag-files", self.a1, "--event", "beta", "--no-labels")
        self.assertIn("event display names dropped: 1", out)
        self.assertEqual(set(self.names()), {"beta", "gamma", "delta"}, "alpha emptied; beta keeps its name")
        self.intake("tag-files", self.c[0], "--event", "beta", "--no-labels")
        self.assertEqual(set(self.names()), {"beta", "gamma", "delta"}, "c2 is still in gamma")
        out = self.intake("tag-files", self.d1, "--event", "delta", "--no-labels")
        self.assertNotIn("event display names dropped", out)
        self.assertEqual(set(self.names()), {"beta", "gamma", "delta"}, "the same event again drops nothing")
        self.assertEqual({p: sha(p) for p in self.shas}, self.shas, "originals are never written")


class NearDuplicateMovedByErase(Library):
    """erase moves a library near-duplicate of an erased photo into quarantine/near-<batch>, sidecar and all:
    it may have been its event's last file (tests/test_near_chains.py's setup)."""
    B = "2026-11-13-near"

    def quarantine(self):
        rel = "DCIM/s.jpg"
        p = os.path.join(self.state, "quarantine", self.B, rel)
        save_jpg(pattern(6).resize((800, 600)), p, quality=50)
        with open(os.path.join(self.state, "quarantine", self.B, "quarantine.json"), "w") as f:
            json.dump({rel: dict(reasons=["nudity"], sha=sha(p), size=os.path.getsize(p), dst=None)}, f)
        self.near = os.path.join(self.lib, "2026/2026-06/copy.jpg")
        save_jpg(pattern(6).resize((900, 675)), self.near, quality=60)
        xmp(self.near, ["beach"])
        self.names({"beach": "Seaside", "hike": "Mountain walk"})

    def erase(self, *extra, code=0):
        return self.intake("erase", self.B, *extra, code=code)

    def test_the_events_last_file_moved_drops_its_name(self):
        self.quarantine()
        self.erase(code=1)  # no --yes: asks for ERASE, gets no answer, changes nothing
        self.assertTrue(os.path.isfile(self.near))
        self.assertEqual(set(self.names()), {"beach", "hike"})
        out = self.erase("--yes")
        self.assertFalse(os.path.lexists(self.near), "moved to quarantine")
        self.assertTrue(os.path.isfile(os.path.join(self.state, "quarantine", "near-" + self.B,
                                                    os.path.relpath(self.near, self.home) + ".xmp")))
        self.assertIn("event display names dropped: 1", out)
        self.assertEqual(self.names(), {"hike": "Mountain walk"})

    def test_another_member_left_keeps_the_name(self):
        self.quarantine()
        other = os.path.join(self.lib, "2026/2026-06/other.jpg")
        save_jpg(pattern(9, (300, 400)), other, quality=80)
        xmp(other, ["beach"])
        self.erase("--yes")
        self.assertFalse(os.path.lexists(self.near))
        self.assertTrue(os.path.isfile(other))
        self.assertEqual(set(self.names()), {"beach", "hike"})


if __name__ == "__main__":
    unittest.main()
