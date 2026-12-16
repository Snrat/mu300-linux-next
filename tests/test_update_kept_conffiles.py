"""An OpenWrt update keeps what stock sysupgrade keeps beyond mu300-update's keep_list (owrt_keep_changed, G5
2026-12-06): a package configuration file the device changed, when the new image has the package and ships its file
unchanged; the paths /etc/sysupgrade.conf lists; the package feeds added on the device, with the signing keys the new
image lacks; the files a package names but does not ship (uhttpd's HTTPS certificate and key); what keep.d lists name,
and what the user put or changed in the directories the lists name. On the U30 Air an update had dropped the feed and
key Aurora's settings app adds, and every update made a new certificate and lost the saved CPU and network settings."""
import base64
import hashlib
import os
import shutil
import subprocess
import tarfile

from helpers import BIN, TOP, ShellTest, requires

UPD = BIN / 'mu300-update'
KEY_DEFAULTS = TOP / 'openwrt/overlay/etc/uci-defaults/92-mu300-uhttpd-key'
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


def owned(root, package, files, flags='S', kind=hashlib.sha256):
    """PACKAGE in lib/apk/db/installed, as apk 3 writes it: FILES are its own, with the sum each had in it."""
    lines = [f'P:{package}', 'V:1-r1', 'A:aarch64_generic', f'f:{flags}']
    for folder in sorted({name.rpartition('/')[0] for name in files}):
        lines.append('F:' + folder)
        for name in sorted(files):
            if name.rpartition('/')[0] == folder:
                digest = kind(files[name].encode()).digest()[:20]
                lines += ['R:' + name.rpartition('/')[2], 'a:0:0:755', 'Z:Q1' + base64.b64encode(digest).decode()]
    database = root / 'lib/apk/db/installed'
    database.parent.mkdir(parents=True, exist_ok=True)
    with database.open('a') as stream:
        stream.write('\n'.join(lines) + '\n\n')


class KeepChanged(ShellTest):
    def roots(self):
        old, new = self.tmp / 'old', self.tmp / 'new'
        for root in (old, new):
            if root.exists():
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


PAIR = {'etc/uhttpd.crt': 'the device certificate\n', 'etc/uhttpd.key': 'the device key\n'}


class ListedTest(ShellTest):
    def name(self, root, package, *files, end='\n'):
        write(root, {f'lib/apk/packages/{package}.conffiles': '\n'.join(files) + end})

    def keep(self, shell, old, new):
        r = self.sh(shell, f'umask 022; . "{UPD}"; owrt_keep_changed "{old}" "{new}"; echo "rc=$?"', MU300_LIB=1)
        self.assertEqual(r.stdout.splitlines()[-1], 'rc=0', r.stdout + r.stderr)
        self.assertEqual(r.stderr, '')
        return [line.strip() for line in r.stdout.splitlines()[:-1]]


