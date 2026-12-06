"""An OpenWrt update keeps what stock sysupgrade keeps beyond mu300-update's keep_list (owrt_keep_changed, G5
2026-12-06): a package configuration file the device changed, when the new image has the package and ships its file
unchanged; the paths /etc/sysupgrade.conf lists; the package feeds added on the device, with the signing keys the new
image lacks. On the U30 Air an update had dropped the feed and key Aurora's settings app adds."""
import hashlib
import os

from helpers import BIN, ShellTest

UPD = BIN / 'mu300-update'
FEED = 'https://openwrt.eamonxg.fun/snapshots/apk/packages.adb\n'
DEFAULT_FEEDS = '# add your custom package feeds here\n'


def sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def write(root, files):
    for name, data in files.items():
        p = root / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(data)


def conffiles(root, package, files):
    """lib/apk/packages/PACKAGE.conffiles_static: the package's own SHA-256 of each configuration file."""
    write(root, {f'lib/apk/packages/{package}.conffiles_static':
                 ''.join(f'/{name} {sha(data)}\n' for name, data in files.items())})


class KeepChanged(ShellTest):
    def roots(self):
        old, new = self.tmp / 'old', self.tmp / 'new'
        for root in (old, new):
            if root.exists():
                import shutil
                shutil.rmtree(root)
        # the packages' own files; base-files' hosts is customized by this build (the image differs from the package)
        apk = {'etc/apk/repositories.d/customfeeds.list': DEFAULT_FEEDS}
        base = {'etc/hosts': 'package hosts\n', 'etc/profile': 'package profile\n', 'etc/sysupgrade.conf': '# none\n',
                'etc/passwd': 'package passwd\n', 'etc/rc.local': 'package rc.local\n'}
        gone = {'etc/gone.conf': 'package gone\n'}
        for root in (old, new):
            conffiles(root, 'apk-mbedtls', apk)
            conffiles(root, 'base-files', base)
            write(root, {'etc/apk/keys/openwrt-25.12.pem': 'openwrt key\n',
                         'etc/apk/repositories.d/distfeeds.list': 'official\n'})
        conffiles(old, 'removed-package', gone)
        write(new, {'etc/apk/repositories.d/customfeeds.list': DEFAULT_FEEDS, 'etc/hosts': 'image hosts\n',
                    'etc/profile': 'package profile\n', 'etc/sysupgrade.conf': '# none\n',
                    'etc/passwd': 'image passwd\n', 'etc/rc.local': 'package rc.local\n'})
        write(old, {'etc/apk/repositories.d/customfeeds.list': DEFAULT_FEEDS + FEED,
                    'etc/apk/keys/eamonxg.pem': 'aurora key\n',
                    'etc/hosts': 'image hosts\n',                     # as the image had it: the build's own change
                    'etc/profile': 'package profile\nalias ll=ls\n',  # changed on the device
                    'etc/passwd': 'device passwd\n',                  # merge_accounts' job
                    'etc/rc.local': 'device rc.local\n',              # keep_list's job
                    'etc/gone.conf': 'device gone\n',                 # its package is not in the new image
                    'etc/sysupgrade.conf': '# mine\n/etc/myapp/\n/etc/extra-*.conf # two of them\n/etc/missing\n',
                    'etc/myapp/a.conf': 'a\n', 'etc/myapp/sub/b.conf': 'b\n',
                    'etc/extra-1.conf': '1\n', 'etc/extra-2.conf': '2\n'})
        return old, new

    def run_keep(self, shell, old, new):
        return self.sh(shell, f'. "{UPD}"; owrt_keep_changed "{old}" "{new}"; echo "rc=$?"', MU300_LIB=1)

    def test_changed_conffiles_sysupgrade_conf_feeds_and_keys(self):
        for shell in self.each_shell():
            old, new = self.roots()
            r = self.run_keep(shell, old, new)
            self.assertIn('rc=0', r.stdout, r.stderr)
            read = lambda name: (new / name).read_text()
            # the device's feed and the key it needs
            self.assertEqual(read('etc/apk/repositories.d/customfeeds.list'), DEFAULT_FEEDS + FEED)
            self.assertEqual(read('etc/apk/keys/eamonxg.pem'), 'aurora key\n')
            self.assertEqual(read('etc/apk/keys/openwrt-25.12.pem'), 'openwrt key\n')
            self.assertEqual(read('etc/apk/repositories.d/distfeeds.list'), 'official\n')
            # a changed file of an image package; sysupgrade.conf (itself changed) and what it lists
            self.assertEqual(read('etc/profile'), 'package profile\nalias ll=ls\n')
            self.assertIn('/etc/myapp/', read('etc/sysupgrade.conf'))
            self.assertEqual(read('etc/myapp/a.conf'), 'a\n')
            self.assertEqual(read('etc/myapp/sub/b.conf'), 'b\n')
            self.assertEqual(read('etc/extra-1.conf'), '1\n')
            self.assertEqual(read('etc/extra-2.conf'), '2\n')
            self.assertFalse((new / 'etc/missing').exists())
            # the build's customized file stays the image's; other steps' files and a dropped package's untouched
            self.assertEqual(read('etc/hosts'), 'image hosts\n')
            self.assertEqual(read('etc/passwd'), 'image passwd\n')
            self.assertEqual(read('etc/rc.local'), 'package rc.local\n')
            self.assertFalse((new / 'etc/gone.conf').exists())
            for line in ('kept /etc/apk/repositories.d/customfeeds.list (changed on this device)',
                         'kept /etc/apk/keys/eamonxg.pem (a signing key for the kept feeds)',
                         'kept /etc/profile (changed on this device)', 'kept /etc/myapp (/etc/sysupgrade.conf)'):
                self.assertIn(line, r.stdout, shell)

    def test_feed_file_of_its_own(self):
        for shell in self.each_shell():
            old, new = self.roots()
            write(old, {'etc/apk/repositories.d/customfeeds.list': DEFAULT_FEEDS,
                        'etc/apk/repositories.d/local.list': 'http://192.168.1.2/packages.adb\n'})
            r = self.run_keep(shell, old, new)
            self.assertIn('rc=0', r.stdout, r.stderr)
            self.assertEqual((new / 'etc/apk/repositories.d/local.list').read_text(), 'http://192.168.1.2/packages.adb\n')
            self.assertEqual((new / 'etc/apk/keys/eamonxg.pem').read_text(), 'aurora key\n')
            self.assertIn('kept /etc/apk/repositories.d/local.list (a package feed added on this device)', r.stdout)

    def test_no_feed_of_the_device_no_extra_keys(self):
        for shell in self.each_shell():
            old, new = self.roots()
            write(old, {'etc/apk/repositories.d/customfeeds.list': DEFAULT_FEEDS})
            r = self.run_keep(shell, old, new)
            self.assertIn('rc=0', r.stdout, r.stderr)
            self.assertEqual((new / 'etc/apk/repositories.d/customfeeds.list').read_text(), DEFAULT_FEEDS)
            self.assertFalse((new / 'etc/apk/keys/eamonxg.pem').exists())
            self.assertNotIn('customfeeds', r.stdout)

    def test_unchanged_device_changes_nothing(self):
        for shell in self.each_shell():
            old, new = self.roots()
            write(old, {'etc/apk/repositories.d/customfeeds.list': DEFAULT_FEEDS, 'etc/profile': 'package profile\n',
                        'etc/sysupgrade.conf': '# none\n'})
            os.remove(old / 'etc/apk/keys/eamonxg.pem')
            before = {p: p.read_bytes() for p in new.rglob('*') if p.is_file()}
            r = self.run_keep(shell, old, new)
            self.assertIn('rc=0', r.stdout, r.stderr)
            self.assertEqual({p: p.read_bytes() for p in new.rglob('*') if p.is_file()}, before)
            self.assertEqual(r.stdout.strip(), 'rc=0')

    def test_parent_paths_in_sysupgrade_conf_are_refused(self):
        for shell in self.each_shell():
            old, new = self.roots()
            write(old, {'etc/sysupgrade.conf': '/etc/../root/secret\n'})
            r = self.run_keep(shell, old, new)
            self.assertIn('rc=0', r.stdout, r.stderr)
            self.assertIn('/etc/../root/secret skipped (..)', r.stdout)
            self.assertFalse((new / 'root').exists())
