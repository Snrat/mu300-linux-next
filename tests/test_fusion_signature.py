"""installer/backend/fusion_signature.py: Ed25519 (RFC 8032) and SSH signatures of Fusion releases."""
from datetime import datetime, timezone
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
SIG = runpy.run_path(str(TOP / 'installer/backend/fusion_signature.py'))

# A throwaway test key (not a release key): ssh-keygen -Y sign -n mu300-fusion-bundle of MESSAGE.
KEY = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIJYh7cG5+Cm+OGe3QQJMyzuW2bqkQv+3GE0bLgXnV4nO'
OTHER = 'ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIOQ0K54RSBT6FrHA17PjwRVzGdpAAsl9ZtbiC6cA9iR0'
MESSAGE = b'{"format": 2, "fixture": true}\n'
SIGNATURE = '''-----BEGIN SSH SIGNATURE-----
U1NIU0lHAAAAAQAAADMAAAALc3NoLWVkMjU1MTkAAAAgliHtwbn4Kb44Z7dBAkzLO5bZuq
RC/7cYTRsuBedXic4AAAATbXUzMDAtZnVzaW9uLWJ1bmRsZQAAAAAAAAAGc2hhNTEyAAAA
UwAAAAtzc2gtZWQyNTUxOQAAAECj3qZjpkYJeOgp1ibgF0MMEoL0gWsSS1VoyTWNrSh+OO
zOTZjqQmE5JGg1T12zOwyWgSCHd1SPFG5OqeMJrF0L
-----END SSH SIGNATURE-----
'''
SIGNERS = 'fusion-test namespaces="mu300-fusion-bundle" ' + KEY + '\n'


class Ed25519(unittest.TestCase):
    def test_rfc8032_vectors(self):
        cases = [  # RFC 8032 section 7.1, tests 1 and 2
            ('d75a980182b10ab7d54bfed3c964073a0ee172f3daa62325af021a68f707511a', '',
             'e5564300c360ac729086e2cc806e828a84877f1eb8e5d974d873e06522490155'
             '5fb8821590a33bacc61e39701cf9b46bd25bf5f0595bbe24655141438e7a100b'),
            ('3d4017c3e843895a92b70aa74d1b7ebc9c982ccf2ec4968cc0cd55f12af4660c', '72',
             '92a009a9f0d4cab8720e820b5f642540a2b27b5416503f8fb3762223ebdb69da'
             '085ac1e43e15996e458f3613d0f11d8c387b2eaeb4302aeeb00d291612bb0c00'),
        ]
        for public, message, signature in cases:
            public, message, signature = (bytes.fromhex(x) for x in (public, message, signature))
            self.assertTrue(SIG['ed25519_verify'](public, message, signature))
            self.assertFalse(SIG['ed25519_verify'](public, message + b'x', signature))
            bad = bytearray(signature)
            bad[0] ^= 1
            self.assertFalse(SIG['ed25519_verify'](public, message, bytes(bad)))
        # s at or above the group order is refused (no malleable signatures).
        public, signature = bytes.fromhex(cases[0][0]), bytearray(bytes.fromhex(cases[0][2]))
        signature[32:] = (int.from_bytes(signature[32:], 'little') + SIG['L']).to_bytes(32, 'little')
        self.assertFalse(SIG['ed25519_verify'](public, b'', bytes(signature)))


