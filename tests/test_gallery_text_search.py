#!/usr/bin/env python3
"""The gallery's Text in photos search (gallery.py: App.text_hits) and the code it shares with search --text
(text_search.py).

  python3 -I -m unittest discover -s tests -p test_gallery_text_search.py

Synthetic only: random bytes stand in for photos (nothing here decodes them), the text index gets its rows
from ocr_index.add, captions are hand-written sidecars. The gallery part runs in a child Python with a
throwaway HOME, state folder and library; it builds App and calls listing, and never starts a server.
"""
import hashlib, json, os, shutil, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import support  # noqa: E402  (hermetic config; puts media_intake on sys.path)
import captions  # noqa: E402
import ocr_index  # noqa: E402
import text_search  # noqa: E402

PY = sys.executable
SEMANTIC = os.path.join(support.PKG, "semantic.py")

# The gallery, in a child: scan the library, then print {"items": [names], ...} for each filter set in argv[1].
CHILD = r'''
import json, os, sys
sys.path.insert(0, {pkg!r})
import gallery
items, _ = gallery.scan_library()
app = gallery.App(items)
app.check_text()
out = []
for f in json.loads(sys.argv[1]):
    gone = f.pop("_gone", None)
    for it in app.items:
        it["gone"] = os.path.basename(it["path"]) == gone
    r = app.listing(f)
    m = app.matching(f)
    out.append(dict(items=[os.path.basename(app.items[i["id"]]["path"]) for i in r["items"]], note=r["note"],
                    ranked=r["ranked"], total=r["total"], matching=sorted(i["id"] for i in m["items"]),
                    ids=sorted(i["id"] for i in r["items"])))
print(json.dumps(out))
'''


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def caption(path, text):
    """A sidecar holding a local caption, as captions.py writes it (element form)."""
    with open(path + ".xmp", "w") as f:
        f.write("<?xpacket begin='' id='W5M0MpCehiHzreSzNTczkc9d'?>\n<x:xmpmeta xmlns:x='adobe:ns:meta/'>"
                "<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'>"
                f"<rdf:Description rdf:about='' xmlns:mi='{captions.NS_URI}'>"
                f"<mi:Caption>{text}</mi:Caption><mi:CaptionModel>qwen3-vl:2b</mi:CaptionModel>"
                "</rdf:Description></rdf:RDF></x:xmpmeta>\n<?xpacket end='w'?>")


class Base(unittest.TestCase):
    """A library of five photos: two whose kept text says "receipt", one whose caption does, one erased and one
    trashed whose text and caption say it too."""

    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="gallery-text-")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.home = os.path.join(self.d, "home")
        self.state = os.path.join(self.home, ".local/share/media-intake")
        self.lib = os.path.join(self.home, "Pictures/library")
        os.makedirs(self.state, mode=0o700)
        self.env = dict(os.environ, HOME=self.home, MEDIA_INTAKE_STATE=self.state, PHOTO_LIBRARY=self.lib,
                        PERSONAL_FOOTAGE=os.path.join(self.home, "Videos/personal"),
                        MEDIA_INTAKE_CONFIG=support.write_config(os.path.join(self.home, "Videos/demo-footage")))
        self.env.pop("MEDIA_REVIEW_INTAKE", None)
        folder = os.path.join(self.lib, "2026/2026-11")
        os.makedirs(folder)
        self.p = {}
        for n in ("shop.jpg", "cafe.jpg", "cap.jpg", "erased.jpg", "trashed.jpg", "plain.jpg"):
            self.p[n] = os.path.join(folder, n)
            with open(self.p[n], "wb") as f:
                f.write(os.urandom(256))
        S = {n: sha(p) for n, p in self.p.items()}
        self.S = S
        ocr_index.add([(S["shop.jpg"], 256, "RECEIPT total 4.20 receipt"), (S["cafe.jpg"], 256, "Cafe receipt"),
                       (S["erased.jpg"], 256, "receipt receipt receipt"),
                       (S["trashed.jpg"], 256, "receipt receipt receipt"), (S["plain.jpg"], 256, "platform 9")],
                      self.state)
        caption(self.p["cap.jpg"], "A paper receipt on a table")
        caption(self.p["trashed.jpg"], "A receipt")
        caption(self.p["erased.jpg"], "A receipt")
        with open(os.path.join(self.state, "index.json"), "w") as f:
            json.dump({p: {"sha": S[n], "size": 256} for n, p in self.p.items()}, f)
        # flagged since their text was kept: one erased, one trashed (still on disk, so only the record hides it)
        with open(os.path.join(self.state, "erase-log.txt"), "w") as f:
            f.write(f"2026-11-20 10:00 b1 sha256:{S['erased.jpg']} size:256\n")
        with open(os.path.join(self.state, "trashed.json"), "w") as f:
            json.dump({S["trashed.jpg"]: 256}, f)