class KeepPackageMade(ListedTest):
    """The files a package names in lib/apk/packages/*.conffiles but does not ship: the build takes uhttpd's pair out of
    the image, so it has no sum in conffiles_static, and an update left it behind (U30 Air, 2026-12-16)."""

    def roots(self):
        old, new = self.tmp / 'old', self.tmp / 'new'
        for root in (old, new):
            shutil.rmtree(root, ignore_errors=True)
            # as in the images: an empty line at the end, /etc/config/uhttpd the only one with a sum
            self.name(root, 'uhttpd', '/etc/config/uhttpd', '/etc/uhttpd.crt', '/etc/uhttpd.key', end='\n\n')
            conffiles(root, 'uhttpd', {'etc/config/uhttpd': 'package uhttpd\n'})
            write(root, {'etc/config/uhttpd': 'package uhttpd\n'})
        write(old, PAIR)
        (old / 'etc/uhttpd.crt').chmod(0o644)
        (old / 'etc/uhttpd.key').chmod(0o600)
        return old, new

    def assert_pair(self, root):
        for name, text in PAIR.items():
            self.assertEqual((root / name).read_text(), text)
        self.assertEqual((root / 'etc/uhttpd.crt').stat().st_mode & 0o7777, 0o644)
        self.assertEqual((root / 'etc/uhttpd.key').stat().st_mode & 0o7777, 0o600)

    def test_the_https_pair_comes_along(self):
        for shell in self.each_shell():
            old, new = self.roots()
            kept = ['kept /etc/uhttpd.crt (made on this device)', 'kept /etc/uhttpd.key (made on this device)']
            self.assertEqual(self.keep(shell, old, new), kept)
            self.assert_pair(new)
            # and with the next update again
            _, third = self.roots()
            third = third.rename(self.tmp / 'third')
            self.assertEqual(self.keep(shell, old, third), kept)
            self.assert_pair(third)
            shutil.rmtree(third)

    @requires('root', why='chown')
    def test_owner_is_kept(self):
        for shell in self.each_shell():
            old, new = self.roots()
            os.chown(old / 'etc/uhttpd.key', 123, 456)
            self.keep(shell, old, new)
            at = (new / 'etc/uhttpd.key').stat()
            self.assertEqual((at.st_uid, at.st_gid, at.st_mode & 0o7777), (123, 456, 0o600))

    def test_a_script_of_the_user_and_a_last_line_without_its_end(self):
        for shell in self.each_shell():
            old, new = self.roots()
            for root in (old, new):
                self.name(root, 'ppp', '/etc/ppp/chap-secrets', '/etc/ppp/ip-down', '/etc/ppp/ip-up', end='')
                conffiles(root, 'ppp', {'etc/ppp/chap-secrets': 'package secrets\n'})
                write(root, {'etc/ppp/chap-secrets': 'package secrets\n'})
            write(old, {'etc/ppp/ip-up': '#!/bin/sh\nlogger up\n'})
            (old / 'etc/ppp/ip-up').chmod(0o755)
            self.assertIn('kept /etc/ppp/ip-up (made on this device)', self.keep(shell, old, new))
            self.assertEqual((new / 'etc/ppp/ip-up').read_text(), '#!/bin/sh\nlogger up\n')
            self.assertEqual((new / 'etc/ppp/ip-up').stat().st_mode & 0o777, 0o755)
            self.assertFalse((new / 'etc/ppp/ip-down').exists())

    def test_no_pair_on_the_device_nothing_to_do(self):
        for shell in self.each_shell():
            old, new = self.roots()
            for name in PAIR:
                (old / name).unlink()
            self.assertEqual(self.keep(shell, old, new), [])
            for name in PAIR:
                self.assertFalse((new / name).exists())

    def test_what_the_new_image_says_goes_first(self):
        """Not carried: the new image has the file, its package names it no longer or is not there, or a package of
        either system ships it (then the sum decides, and what the build took out of the image stays out)."""
        for shell in self.each_shell():
            old, new = self.roots()
            self.name(old, 'some', '/etc/some/shipped', '/etc/some/link', '/etc/some/dropped', '/etc/some/was-shipped',
                      '/etc/some/taken-out', '/etc/some/of-another')
            self.name(new, 'some', '/etc/some/shipped', '/etc/some/link', '/etc/some/was-shipped', '/etc/some/taken-out',
                      '/etc/some/of-another')
            self.name(old, 'gone', '/etc/gone.key')
            owned(old, 'some', {'etc/some/was-shipped': 'package file\n'})
            owned(new, 'some', {'etc/some/taken-out': 'package file\n'})
            owned(old, 'another', {'etc/some/of-another': 'file of another package\n'})
            write(old, {f'etc/some/{n}': 'device\n' for n in
                        ('shipped', 'link', 'dropped', 'was-shipped', 'taken-out', 'of-another')})
            write(old, {'etc/gone.key': 'device\n'})
            write(new, {'etc/some/shipped': 'image\n'})
            (new / 'etc/some/link').symlink_to(self.tmp / 'outside')
            self.assertEqual(self.keep(shell, old, new), ['kept /etc/uhttpd.crt (made on this device)',
                                                          'kept /etc/uhttpd.key (made on this device)'])
            self.assertEqual((new / 'etc/some/shipped').read_text(), 'image\n')
            self.assertEqual({p.name for p in (new / 'etc/some').iterdir()}, {'shipped', 'link'})
            self.assertFalse((self.tmp / 'outside').exists())
            self.assertFalse((new / 'etc/gone.key').exists())

    def test_only_regular_files_outside_the_other_steps(self):
        for shell in self.each_shell():
            old, new = self.roots()
            names = ('/etc/config/fstab', '/etc/shadow', '/root/notes', '/etc/linked', '/etc/../up.txt', '/', '//',
                     'etc/relative', '# a comment', '')
            for root in (old, new):
                self.name(root, 'some', *names)
            write(old, {'etc/config/fstab': 'keep_list\n', 'etc/shadow': 'merge_accounts\n', 'root/notes': 'keep_list\n',
                        'up.txt': 'above\n', 'etc/target': 'target\n', 'etc/relative': 'no path\n'})
            (old / 'etc/linked').symlink_to('target')
            before = {str(p.relative_to(new)) for p in new.rglob('*')}
            self.keep(shell, old, new)
            self.assertEqual({str(p.relative_to(new)) for p in new.rglob('*')} - before, set(PAIR))

    def test_listed_in_sysupgrade_conf_too(self):
        for shell in self.each_shell():
            old, new = self.roots()
            write(old, {'etc/sysupgrade.conf': '/etc/uhttpd.key\n'})
            self.assertEqual(self.keep(shell, old, new), ['kept /etc/uhttpd.key (/etc/sysupgrade.conf)',
                                                          'kept /etc/uhttpd.crt (made on this device)'])
            self.assert_pair(new)

    def test_whole_update_and_the_first_boot(self):
        """apply_one carries the pair, and 92-mu300-uhttpd-key, which the new image runs at its first boot before
        uhttpd starts, still takes away a key that a release shipped and no other."""
        for shell in self.each_shell():
            for shipped in (False, True):
                old, new = self.roots()
                disk = self.tmp / 'disk'
                shutil.rmtree(disk, ignore_errors=True)
                (disk / '.mu300-update').mkdir(parents=True)
                write(new, {'sbin/init': '#!/bin/sh\n', 'etc/mu300/image-version': 'new\n',
                            'etc/mu300/image-packages': 'uhttpd\n'})
                (new / 'sbin/init').chmod(0o755)
                with tarfile.open(disk / '.mu300-update/mu300-openwrt-rootfs.tar.gz', 'w:gz') as archive:
                    for path in sorted(new.rglob('*')):
                        archive.add(path, str(path.relative_to(new)), recursive=False)
                old.rename(disk / 'openwrt')
                r = self.sh(shell, f'umask 022; . "{UPD}"; sync() {{ :; }}; is_root() {{ false; }}; '
                                   'apply_one openwrt new', MU300_LIB=1, MU300_DISK=disk)
                self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
                self.assertEqual((disk / 'openwrt/etc/mu300/image-version').read_text(), 'new\n')
                self.assert_pair(disk / 'openwrt')
                self.assert_pair(disk / 'openwrt.old')   # a rollback has its own
                # the first boot: the script on the new system's /etc, with this key on its list or not
                body = KEY_DEFAULTS.read_text()
                self.assertEqual(body.count("shipped='\n"), 1)
                if shipped:
                    body = body.replace("shipped='\n", f"shipped='\n{sha(PAIR['etc/uhttpd.key'])} vTEST openwrt\n")
                self.stub('uci', 'exit 1')
                self.stub('logger', ':')
                r = self.sh(shell, body.replace('/etc/', f'{disk}/openwrt/etc/'))
                self.assertEqual(r.returncode, 0, r.stderr)
                if shipped:
                    for name in PAIR:
                        self.assertFalse((disk / 'openwrt' / name).exists(), name)
                else:
                    self.assert_pair(disk / 'openwrt')


