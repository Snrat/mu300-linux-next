"""tools/fusion-sign.py: sign a built bundle where the key lives, as a new release."""
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

import test_fusion_bundle as fixtures

TOP = Path(__file__).resolve().parents[1]
SIGN = runpy.run_path(str(TOP / 'tools/fusion-sign.py'))


@unittest.skipUnless(shutil.which('ssh-keygen'), 'needs OpenSSH ssh-keygen')
class SignBuiltBundle(unittest.TestCase):
    # The synthetic model releases of test_fusion_bundle (its tests run there).
    fixture = fixtures.UniversalBundle.fixture

    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix='test-fusion-sign-')
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def keys(self, *names):
        """An allowed-signers file listing NAMES (each key is generated once)."""
        for name in names:
            if not (self.root / name).exists():
                subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', name, '-f', str(self.root / name)],
                               check=True, stdin=subprocess.DEVNULL)
        signers = self.root / ('signers-' + '-'.join(names))
        signers.write_text(''.join(f'{name} namespaces="mu300-fusion-bundle" '
                                   + ' '.join((self.root / (name + '.pub')).read_text().split()[:2]) + '\n'
                                   for name in names))
        return signers

    def built(self, signers):
        # the portable edition: its Python entry checks the signed bundle below
        inputs = {target: self.fixture(target) for target in fixtures.BUNDLE['TARGETS']}
        with patch.dict(fixtures.BUNDLE['sign'].__globals__, {'SIGNERS_FILE': signers}):
            return fixtures.REFERENCE['reference_bundle'](inputs, self.root / 'unsigned.zip', fixtures.VERSION,
                                                          bundler=fixtures.BUNDLE)

    def sign(self, bundle, key, folder):
        catalog = SIGN['extract'](bundle, self.root / folder)
        subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(self.root / key), '-n', 'mu300-fusion-bundle',
                        str(catalog)], check=True, stdin=subprocess.DEVNULL, timeout=60)
        return catalog.with_name(catalog.name + '.sig')

    def test_extract_sign_attach_gives_a_bundle_the_entry_accepts(self):
        signers = self.keys('release')
        bundle = self.built(signers)
        signature = self.sign(bundle, 'release', 'to-sign')
        with patch.dict(SIGN['attach'].__globals__, {'SIGNERS_FILE': signers}):
            output, signer = SIGN['attach'](bundle, signature, self.root / 'signed.zip')
            self.assertEqual(signer, 'release')
            with self.assertRaisesRegex(ValueError, 'not be overwritten'):
                SIGN['attach'](bundle, signature, self.root / 'signed.zip')
            with self.assertRaisesRegex(ValueError, 'already signed'):
                SIGN['attach'](output, signature, self.root / 'twice.zip')
        digest, name = output.with_name(output.name + '.sha256').read_text().split()
        self.assertEqual((digest, name), (fixtures.INSTALL['digest'](output), output.name))
        with ZipFile(bundle) as before, ZipFile(output) as after:
            self.assertEqual(set(after.namelist()) - set(before.namelist()), {'fusion-bundle.json.sig'})
            for member in before.infolist():
                self.assertEqual(after.read(member.filename), before.read(member.filename))
                self.assertEqual(after.getinfo(member.filename).external_attr, member.external_attr)
            after.extractall(self.root / 'signed')
        _, signer = fixtures.INSTALL['prepare'](self.root / 'signed', 'u30pro', self.root / 'installer')
        self.assertEqual(signer, 'release')

    def test_a_key_the_bundle_does_not_list_is_refused(self):
        # Built while only "release" was listed: a signature by "later" would fail in the bundle's own entry.
        bundle = self.built(self.keys('release'))
        signers = self.keys('release', 'later')
        signature = self.sign(bundle, 'later', 'later-sign')
        with patch.dict(SIGN['attach'].__globals__, {'SIGNERS_FILE': signers}), \
                self.assertRaisesRegex(ValueError, 'rebuild'):
            SIGN['attach'](bundle, signature, self.root / 'later.zip')
        self.assertFalse((self.root / 'later.zip').exists())
        self.keys('outsider')
        signature = self.sign(bundle, 'outsider', 'outsider-sign')
        with patch.dict(SIGN['attach'].__globals__, {'SIGNERS_FILE': signers}), \
                self.assertRaisesRegex(ValueError, 'not an allowed'):
            SIGN['attach'](bundle, signature, self.root / 'outsider.zip')
        self.assertFalse((self.root / 'outsider.zip').exists())


if __name__ == '__main__':
    unittest.main()
