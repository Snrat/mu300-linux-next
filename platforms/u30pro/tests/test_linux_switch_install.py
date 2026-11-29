"""The root command /data/adb/mu300/mu300-linux that the desktop installer leaves on Android after a successful
installation (desktop/installer.py install_linux_switch). Never connects to a device."""
import hashlib
import importlib.util
import io
import json
from contextlib import redirect_stdout
from pathlib import Path
import tempfile
import unittest

TOP = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location('installer_under_test', TOP / 'desktop/installer.py')
installer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(installer)


class FakeAndroid:
    """Records what is pushed and what script runs as root; answers sha256sum from the pushed files."""
    p = '/data/local/tmp/mu300-desktop-test'

    def __init__(self, corrupt=None, fail_push=False):
        self.pushed = {}
        self.scripts = []
        self.corrupt = corrupt
        self.fail_push = fail_push

    def push(self, path, name):
        if self.fail_push:
            raise RuntimeError('adb push failed')
        self.pushed[name] = Path(path).read_bytes()
        return self.p + '/' + name

    def shell(self, script, **_):
        self.scripts.append(script)
        lines = []
        for n in ('busybox', 'bootchain.sh', 'mu300-linux'):
            digest = hashlib.sha256(self.pushed['switch-command/' + n]).hexdigest()
            if n == self.corrupt:
                digest = '0' * 64
            lines.append(digest + '  ' + n)
        return '\n'.join(lines) + '\n'


def package(root):
    """A package root with the three files install_linux_switch ships, laid out as format 3 does."""
    (root / 'desktop').mkdir()
    (root / 'switch.sh').write_bytes((TOP / 'tools/android-linux-switch.sh').read_bytes())
    (root / 'busybox').write_bytes(b'busybox-fixture')
    (root / 'desktop/bootchain.sh').write_bytes((TOP / 'tools/android-bootchain.sh').read_bytes())
    (root / 'desktop/manifest.json').write_text(json.dumps({'magisk_layout': {}}))
    return root


class SwitchInstall(unittest.TestCase):
    def run_install(self, android):
        with tempfile.TemporaryDirectory() as tmp:
            out = io.StringIO()
            with redirect_stdout(out):
                result = installer.install_linux_switch(android, package(Path(tmp)))
            return result, out.getvalue()

    def test_copies_the_command_next_to_bootchain_with_private_modes(self):
        android = FakeAndroid()
        result, out = self.run_install(android)
        self.assertTrue(result, out)
        self.assertEqual(android.pushed['switch-command/mu300-linux'], (TOP / 'tools/android-linux-switch.sh').read_bytes())
        self.assertEqual(android.pushed['switch-command/bootchain.sh'], (TOP / 'tools/android-bootchain.sh').read_bytes())
        script = android.scripts[0]
        self.assertIn('d=/data/adb/mu300;', script)
        self.assertIn('chown 0:0 "$d"; chmod 700 "$d"', script)
        self.assertIn('chmod 700 "$d/$n.new"', script)
        # the command appears last, after bootchain.sh and busybox are in place
        self.assertLess(script.index('for n in busybox bootchain.sh mu300-linux; do mv'), script.index('sync'))
        self.assertIn('/data/adb/mu300/mu300-linux', out)

    def test_a_failed_copy_is_logged_and_never_raised(self):
        for android in (FakeAndroid(corrupt='mu300-linux'), FakeAndroid(fail_push=True)):
            with self.subTest(corrupt=android.corrupt, fail_push=android.fail_push):
                result, out = self.run_install(android)
                self.assertFalse(result)
                self.assertIn('WARNING', out)
                self.assertIn('NOT installed', out)
                self.assertIn('installation above is complete', out)

    def test_cancellation_is_not_swallowed(self):
        android = FakeAndroid()
        android.push = lambda *a: (_ for _ in ()).throw(installer.InstallerCancelled())
        with tempfile.TemporaryDirectory() as tmp, self.assertRaises(installer.InstallerCancelled):
            installer.install_linux_switch(android, package(Path(tmp)))


class SwitchAfterInstall(unittest.TestCase):
    """install() is the one place every installation method returns through."""
    def run_install(self, state, boot_openwrt=False):
        calls = []
        android = object()
        outcome = installer.Outcome(state, 'done')
        args = type('Args', (), {'boot_openwrt': boot_openwrt})()
        originals = (installer.Android, installer.install_system, installer.install_linux_switch)
        try:
            installer.Android = lambda a: android
            installer.install_system = lambda *a: outcome
            installer.install_linux_switch = lambda a, root: calls.append((a, root))
            self.assertIs(installer.install(args, Path('root'), {}), outcome)
        finally:
            installer.Android, installer.install_system, installer.install_linux_switch = originals
        return calls

    def test_only_a_successful_installation_installs_the_command(self):
        self.assertEqual(len(self.run_install('success')), 1)
        self.assertEqual(self.run_install('pending'), [])
        self.assertEqual(self.run_install('failure'), [])
        self.assertEqual(self.run_install('success', boot_openwrt=True), [])


if __name__ == '__main__':
    unittest.main()