CHAINS = 'etc/nftables.d/10-custom-filter-chains.nft'
SAVED = {'etc/unisoc-cpu-cores.json': '{"version":1,"cores":[]}\n', 'etc/unisoc-cpu-idle.json': '{"version":1,"enabled":true}\n',
         'etc/unisoc-network-performance.json': '{"version":1,"congestion":"bbr"}\n'}


class KeepListed(ListedTest):
    """What /lib/upgrade/keep.d names, and what is in the directories that a list names: the pages' saved settings and
    the user's firewall, DNS, DHCP and login scripts were gone after every update."""

    def roots(self):
        old, new = self.tmp / 'old', self.tmp / 'new'
        for root in (old, new):
            shutil.rmtree(root, ignore_errors=True)
            shutil.copytree(TOP / 'openwrt/luci-app-mu300/root/lib/upgrade/keep.d', root / 'lib/upgrade/keep.d')
            # packages' keep.d lists say the same as their conffiles; base-files names profile.d without the slash
            for package, names in {'firewall4': '/etc/config/firewall\n/etc/nftables.d/\n', 'dnsmasq-full': '/etc/dnsmasq.d/\n',
                                   'netifd': '/etc/udhcpc.user.d/\n', 'base-files': '/etc/config/\n/etc/profile.d\n'}.items():
                write(root, {f'lib/upgrade/keep.d/{package}': names, f'lib/apk/packages/{package}.conffiles': names + '\n'})
            files = {CHAINS: '# user chains\n', 'etc/nftables.d/README': 'read me\n', 'etc/config/firewall': 'package\n'}
            owned(root, 'firewall4', files)
            write(root, files)
            owned(root, 'base-files', {'etc/profile.d/cheat.sh': 'echo hints\n'})
            write(root, {'etc/profile.d/cheat.sh': 'echo hints\n', 'etc/profile.d/mu300.sh': 'image\n'})
            (root / 'etc/udhcpc.user.d').mkdir()
        return old, new

    def files(self, root):
        return {str(p.relative_to(root)): p.read_text() for p in root.rglob('*') if p.is_file() and not p.is_symlink()
                and not str(p.relative_to(root)).startswith('lib/')}

    def test_the_saved_settings_of_the_pages(self):
        for shell in self.each_shell():
            old, new = self.roots()
            write(old, SAVED)
            for name in SAVED:
                (old / name).chmod(0o600)
            self.assertEqual(sorted(self.keep(shell, old, new)), [f'kept /{n} (made on this device)' for n in sorted(SAVED)])
            for name, text in SAVED.items():
                self.assertEqual((new / name).read_text(), text)
                self.assertEqual((new / name).stat().st_mode & 0o7777, 0o600)

    def test_the_users_files_in_named_directories(self):
        for shell in self.each_shell():
            old, new = self.roots()
            before = self.files(new)
            user = {'etc/nftables.d/50-mine.nft': 'chain mine {}\n', 'etc/dnsmasq.d/ads.conf': 'address=/ads.example/\n',
                    'etc/profile.d/my aliases.sh': 'alias ll=ls\n', 'etc/udhcpc.user.d/lease': '#!/bin/sh\n',
                    'etc/dnsmasq.d/more/lan.conf': 'address=/lan.example/10.0.0.1\n'}
            write(old, user)
            (old / 'etc/udhcpc.user.d/lease').chmod(0o755)
            kept = self.keep(shell, old, new)
            self.assertEqual(sorted(kept), sorted(f'kept /{n} (made on this device)' for n in user))
            self.assertEqual(self.files(new), {**before, **user})
            self.assertEqual((new / 'etc/udhcpc.user.d/lease').stat().st_mode & 0o777, 0o755)
            self.assertEqual((new / 'etc/dnsmasq.d').stat().st_mode & 0o777, 0o755)

    def test_an_unchanged_device_changes_nothing(self):
        for shell in self.each_shell():
            old, new = self.roots()
            before = self.files(new)
            self.assertEqual(self.keep(shell, old, new), [])
            self.assertEqual(self.files(new), before)

    def test_a_shipped_file_the_user_changed(self):
        """OpenWrt ships the custom chains for the user to edit, and no sums list has them: the package database does."""
        for shell in self.each_shell():
            for image, kept in (('# user chains\n', True),       # the new image ships the package's file
                                ('# built by us\n', False)):      # or one of its own
                old, new = self.roots()
                write(old, {CHAINS: 'chain user_pre_input { drop }\n'})
                write(new, {CHAINS: image})
                self.assertEqual(self.keep(shell, old, new), [f'kept /{CHAINS} (changed on this device)'] if kept else [])
                self.assertEqual((new / CHAINS).read_text(), 'chain user_pre_input { drop }\n' if kept else image)

    def test_a_shipped_file_only_the_image_changed(self):
        for shell in self.each_shell():
            old, new = self.roots()
            (new / 'lib/apk/db/installed').unlink()
            owned(new, 'firewall4', {CHAINS: '# new chains\n'})
            write(new, {CHAINS: '# new chains\n'})
            self.assertEqual(self.keep(shell, old, new), [])
            self.assertEqual((new / CHAINS).read_text(), '# new chains\n')
            # and changed by the user as well: theirs, as for the files with a sum in conffiles_static
            write(old, {CHAINS: 'mine\n'})
            self.assertEqual(self.keep(shell, old, new), [f'kept /{CHAINS} (changed on this device)'])
            self.assertEqual((new / CHAINS).read_text(), 'mine\n')

    def test_what_belongs_to_a_package_or_the_image_stays_behind(self):
        for shell in self.each_shell():
            old, new = self.roots()
            before = self.files(new)
            # a package of the user's, which the first boot installs again: its file would act without it until then
            owned(old, 'user-package', {'etc/nftables.d/90-package.nft': 'table\n', 'etc/profile.d/package.sh': 'p\n'})
            write(old, {'etc/nftables.d/90-package.nft': 'table\n', 'etc/profile.d/package.sh': 'changed\n',
                        'etc/profile.d/cheat.sh.apk-new': 'a copy of apk\n',
                        'etc/profile.d/mu300.sh': 'of an older image\n', 'etc/profile.d/mu300-gone.sh': 'of an older image\n',
                        'etc/profile.d/same-name.sh': 'user\n'})
            write(new, {'etc/profile.d/same-name.sh': 'image\n'})
            self.assertEqual(self.keep(shell, old, new), [])
            self.assertEqual(self.files(new), {**before, 'etc/profile.d/same-name.sh': 'image\n'})

    def test_a_sum_of_another_kind_changes_nothing(self):
        """Without apk's S flag Q1 is a SHA-1: whether the file changed cannot be told, so the image's stays."""
        for shell in self.each_shell():
            old, new = self.roots()
            for root in (old, new):
                (root / 'lib/apk/db/installed').unlink()
                owned(root, 'firewall4', {CHAINS: '# user chains\n'}, flags='', kind=hashlib.sha1)
            write(old, {CHAINS: 'mine\n'})
            self.assertEqual(self.keep(shell, old, new), [])
            self.assertEqual((new / CHAINS).read_text(), '# user chains\n')

    def test_links_and_the_directories_of_other_steps(self):
        for shell in self.each_shell():
            old, new = self.roots()
            before = self.files(new)
            outside = self.tmp / 'outside'
            shutil.rmtree(outside, ignore_errors=True)
            write(outside, {'secret': 'not of this system\n'})
            write(old, {'etc/config/firewall': 'keep_list has copied this one\n', 'etc/target': 'x\n'})
            (old / 'etc/nftables.d/60-link.nft').symlink_to('../target')
            (old / 'etc/profile.d/dir').symlink_to(outside)
            (old / 'etc/dnsmasq.d').symlink_to(outside)        # the whole directory is a link of the user's
            (new / 'etc/udhcpc.user.d').rmdir()
            (new / 'etc/udhcpc.user.d').symlink_to(outside)    # or the image's: nothing is written through it
            write(old, {'etc/udhcpc.user.d/lease': 'x\n'})
            self.assertEqual(self.keep(shell, old, new), [])
            self.assertEqual(self.files(new), before)
            self.assertEqual([p.name for p in outside.iterdir()], ['secret'])

    def test_the_new_image_names_the_directory_no_longer(self):
        for shell in self.each_shell():
            old, new = self.roots()
            for name in ('lib/upgrade/keep.d/dnsmasq-full', 'lib/apk/packages/dnsmasq-full.conffiles'):
                (new / name).unlink()
            write(old, {'etc/dnsmasq.d/ads.conf': 'x\n'})
            self.assertEqual(self.keep(shell, old, new), [])
            self.assertFalse((new / 'etc/dnsmasq.d').exists())

    def test_a_name_with_a_line_end_does_not_stop_the_update(self):
        for shell in self.each_shell():
            old, new = self.roots()
            write(old, {'etc/dnsmasq.d/two\nlines.conf': 'x\n', 'etc/dnsmasq.d/z.conf': 'z\n'})
            self.assertEqual(self.keep(shell, old, new), ['kept /etc/dnsmasq.d/z.conf (made on this device)'])

    def test_a_file_that_cannot_be_kept_stops_the_update(self):
        for shell in self.each_shell():
            old, new = self.roots()
            (new / 'etc/udhcpc.user.d').rmdir()
            write(new, {'etc/udhcpc.user.d': 'a file where the directory was\n'})
            write(old, {'etc/udhcpc.user.d/lease': 'x\n'})
            r = self.sh(shell, f'. "{UPD}"; owrt_keep_changed "{old}" "{new}"; echo "rc=$?"', MU300_LIB=1)
            self.assertEqual(r.stdout.splitlines()[-1], 'rc=1', r.stdout + r.stderr)

    def test_the_sums_of_the_package_database(self):
        """base64 to hex in awk, each awk this host has; a path is matched whole and as it is written."""
        root = self.tmp / 'sums'
        files = {f'etc/some.d/{n}': f'content {n}\n' * (n + 1) for n in range(40)}
        files['etc/some.d/back\\slash & more'] = 'odd name\n'
        owned(root, 'one', files)
        owned(root, 'sha1', {'etc/other': 'x'}, flags='', kind=hashlib.sha1)
        expected = [hashlib.sha256(text.encode()).hexdigest()[:40] for text in files.values()] + ['?', '', '']
        names = list(files) + ['etc/other', 'etc/some.d/4x', 'some.d/4']
        awks = [a for a in ('awk', 'gawk', 'mawk', 'original-awk') if shutil.which(a)]
        if shutil.which('busybox') and subprocess.run(['busybox', 'awk', 'BEGIN{}'], capture_output=True).returncode == 0:
            awks.append('busybox awk')
        for shell in self.each_shell():
            for awk in awks:
                self.stub('awk', f'exec {shutil.which(awk.split()[0])} {" ".join(awk.split()[1:])} "$@"')
                calls = '; '.join(f"echo \"$(owrt_pkg_sum '{root}' '{name}')\"" for name in names)
                r = self.sh(shell, f'. "{UPD}"; {calls}', MU300_LIB=1)
                self.assertEqual(r.stdout.splitlines(), expected, f'{shell} {awk} {r.stderr}')

    def test_the_images_own_files_in_these_directories(self):
        """A file of ours that an image drops would come back with every update, unless owrt_keep_listed knows it: no
        package owns the overlay's files. The only ones are profile.d/mu300*.sh, and they are never carried."""
        directories = ('profile.d', 'nftables.d', 'dnsmasq.d', 'udhcpc.user.d', 'odhcp6c.user.d', 'luci-uploads')
        found = set()
        for tree in ('openwrt/overlay', 'openwrt/luci-app-mu300/root', 'rootfs/overlay', 'platforms/ums9632/openwrt',
                     'platforms/ums9632/rootfs', 'platforms/ums9632/devices'):
            for folder, _, names in os.walk(TOP / tree):
                path = folder.replace(os.sep, '/')
                found |= {f'{d}/{n}' for n in names for d in directories if f'{path}/'.find(f'/etc/{d}/') >= 0}
        self.assertEqual(found, {'profile.d/mu300.sh', 'profile.d/mu300-update.sh'})