class SshSignature(unittest.TestCase):
    def test_a_listed_key_signed_this_file(self):
        self.assertEqual(SIG['verify'](MESSAGE, SIGNATURE, SIGNERS), 'fusion-test')

    def test_changed_file_other_purpose_and_unlisted_key_are_refused(self):
        for args, error in [((MESSAGE + b' ', SIGNATURE, SIGNERS), 'does not match'),
                            ((MESSAGE, SIGNATURE, SIGNERS, 'mu300-fusion-other'), 'another purpose'),
                            ((MESSAGE, SIGNATURE, 'other ' + OTHER + '\n'), 'not an allowed'),
                            ((MESSAGE, SIGNATURE, 'fusion-test namespaces="file" ' + KEY + '\n'), 'not an allowed'),
                            ((MESSAGE, SIGNATURE, '# no keys yet\n'), 'not an allowed')]:
            with self.subTest(error=error), self.assertRaisesRegex(ValueError, error):
                SIG['verify'](*args)

    def test_key_validity_window(self):
        listed = 'fusion-test valid-after="20260101",valid-before="20261231" ' + KEY + '\n'
        when = lambda text: datetime.strptime(text, '%Y%m%d').replace(tzinfo=timezone.utc)
        self.assertEqual(SIG['verify'](MESSAGE, SIGNATURE, listed, now=when('20261201')), 'fusion-test')
        with self.assertRaisesRegex(ValueError, 'not valid yet'):
            SIG['verify'](MESSAGE, SIGNATURE, listed, now=when('20251231'))
        with self.assertRaisesRegex(ValueError, 'expired'):
            SIG['verify'](MESSAGE, SIGNATURE, listed, now=when('20270101'))

    def test_malformed_input(self):
        for armored in ('', 'not a signature', SIGNATURE.replace('U1NI', 'U1NJ'),
                        SIGNATURE.replace('-----END SSH SIGNATURE-----', '')):
            with self.subTest(armored=armored[:20]), self.assertRaises(ValueError):
                SIG['verify'](MESSAGE, armored, SIGNERS)
        with self.assertRaisesRegex(ValueError, 'only ssh-ed25519'):
            SIG['allowed_signers']('someone ssh-rsa AAAAB3NzaC1yc2E=\n')

    def test_options_are_one_comma_separated_field_as_ssh_keygen_reads_them(self):
        line = 'fusion-test namespaces="mu300-fusion-bundle,file",valid-after="20260101" ' + KEY + '\n'
        [(principals, options, _)] = SIG['allowed_signers'](line)
        self.assertEqual(principals, ['fusion-test'])
        self.assertEqual(options, {'namespaces': 'mu300-fusion-bundle,file', 'valid-after': '20260101'})
        self.assertEqual(SIG['verify'](MESSAGE, SIGNATURE, line), 'fusion-test')
        # Space-separated options are what ssh-keygen reports as "invalid key": refused here too.
        for bad in ('fusion-test namespaces="mu300-fusion-bundle" valid-after="20260101" ' + KEY,
                    'fusion-test namespaces="mu300-fusion-bundle", valid-after="20260101" ' + KEY,
                    'fusion-test namespaces="mu300-fusion-bundle ' + KEY,
                    'fusion-test namespaces="a",namespaces="b" ' + KEY):
            with self.subTest(bad=bad[:60]), self.assertRaises(ValueError):
                SIG['allowed_signers'](bad + '\n')

    def test_repository_lists_release_keys_for_releases_and_extensions_only(self):
        # Phase F: the release key also signs the release index (mu300-fusion-index), extension packages
        # (mu300-fusion-extension) and their catalog (mu300-fusion-extensions), nothing else.
        listed = SIG['allowed_signers']((TOP / 'installer/backend/fusion-signers').read_text(encoding='utf-8'))
        self.assertTrue(listed, 'the installer needs at least one release key')
        for principals, options, _ in listed:
            self.assertEqual(options.get('namespaces'),
                             SIG['NAMESPACE'] + ',mu300-fusion-index,mu300-fusion-extension,mu300-fusion-extensions', principals)
            self.assertIn('valid-after', options, principals)

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'needs OpenSSH ssh-keygen')
    def test_ssh_keygen_signatures_of_fresh_keys(self):
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'fresh', '-f', str(folder / 'key')],
                           check=True)
            target = folder / 'fusion-bundle.json'
            target.write_bytes(MESSAGE)
            subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(folder / 'key'), '-n', SIG['NAMESPACE'],
                            str(target)], check=True)
            key = ' '.join((folder / 'key.pub').read_text().split()[:2])
            self.assertEqual(SIG['verify'](MESSAGE, (folder / 'fusion-bundle.json.sig').read_text(),
                                           'fresh ' + key + '\n'), 'fresh')

    @unittest.skipUnless(shutil.which('ssh-keygen'), 'needs OpenSSH ssh-keygen')
    def test_ssh_keygen_reads_the_repository_signers_lines(self):
        # docs/FUSION-SIGNING.zh-CN.md tells users to verify with ssh-keygen and this file.
        # Each listed line, with a fresh key in place of the release key, must verify there.
        lines = [line for line in (TOP / 'installer/backend/fusion-signers').read_text(encoding='utf-8').splitlines()
                 if line.strip() and not line.startswith('#')]
        with tempfile.TemporaryDirectory() as folder:
            folder = Path(folder)
            subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'fresh', '-f', str(folder / 'key')],
                           check=True)
            target = folder / 'fusion-bundle.json'
            target.write_bytes(MESSAGE)
            subprocess.run(['ssh-keygen', '-q', '-Y', 'sign', '-f', str(folder / 'key'), '-n', SIG['NAMESPACE'],
                            str(target)], check=True)
            fresh = ' '.join((folder / 'key.pub').read_text().split()[:2])
            for line in lines:
                principal = line.split()[0]
                listed = line[:line.index(' ssh-ed25519 ')] + ' ' + fresh + '\n'
                signers = folder / 'signers'
                signers.write_text(listed, encoding='ascii')
                with target.open('rb') as stream:
                    out = subprocess.run(['ssh-keygen', '-Y', 'verify', '-f', str(signers), '-I', principal, '-n',
                                          SIG['NAMESPACE'], '-s', str(target) + '.sig'], stdin=stream,
                                         capture_output=True, text=True)
                self.assertEqual(out.returncode, 0, out.stderr + out.stdout)
                self.assertEqual(SIG['verify'](MESSAGE, (folder / 'fusion-bundle.json.sig').read_text(), listed),
                                 principal)


if __name__ == '__main__':
    unittest.main()
