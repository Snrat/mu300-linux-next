"""Validate publication and recovery of a single native Pro package."""
import hashlib
from pathlib import Path
import runpy
import tempfile
import unittest
import zipfile

import helpers  # noqa: F401  (puts the shared tests on sys.path)
import test_build_release as fixtures  # the shared build test: its archive fixture

TOP = Path(__file__).resolve().parents[1]  # this platform directory
publish = runpy.run_path(str(TOP/'tools/u30pro-package.py'))['publish_archive']


class Publish(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.candidate = self.root/'u30pro.zip.pending'
        self.output = self.root/'u30pro.zip'
        self.checksum = self.root/'u30pro.zip.sha256'
        fixtures.Archives().fixture(self.candidate, windows=True)

    def test_publishes_verified_archive_with_matching_checksum(self):
        before = self.candidate.read_bytes()
        wanted = hashlib.sha256(before).hexdigest()
        self.assertEqual(publish(self.candidate, self.output, windows=True), wanted)
        self.assertEqual(self.output.read_bytes(), before)
        self.assertEqual(self.checksum.read_text(), wanted+'  u30pro.zip\n')
        self.assertFalse(self.candidate.exists())

    def test_corrupt_candidate_is_kept_for_diagnosis(self):
        fixtures.Archives().fixture(self.candidate, windows=True, corrupt=True)
        with self.assertRaisesRegex(ValueError, 'checksum mismatch'):
            publish(self.candidate, self.output, windows=True)
        self.assertTrue(self.candidate.exists())
        self.assertFalse(self.output.exists())

    def test_unknown_files_are_rejected_before_publication(self):
        with zipfile.ZipFile(self.candidate, 'a') as archive:
            archive.writestr('unrecorded.txt', b'extra')
        with self.assertRaisesRegex(ValueError, 'Incomplete ZIP checksums'):
            publish(self.candidate, self.output, windows=True)
        self.assertFalse(self.output.exists())

    def test_existing_checksum_is_preserved_and_candidate_remains_pending(self):
        self.checksum.write_text('existing\n')
        with self.assertRaises(FileExistsError):
            publish(self.candidate, self.output, windows=True)
        self.assertEqual(self.checksum.read_text(), 'existing\n')
        self.assertTrue(self.candidate.exists())
        self.assertFalse(self.output.exists())


if __name__ == '__main__':
    unittest.main()