class Find(Base):
    """text_search.find: what search --text and the gallery both run."""

    def test_text_and_captions_best_first_never_flagged_or_trashed(self):
        got = text_search.find("receipt", self.state)
        self.assertEqual(got, [(2.0, self.p["shop.jpg"]), (1.0, self.p["cafe.jpg"]), (1.0, self.p["cap.jpg"])])
        self.assertEqual(text_search.find("paper rec", self.state), [(2.0, self.p["cap.jpg"])],
                         "a caption alone matches, every word, from the start of a word")
        self.assertEqual(text_search.find("ceipt", self.state), [])
        self.assertEqual(text_search.find(" !! ", self.state), [], "no word: nothing")
        self.assertEqual(text_search.find("receipt", self.state, keep=lambda p: "cafe" in p),
                         [(1.0, self.p["cafe.jpg"])])

    def test_a_file_gone_from_disk_never_matches(self):
        os.remove(self.p["shop.jpg"])
        self.assertNotIn(self.p["shop.jpg"], [p for _, p in text_search.find("receipt", self.state)])

    def test_unreadable_index_raises(self):
        with open(ocr_index.db_path(self.state), "wb") as f:
            f.write(b"not a database" * 100)
        with self.assertRaises(text_search.Unreadable):
            text_search.find("receipt", self.state)

    def test_search_text_machine_lines_unchanged(self):
        """search --text prints the same matches, as the score-and-path lines it always did."""
        r = subprocess.run([PY, "-I", SEMANTIC, "search", "--text", "receipt", "--format", "machine"], env=self.env,
                           capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.splitlines(), [f"2.000  {self.p['shop.jpg']}", f"1.000  {self.p['cafe.jpg']}",
                                                 f"1.000  {self.p['cap.jpg']}"])


class Gallery(Base):
    """App.listing with Text in photos on (qtext): the gallery's search box over the text index and captions."""

    def run_gallery(self, *filters):
        r = subprocess.run([PY, "-I", "-c", CHILD.format(pkg=support.PKG), json.dumps(list(filters))], env=self.env,
                           capture_output=True, text=True, timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout.splitlines()[-1])

    def test_text_in_photos_lists_search_text_matches_ranked(self):
        on, off = self.run_gallery({"q": "receipt", "qtext": "1"}, {"q": "receipt"})
        self.assertEqual(on["items"], ["shop.jpg", "cafe.jpg", "cap.jpg"], "search --text's order, best first")
        self.assertTrue(on["ranked"])
        self.assertEqual(on["note"], "Text in photos: receipt")
        self.assertEqual(on["matching"], on["ids"], "Select all N matching takes the same items")
        # off: the search box as before (no venv here: tag and file-name matches), which never reads the text
        self.assertEqual(off["items"], [])
        self.assertNotEqual(off["note"], on["note"])

    def test_flagged_trashed_and_gone_never_listed(self):
        on, gone, cap = self.run_gallery({"q": "receipt", "qtext": "1"},
                                         {"q": "receipt", "qtext": "1", "_gone": "shop.jpg"},
                                         {"q": "a receipt", "qtext": "1"})
        for r in (on, gone, cap):
            self.assertNotIn("erased.jpg", r["items"])
            self.assertNotIn("trashed.jpg", r["items"])
        self.assertEqual(gone["items"], ["cafe.jpg", "cap.jpg"], "an item gone since the start is dropped")
        self.assertEqual(cap["items"], ["cap.jpg"], "the trashed and erased photos' captions never match")

    def test_other_filters_still_apply(self):
        (r,) = self.run_gallery({"q": "receipt", "qtext": "1", "kind": "video"})
        self.assertEqual((r["items"], r["total"]), ([], 0))

    def test_unreadable_index_says_so(self):
        with open(ocr_index.db_path(self.state), "wb") as f:
            f.write(b"not a database" * 100)
        (r,) = self.run_gallery({"q": "receipt", "qtext": "1"})
        self.assertEqual(r["items"], [])
        self.assertIn("text index can't be read", r["note"])


if __name__ == "__main__":
    unittest.main()
