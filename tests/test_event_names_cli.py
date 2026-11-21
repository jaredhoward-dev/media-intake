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

INTAKE = os.path.join(support.PKG, "intake.py")
PY = sys.executable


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


class EventNamesCLI(unittest.TestCase):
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

    def intake(self, *args, code=0):
        r = subprocess.run([PY, "-I", INTAKE, *args], env=self.env, capture_output=True, text=True,
                           stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(r.returncode, code, f"{args}\n{r.stdout}\n{r.stderr}")
        return r.stdout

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


if __name__ == "__main__":
    unittest.main()
