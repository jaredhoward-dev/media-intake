"""live_photos.refusal_message: the count and its verb agree for one file and for many."""
import os, sys, unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "media_intake"))
import live_photos  # noqa: E402


class MessageTest(unittest.TestCase):
    def test_one_file(self):
        msg = live_photos.refusal_message([("/l/IMG_1.HEIC", "/l/IMG_1.MOV")], "trashing")
        self.assertIn("not trashing anything: 1 file named here is half of an iPhone Live Photo", msg)
        self.assertNotIn("files are", msg)
        self.assertNotIn("of these files", msg)

    def test_one_file_with_two_partners_counts_once(self):
        msg = live_photos.refusal_message([("/l/IMG_1.MOV", "/l/IMG_1.HEIC"), ("/l/IMG_1.MOV", "/l/IMG_1.JPG")],
                                          "erasing")
        self.assertIn("1 file named here is half", msg)

    def test_many_files(self):
        hits = [("/l/IMG_1.HEIC", "/l/IMG_1.MOV"), ("/l/IMG_2.HEIC", "/l/IMG_2.MOV")]
        msg = live_photos.refusal_message(hits, "trashing", "--split-live-photo")
        self.assertIn("2 files named here are each half of an iPhone Live Photo", msg)
        self.assertIn("IMG_2.HEIC goes with /l/IMG_2.MOV", msg)


if __name__ == "__main__":
    unittest.main()
