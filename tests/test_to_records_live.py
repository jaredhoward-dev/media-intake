#!/usr/bin/env python3
"""to-records and iPhone Live Photos: --finish refuses to erase one held half while the other half stays in the
library (as forget and erase do), and the hand-off names that other half while still copying the half named.

  python3 -I -m unittest discover -s tests -p test_to_records_live.py

Random bytes with media extensions in a throwaway HOME; never real media.
"""
import hashlib, json, os, sys, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_to_records  # noqa: E402
from test_to_records import write  # noqa: E402


def sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


class Live(unittest.TestCase):
    T = test_to_records.ToRecords  # its throwaway HOME and helpers, without running its own tests again
    setUp, run_cli, handoffs = T.setUp, T.run_cli, T.handoffs

    def pair(self, still_quarantined=False):
        month = os.path.join(self.lib, "2026/2026-11")
        mov = write(os.path.join(month, "IMG_1.MOV"), os.urandom(4000))
        heic_dst = os.path.join(month, "IMG_1.HEIC")
        b = os.path.join(self.state, "batches", "b1")
        os.makedirs(b)
        rows = [dict(rel="DCIM/IMG_1.HEIC", action="file", dst=heic_dst, lib_dst=heic_dst, live_pair="DCIM/IMG_1.MOV"),
                dict(rel="DCIM/IMG_1.MOV", action="file", dst=mov, lib_dst=mov, live_pair="DCIM/IMG_1.HEIC")]
        with open(os.path.join(b, "plan.json"), "w") as f:
            json.dump(rows, f)
        if not still_quarantined:
            return write(heic_dst, os.urandom(3000)), mov
        data = os.urandom(3000)
        quar = os.path.join(self.state, "quarantine", "b1")
        q = write(os.path.join(quar, "DCIM/IMG_1.HEIC"), data)
        with open(os.path.join(quar, "quarantine.json"), "w") as f:
            json.dump({"DCIM/IMG_1.HEIC": dict(reasons=["id-barcode"], sha=hashlib.sha256(data).hexdigest(),
                                               size=len(data), dst=heic_dst)}, f)
        return q, mov

    def test_finish_refuses_one_library_half_and_split_erases_only_it(self):
        heic, mov = self.pair()
        out = self.run_cli(heic, "--yes")
        self.assertIn("IMG_1.HEIC is half of an iPhone Live Photo", out)
        self.assertIn("IMG_1.MOV", out, "the hand-off names the other half")
        out = self.run_cli("--finish", "--backup-verified", "--yes", code=1)
        self.assertIn("1 file named here is half of an iPhone Live Photo", out)
        self.assertIn("IMG_1.HEIC goes with " + mov, out)
        self.assertTrue(os.path.isfile(heic) and os.path.isfile(mov), "nothing erased")
        self.assertEqual(len(self.handoffs()), 1, "still held")
        self.run_cli("--finish", "--backup-verified", "--yes", "--split-live-photo", "--no-wipe-free")
        self.assertFalse(os.path.exists(heic))
        self.assertTrue(os.path.isfile(mov), "--split-live-photo keeps the other half")

    def test_copying_one_half_copies_names_the_partner_and_changes_no_original(self):
        heic, mov = self.pair()
        before = {p: sha(p) for p in (heic, mov)}
        out = self.run_cli(heic, "--yes")
        self.assertIn("IMG_1.HEIC is half of an iPhone Live Photo; its other half", out)
        self.assertIn("IMG_1.MOV", out)
        copy = os.path.join(self.inbox, "IMG_1.HEIC")
        self.assertTrue(os.path.isfile(copy), "the note never stops the copy")
        self.assertEqual(sha(copy), before[heic])
        self.assertFalse(os.path.exists(os.path.join(self.inbox, "IMG_1.MOV")), "only the half named is copied")
        self.assertEqual({p: sha(p) for p in (heic, mov)}, before, "both originals unchanged")
        self.assertEqual(len(self.handoffs()), 1)

    def test_both_halves_handed_over_finish_together(self):
        heic, mov = self.pair()
        self.run_cli(heic, mov, "--yes")
        out = self.run_cli("--finish", "--backup-verified")
        self.assertIn("dry run: would erase 2 held originals", out)

    def test_a_held_quarantined_half_is_refused_while_its_partner_is_filed(self):
        q, mov = self.pair(still_quarantined=True)
        self.run_cli(q, "--yes")
        out = self.run_cli("--finish", "--backup-verified", code=1)
        self.assertIn("IMG_1.HEIC goes with " + mov, out)
        self.assertIn("1 file named here is half", out)
        held = os.path.join(self.state, "quarantine", "records-held", "IMG_1.HEIC")
        self.assertTrue(os.path.isfile(held), "still held")


if __name__ == "__main__":
    unittest.main()
