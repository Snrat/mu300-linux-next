"""tools/package-upgrades.py: the images' packages move only to reviewed versions, and nothing else moves."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import tarfile
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest import mock

from helpers import TOP

spec = importlib.util.spec_from_file_location('package_upgrades', TOP / 'tools/package-upgrades.py')
pu = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pu)

LOCK = {'format': 1, 'distribution': 'OpenWrt 25.12.6', 'reviewed': '2026-12-06', 'review': 'test',
        'hold': [{'names': ['ucode', 'libucode*', 'ucode-mod-*'], 'reason': 'regexp anchors'}],
        'upgrades': {'ca-bundle': '20260816-r2', 'luci-base': '26.339.1~abc', 'luci-i18n-base-zh-cn': '26.339.1~abc'}}
# even a reviewed upgrade stops when it would separate a package from the pinned local build of its source
SIBLING_LOCK = dict(LOCK, upgrades=dict(LOCK['upgrades'], iwinfo='2026.11.28~x-r1'))
DB = {  # name: (version, origin)
    'ca-bundle': ('20260816-r1', 'feeds/base/system/ca-certificates'),
    'luci-base': ('26.288.1~old', 'feeds/luci/modules/luci-base'),
    'luci-i18n-base-zh-cn': ('26.339.1~abc', 'feeds/luci/modules/luci-base'),
    'kernel': ('6.12.112~k-r1', 'feeds/base/kernel/linux'),
    'kmod-nft-core': ('6.12.112-r1', 'feeds/base/kernel/linux'),
    'ucode': ('2026.01.16~a-r2', 'feeds/base/utils/ucode'),
    'libucode20230711': ('2026.01.16~a-r2', 'feeds/base/utils/ucode'),
    'ucode-mod-rtnl': ('2026.07.09~b-r3', 'feeds/base/utils/ucode'),
    'libiwinfo20230701': ('2026.05.26~6-r1001', 'feeds/base/network/utils/iwinfo'),
    'iwinfo': ('2026.05.26~6-r1', 'feeds/base/network/utils/iwinfo'),
    'base-files': ('1718~981c', 'feeds/base/package/base-files'),
    'dropbear': ('2025.88-r1', 'feeds/base/network/services/dropbear'),
}
WORLD = 'base-files=1718~981c ca-bundle dropbear iwinfo kernel=6.12.112~k-r1 libiwinfo20230701><Q1abc= luci-base ucode\n'


def db_text(entries):
    return ''.join(f'P:{n}\nV:{v}\no:{o}\n\n' for n, (v, o) in entries.items())


def plan(*rows, ok=True):
    lines = [f'({i + 1:2d}/{len(rows)}) {a} {n} ({d})' for i, (a, n, d) in enumerate(rows)]
    return '\n'.join(lines + (['OK: 64.0 MiB in 254 packages'] if ok else [])) + '\n'


GOOD = plan(('Upgrading', 'ca-bundle', '20260816-r1 -> 20260816-r2'),
            ('Upgrading', 'luci-base', '26.288.1~old -> 26.339.1~abc'))


class Upgrades(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        (self.root / 'lib/apk/db').mkdir(parents=True)
        (self.root / 'etc/apk').mkdir(parents=True)
        self.write(DB)
        (self.root / 'etc/apk/world').write_text(WORLD)
        (self.root / 'etc/openwrt_release').write_text("DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n")

    def write(self, entries):
        (self.root / 'lib/apk/db/installed').write_text(db_text(entries))

    def test_ignore_keeps_kernel_pinned_and_held(self):
        self.assertEqual(pu.ignore_names(self.root, LOCK),
                         ['base-files', 'kernel', 'kmod-nft-core', 'libiwinfo20230701', 'libucode20230711', 'ucode',
                          'ucode-mod-rtnl'])

    def test_reviewed_plan_passes(self):
        self.assertEqual(pu.check_plan(self.root, LOCK, GOOD),
                         {'ca-bundle': ('20260816-r1', '20260816-r2'), 'luci-base': ('26.288.1~old', '26.339.1~abc')})

    def test_plans_that_stop(self):
        cases = {
            'not reviewed': plan(('Upgrading', 'dropbear', '2025.88-r1 -> 2025.88-r2')),
            'the list has 20260816-r2': plan(('Upgrading', 'ca-bundle', '20260816-r1 -> 20260816-r3')),
            'an upgrade only upgrades': plan(('Installing', 'libfoo', '1.0')),
            'held (regexp anchors)': plan(('Upgrading', 'ucode', '2026.01.16~a-r2 -> 2026.07.09~b-r3')),
            'kernel records stay': plan(('Upgrading', 'kmod-nft-core', '6.12.112-r1 -> 6.12.113-r1')),
            'pinned in world': plan(('Upgrading', 'base-files', '1718~981c -> 1719~1')),
            'same source as the local libiwinfo20230701': plan(('Upgrading', 'iwinfo', '2026.05.26~6-r1 -> 2026.11.28~x-r1')),
            'no OK line': plan(('Upgrading', 'ca-bundle', '20260816-r1 -> 20260816-r2'), ok=False),
        }
        for why, text in cases.items():
            with self.subTest(why), self.assertRaisesRegex(pu.Stop, re.escape(why)):
                pu.check_plan(self.root, SIBLING_LOCK, text)
        with self.assertRaisesRegex(pu.Stop, 'apk did not finish'):
            pu.check_plan(self.root, LOCK, 'ERROR: unable to select packages:\n  foo (no such package)\n')

    def test_siblings_of_a_local_build_follow_the_source_it_was_rebuilt_from(self):
        # the MU300 libiwinfo (AP scan patch) rebuilt from iwinfo 2026.11.28: the feed's iwinfo of that source may follow
        self.write(dict(DB, libiwinfo20230701=('2026.11.28~x-r1001', DB['libiwinfo20230701'][1])))
        sibling = plan(('Upgrading', 'iwinfo', '2026.05.26~6-r1 -> 2026.11.28~x-r1'))
        self.assertEqual(pu.check_plan(self.root, SIBLING_LOCK, sibling), {'iwinfo': ('2026.05.26~6-r1', '2026.11.28~x-r1')})
        # another source than the local build's still stops
        other = plan(('Upgrading', 'iwinfo', '2026.05.26~6-r1 -> 2026.12.01~y-r1'))
        with self.assertRaisesRegex(pu.Stop, 'same source as the local libiwinfo20230701'):
            pu.check_plan(self.root, dict(LOCK, upgrades=dict(LOCK['upgrades'], iwinfo='2026.12.01~y-r1')), other)

    def test_record_compares_only_the_source_of_a_pinned_local_build(self):
        lock = dict(LOCK, upgrades=dict(LOCK['upgrades'], libiwinfo20230701='2026.11.28~x-r1'))
        # the local build is installed before the upgrade step: same in the database before and after
        before = db_text(dict(DB, libiwinfo20230701=('2026.11.28~x-r1001', DB['libiwinfo20230701'][1])))
        self.upgraded(**{'ca-bundle': '20260816-r2', 'luci-base': '26.339.1~abc', 'libiwinfo20230701': '2026.11.28~x-r1001'})
        pu.record(self.root, lock, GOOD, before, 'f' * 64)
        # a local build of another source than the list names stops
        older = db_text(DB)
        self.upgraded(**{'ca-bundle': '20260816-r2', 'luci-base': '26.339.1~abc'})
        with self.assertRaisesRegex(pu.Stop, 'libiwinfo20230701: the image has 2026.05.26~6-r1001'):
            pu.record(self.root, lock, GOOD, older, 'f' * 64)

    def test_another_distribution_stops(self):
        (self.root / 'etc/openwrt_release').write_text("DISTRIB_ID='ImmortalWrt'\nDISTRIB_RELEASE='25.12.2'\n")
        with self.assertRaisesRegex(pu.Stop, 'for OpenWrt 25.12.6, this root is ImmortalWrt 25.12.2'):
            pu.ignore_names(self.root, LOCK)

    def upgraded(self, **changes):
        entries = dict(DB, **{n: (v, DB[n][1] if n in DB else 'x') for n, v in changes.items()})
        self.write(entries)

    def test_record_verifies_the_result(self):
        before = db_text(DB)
        self.upgraded(**{'ca-bundle': '20260816-r2', 'luci-base': '26.339.1~abc'})
        receipt = pu.record(self.root, LOCK, GOOD, before, 'f' * 64)
        self.assertEqual(receipt['upgrades'], [
            {'name': 'ca-bundle', 'from': '20260816-r1', 'to': '20260816-r2'},
            {'name': 'luci-base', 'from': '26.288.1~old', 'to': '26.339.1~abc'}])
        self.assertEqual(receipt['held'], ['libucode20230711', 'ucode', 'ucode-mod-rtnl'])
        self.assertEqual((receipt['distribution'], receipt['list_sha256']), ('OpenWrt 25.12.6', 'f' * 64))
        cases = {
            'installed, 26.339.1~abc planned': {'ca-bundle': '20260816-r2'},
            'changed from 2025.88-r1 to 2025.88-r9 outside the plan':
                {'ca-bundle': '20260816-r2', 'luci-base': '26.339.1~abc', 'dropbear': '2025.88-r9'},
            'libnew: installed by the upgrade':
                {'ca-bundle': '20260816-r2', 'luci-base': '26.339.1~abc', 'libnew': '1'},
        }
        for why, changes in cases.items():
            self.write(DB)
            self.upgraded(**changes)
            with self.subTest(why), self.assertRaisesRegex(pu.Stop, re.escape(why)):
                pu.record(self.root, LOCK, GOOD, before)

    def test_record_stops_when_the_upgrade_ran_uci_defaults(self):
        # with package scripts on, default_postinst sourced an upgraded package's uci-defaults in the build container
        # and deleted them (2026-12-18: 15_odhcpd without /etc/board.json disabled the LAN's DHCP)
        before = db_text(DB)
        self.upgraded(**{'ca-bundle': '20260816-r2', 'luci-base': '26.339.1~abc'})
        packages = self.root / 'lib/apk/packages'
        packages.mkdir(parents=True)
        (packages / 'luci-base.list').write_text('/www/index.html\n/etc/uci-defaults/50_luci-base\n')
        # a package the plan does not upgrade: its uci-defaults ran when apk added it, as before
        (packages / 'dropbear.list').write_text('/etc/uci-defaults/50-dropbear\n')
        defaults = self.root / 'etc/uci-defaults'
        defaults.mkdir()
        with self.assertRaisesRegex(pu.Stop, re.escape("luci-base: /etc/uci-defaults/50_luci-base is gone, so the "
                                                       "package's scripts ran it in the build")):
            pu.record(self.root, LOCK, GOOD, before)
        (defaults / '50_luci-base').write_text('exit 0\n')
        self.assertEqual(len(pu.record(self.root, LOCK, GOOD, before)['upgrades']), 2)
        self.assertEqual(pu.first_boot_defaults(self.root, ['luci-base', 'ca-bundle']),
                         [('luci-base', '/etc/uci-defaults/50_luci-base')])

    def test_a_package_added_at_another_version_stops(self):
        before = db_text(dict(DB, **{'luci-i18n-base-zh-cn': ('26.345.0~new', 'x')}))
        self.write(dict(DB, **{'ca-bundle': ('20260816-r2', 'x'), 'luci-base': ('26.339.1~abc', 'x'),
                               'luci-i18n-base-zh-cn': ('26.345.0~new', 'x')}))
        with self.assertRaisesRegex(pu.Stop, 'luci-i18n-base-zh-cn: the image has 26.345.0~new, the reviewed list'):
            pu.record(self.root, LOCK, GOOD, before)

    def test_refresh_takes_plans_and_the_database(self):
        text = plan(('Upgrading', 'dropbear', '2025.88-r1 -> 2025.88-r2'),
                    ('Upgrading', 'ca-bundle', '20260816-r1 -> 20260816-r2'))
        data, changes = pu.refresh(LOCK, [text], db_text({'luci-i18n-base-zh-cn': ('26.345.0~new', 'x')}))
        self.assertEqual(changes, ['luci-i18n-base-zh-cn: 26.339.1~abc -> 26.345.0~new', 'dropbear: (new) -> 2025.88-r2'])
        self.assertEqual(data['upgrades']['dropbear'], '2025.88-r2')
        self.assertEqual(data['hold'], LOCK['hold'])
        with self.assertRaisesRegex(pu.Stop, 'only upgrades'):
            pu.refresh(LOCK, [plan(('Purging', 'foo', '1'))])

    def receipt(self, *names):
        return {'format': 1, 'distribution': 'OpenWrt 25.12.6', 'held': ['ucode'],
                'upgrades': [{'name': n, 'from': '1', 'to': '2'} for n in names]}

    def image(self, *names):
        data = json.dumps(self.receipt(*names)).encode()
        tar = io.BytesIO()
        with tarfile.open(fileobj=tar, mode='w:gz') as t:
            info = tarfile.TarInfo('./' + pu.RECEIPT)
            info.size = len(data)
            t.addfile(info, io.BytesIO(data))
        return tar.getvalue()

    def test_notes_and_receipt_sources(self):
        (self.root / 'pro.zip').unlink(missing_ok=True)
        with zipfile.ZipFile(self.root / 'pro.zip', 'w') as z:
            z.writestr('payload/mu300-openwrt.tar.gz', self.image('ca-bundle', 'owut'))
        (self.root / 'mu300.json').write_text(json.dumps(self.receipt('ca-bundle')))
        receipts = pu.read_receipts(self.root / 'mu300.json') + pu.read_receipts(self.root / 'pro.zip')
        self.assertEqual([label for label, _ in receipts], ['mu300.json', 'pro.zip'])
        zh = pu.notes(receipts, 'zh')
        self.assertIn('| ca-bundle | 1 | 2 | 全部 |', zh)
        self.assertIn('| owut | 1 | 2 | pro.zip |', zh)
        self.assertIn('暂不更新', zh)
        self.assertIn('| ca-bundle | 1 | 2 | all |', pu.notes(receipts, 'en'))

    def test_notes_from_a_fusion_bundle(self):
        """A release ZIP of format 2 (tools/fusion-bundle.py) holds every product's root filesystem as parts under
        components/, which may be shared between products."""
        images = {'mu300': self.image('ca-bundle'), 'u30pro': self.image('ca-bundle', 'owut')}
        payloads, components = {}, {}
        for product, data in images.items():
            parts = [data[:20], data[20:]]
            for part in parts:
                components[hashlib.sha256(part).hexdigest()] = part
            payloads[product] = {'rootfs': {'sha256': hashlib.sha256(data).hexdigest(), 'bytes': len(data),
                                            'parts': [hashlib.sha256(part).hexdigest() for part in parts]}}
        def bundle(path, payloads):
            with zipfile.ZipFile(path, 'w') as z:
                z.writestr('fusion-bundle.json', json.dumps({'format': 2, 'payloads': payloads}))
                for key, part in components.items():
                    z.writestr('components/' + key, part)
        bundle(self.root / 'bundle.zip', payloads)
        receipts = pu.read_receipts(self.root / 'bundle.zip')
        self.assertEqual([label for label, _ in receipts], ['mu300', 'u30pro'])
        zh = pu.notes(receipts, 'zh')
        self.assertIn('| ca-bundle | 1 | 2 | 全部 |', zh)
        self.assertIn('| owut | 1 | 2 | u30pro |', zh)
        broken = json.loads(json.dumps(payloads))
        broken['u30pro']['rootfs']['parts'].reverse()
        bundle(self.root / 'broken.zip', broken)
        with self.assertRaisesRegex(pu.Stop, 'u30pro does not match its checksum'):
            pu.read_receipts(self.root / 'broken.zip')
        with zipfile.ZipFile(self.root / 'other.zip', 'w') as z:
            z.writestr('README', 'x')
        with self.assertRaisesRegex(pu.Stop, 'neither a Fusion bundle'):
            pu.read_receipts(self.root / 'other.zip')


OLD_LIBC, NEW_LIBC = b'the libc of the base system', b'the libc with the fix'
LIBC = {'name': 'libc', 'file': 'libc-1.2.5-r5.apk', 'sha256': hashlib.sha256(b'the package').hexdigest(),
        'files': {'lib/libc.so': hashlib.sha256(NEW_LIBC).hexdigest()}, 'reason': 'regcomp'}
TARGET_LOCK = dict(LOCK, target={'release': '25.12.7', 'key': 'b5043e70f9a75cde', 'take': [LIBC], 'leave': [
    {'name': 'mtd', 'file': 'mtd-27.apk', 'sha256': 'b' * 64, 'reason': 'built again'}]})


class TargetFeed(unittest.TestCase):
    """The C library of a later point release: its fix came under the version the base system has (OpenWrt 25.12.7's
    libc 1.2.5-r5), so no upgrade plan and no version comparison shows it."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root, self.cache = Path(self.tmp.name) / 'root', Path(self.tmp.name) / 'cache'
        for name in ('lib/apk/db', 'etc/apk'):
            (self.root / name).mkdir(parents=True)
        self.db = dict(DB, libc=('1.2.5-r5', 'feeds/base/libs/toolchain'))
        self.world = 'base-files=1718~981c libc=1.2.5-r5 luci-base\n'
        (self.root / 'lib/apk/db/installed').write_text(db_text(self.db))
        (self.root / 'etc/apk/world').write_text(self.world)
        (self.root / 'etc/openwrt_release').write_text("DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='25.12.6'\n")
        (self.root / 'lib/libc.so').write_bytes(OLD_LIBC)
        self.cache.mkdir()
        (self.cache / LIBC['file']).write_bytes(b'the package')

    def apk(self, content=NEW_LIBC, error=None, **changes):
        """apk as it behaves for a package from a file: the files change, and world pins it by checksum."""
        def run(argv, check):
            self.argv = argv
            (self.root / 'lib/libc.so').write_bytes(content)
            (self.root / 'etc/apk/world').write_text(self.world.replace('libc=1.2.5-r5', 'libc><Q12tfa='))
            (self.root / 'lib/apk/db/installed').write_text(db_text(dict(self.db, **changes)))
            if error:
                raise error
        return mock.patch.object(pu.subprocess, 'run', side_effect=run)

    def test_the_library_is_replaced_and_world_keeps_the_base_systems_entry(self):
        with self.apk():
            self.assertEqual(pu.install_target(self.root, TARGET_LOCK, self.cache, ['docker', 'apk'], '/seen'), ['libc'])
        self.assertEqual(self.argv, ['docker', 'apk', 'add', '--scripts=no', '--commit-hooks=no', '--no-network',
                                     '--allow-untrusted', '/seen/libc-1.2.5-r5.apk'])
        self.assertEqual((self.root / 'etc/apk/world').read_text(), self.world)
        # an image list without the section installs nothing
        with self.apk() as run:
            self.assertEqual(pu.install_target(self.root, LOCK, self.cache), [])
        run.assert_not_called()

    def test_what_stops_the_installation(self):
        with self.apk(content=OLD_LIBC), self.assertRaisesRegex(pu.Stop, r"libc: /lib/libc.so is not the one of OpenWrt 25.12.7"):
            pu.install_target(self.root, TARGET_LOCK, self.cache)
        with self.apk(dropbear=('2026.95-r2', DB['dropbear'][1])), \
                self.assertRaisesRegex(pu.Stop, 'dropbear: 2025.88-r1 -> 2026.95-r2'):
            pu.install_target(self.root, TARGET_LOCK, self.cache)
        failed = pu.subprocess.CalledProcessError(1, ['apk'])
        with self.apk(error=failed), self.assertRaises(pu.subprocess.CalledProcessError):
            pu.install_target(self.root, TARGET_LOCK, self.cache)
        self.assertEqual((self.root / 'etc/apk/world').read_text(), self.world)
        # another version belongs to the upgrades: the base's world entry would not hold for it
        (self.root / 'lib/apk/db/installed').write_text(db_text(dict(self.db, libc=('1.2.5-r4', 'x'))))
        with self.apk() as run, self.assertRaisesRegex(pu.Stop, 'the image has 1.2.5-r4; only the same version, 1.2.5-r5'):
            pu.install_target(self.root, TARGET_LOCK, self.cache)
        (self.cache / LIBC['file']).write_bytes(b'another package')
        with self.assertRaisesRegex(pu.Stop, 'is not the reviewed package'):
            pu.install_target(self.root, TARGET_LOCK, self.cache)
        (self.cache / LIBC['file']).unlink()
        with self.assertRaisesRegex(pu.Stop, 'is missing: package-upgrades.py target-fetch'):
            pu.install_target(self.root, TARGET_LOCK, self.cache)
        run.assert_not_called()

    def test_record_stops_on_the_old_library_under_the_same_version(self):
        before = db_text(self.db)
        after = dict(self.db, **{'ca-bundle': ('20260816-r2', 'x'), 'luci-base': ('26.339.1~abc', 'x')})
        (self.root / 'lib/apk/db/installed').write_text(db_text(after))
        with self.assertRaisesRegex(pu.Stop, r"libc: /lib/libc.so is not the one of OpenWrt 25.12.7's libc-1.2.5-r5.apk"):
            pu.record(self.root, TARGET_LOCK, GOOD, before)
        (self.root / 'lib/libc.so').write_bytes(NEW_LIBC)
        receipt = pu.record(self.root, TARGET_LOCK, GOOD, before)
        self.assertEqual(receipt['target'], [{'name': 'libc', 'version': '1.2.5-r5', 'release': '25.12.7',
                                              'sha256': LIBC['sha256']}])
        self.assertIn('| libc | 1.2.5-r5 | 1.2.5-r5 (OpenWrt 25.12.7) | 全部 |', pu.notes([('mu300', receipt)]))
        # a receipt of an older image has no such entry
        del receipt['target']
        self.assertNotIn('libc', pu.notes([('mu300', receipt)]))

    def test_the_package_is_downloaded_once(self):
        path = self.cache / LIBC['file']
        path.unlink()
        with mock.patch.object(pu, 'download', return_value=b'something else'), \
                self.assertRaisesRegex(pu.Stop, 'libc-1.2.5-r5.apk of OpenWrt 25.12.7 is not the reviewed package'):
            pu.fetch_target(TARGET_LOCK, self.cache)
        self.assertEqual(list(self.cache.iterdir()), [])
        with mock.patch.object(pu, 'download', return_value=b'the package') as download:
            self.assertEqual(pu.fetch_target(TARGET_LOCK, self.cache), [path])
        download.assert_called_once_with('https://downloads.openwrt.org/releases/25.12.7/targets/armsr/armv8/packages/'
                                         'libc-1.2.5-r5.apk')
        self.assertEqual([p.name for p in self.cache.iterdir()], [LIBC['file']])
        with mock.patch.object(pu, 'download', side_effect=OSError('offline')):
            self.assertEqual(pu.fetch_target(TARGET_LOCK, self.cache), [path])

    def test_changes_are_found_by_content_not_by_version(self):
        old = {'libc-1.2.5-r5.apk': 'a' * 64, 'mtd-27.apk': 'a' * 64, 'librt-1.2.5-r5.apk': 'a' * 64,
               'dropbear-2025.89-r3.apk': 'a' * 64, 'kmod-nf-nat6-6.12.112-r1.apk': 'a' * 64,
               'kernel-6.12.112~67e2-r1.apk': 'a' * 64}
        new = {'libc-1.2.5-r5.apk': LIBC['sha256'], 'mtd-27.apk': 'b' * 64, 'librt-1.2.5-r5.apk': 'a' * 64,
               'dropbear-2026.95-r2.apk': 'c' * 64, 'kmod-nf-nat6-6.12.122-r1.apk': 'c' * 64,
               'kernel-6.12.122~a239-r1.apk': 'c' * 64}
        self.assertEqual([c[:3] for c in pu.target_changes(old, new)],
                         [('dropbear', 'dropbear-2025.89-r3.apk', 'dropbear-2026.95-r2.apk'),
                          ('libc', 'libc-1.2.5-r5.apk', 'libc-1.2.5-r5.apk'), ('mtd', 'mtd-27.apk', 'mtd-27.apk')])
        sums = {'25.12.6': old, '25.12.7': new}
        with mock.patch.object(pu, 'signed_sums', side_effect=lambda release, key: sums[release]), \
                mock.patch.object(pu, 'newest_release', return_value='25.12.7'):
            # taken and left packages are known by their hash
            self.assertEqual(pu.check_target_feed(TARGET_LOCK),
                             ('25.12.7', ['dropbear: dropbear-2025.89-r3.apk -> dropbear-2026.95-r2.apk']))
            new['mtd-27.apk'] = 'd' * 64
            self.assertIn('mtd: mtd-27.apk -> mtd-27.apk (same version, other content)', pu.check_target_feed(TARGET_LOCK)[1])
        for name, want in (('grub2-efi-arm-2.12-r1.apk', ('grub2-efi-arm', '2.12-r1')), ('mtd-27.apk', ('mtd', '27')),
                           ('libusb-1.0-0-1.0.29-r1.apk', ('libusb-1.0-0', '1.0.29-r1')),
                           ('base-files-1722~be3d18fc70.apk', ('base-files', '1722~be3d18fc70')), ('packages.adb', None)):
            self.assertEqual(pu.target_package(name), want)

    def test_the_newest_point_release_of_the_series(self):
        listed = json.dumps({'versions_list': ['26.12.0', '25.12.10', '25.12.9', '25.12.11-rc1', '24.10.8']}).encode()
        with mock.patch.object(pu, 'download', return_value=listed):
            self.assertEqual(pu.newest_release('25.12.6'), '25.12.10')
            self.assertEqual(pu.newest_release('25.12.11'), '25.12.11')

    def test_checksums_count_only_with_a_signature(self):
        unsigned = b'untrusted comment: x\n' + pu.runpy.run_path(str(TOP / 'tools/usign-verify.py'))['base64'].b64encode(
            b'Ed' + bytes.fromhex('b5043e70f9a75cde') + bytes(64)) + b'\n'
        files = {'sha256sums': b'a' * 64 + b' *packages/libc-1.2.5-r5.apk\n', 'sha256sums.sig': unsigned}
        with mock.patch.object(pu, 'download', side_effect=lambda url: files[url.rsplit('/', 1)[1]]), \
                self.assertRaisesRegex(pu.Stop, 'the signature does not verify'):
            pu.signed_sums('25.12.7', 'b5043e70f9a75cde')

    def test_the_builds_only_say_what_the_command_stops_on(self):
        path = Path(self.tmp.name) / 'lock.json'
        path.write_text(json.dumps(TARGET_LOCK))
        for result, said in ((OSError('offline'), 'offline'), ([('25.12.8', ['libc: a -> b'])], '25.12.8 has packages')):
            for args, code in ((['--warn'], 0), ([], 1)):
                err = io.StringIO()
                with self.subTest(said=said, args=args), contextlib.redirect_stderr(err), \
                        mock.patch.object(pu, 'check_target_feed', side_effect=result):
                    self.assertEqual(pu.main(['target-check', '--lock', str(path), *args]), code)
                self.assertIn(said, err.getvalue())

    def test_the_section_names_file_hash_and_reason(self):
        path = Path(self.tmp.name) / 'lock.json'
        for change in ({'reason': ' '}, {'sha256': 'x'}, {'file': 'musl-1.2.5-r5.apk'}, {'files': {}}):
            path.write_text(json.dumps(dict(TARGET_LOCK, target=dict(TARGET_LOCK['target'], take=[dict(LIBC, **change)]))))
            with self.subTest(change), self.assertRaises(pu.Stop):
                pu.load_lock(path)
        path.write_text(json.dumps(dict(TARGET_LOCK, target=dict(TARGET_LOCK['target'], release='latest'))))
        with self.assertRaisesRegex(pu.Stop, 'needs a release'):
            pu.load_lock(path)


class Alternatives(unittest.TestCase):
    """The links an upgraded busybox takes back (fusion-1.3.3-batch1: /sbin/ip was busybox's again)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        for name in ('bin/busybox', 'usr/libexec/ip-full', 'usr/libexec/ip-tiny', 'usr/bin/util-linux-flock'):
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_text(name)
        (self.root / 'lib/apk/packages').mkdir(parents=True)
        (self.root / 'sbin').mkdir()
        self.offer('ip-full', '300:/sbin/ip:/usr/libexec/ip-full')
        self.offer('flock', '200:/usr/bin/flock:/usr/bin/util-linux-flock')
        # as busybox's package brings them
        (self.root / 'sbin/ip').symlink_to('../bin/busybox')
        (self.root / 'usr/bin/flock').symlink_to('../../bin/busybox')
        (self.root / 'sbin/route').symlink_to('../bin/busybox')

    def offer(self, package, *rows):
        (self.root / f'lib/apk/packages/{package}.alternatives').write_text('\n'.join(rows) + '\n')

    def links(self):
        return [os.readlink(self.root / n) for n in ('sbin/ip', 'usr/bin/flock', 'sbin/route')]

    def test_links_return_to_the_full_tools(self):
        self.assertEqual([c[0] for c in pu.alternatives(self.root)], ['/sbin/ip', '/usr/bin/flock'])
        want = ['/usr/libexec/ip-full', '/usr/bin/util-linux-flock', '../bin/busybox']
        self.assertEqual(self.links(), want)
        self.assertEqual(pu.alternatives(self.root), [])
        self.assertEqual(self.links(), want)

    def test_command_reports_the_changes(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(pu.main(['alternatives', '--root', str(self.root)]), 0)
        self.assertIn('/sbin/ip -> /usr/libexec/ip-full (was ../bin/busybox)', out.getvalue())

    def test_highest_priority_and_a_missing_link(self):
        self.offer('ip-tiny', '200:/sbin/ip:/usr/libexec/ip-tiny')
        (self.root / 'sbin/ip').unlink()
        self.assertIn(('/sbin/ip', None, '/usr/libexec/ip-full'), pu.alternatives(self.root))
        # a tie below the winner does not matter, one at the top does
        self.offer('ip-other', '200:/sbin/ip:/bin/busybox')
        self.assertEqual(pu.alternatives(self.root), [])
        self.offer('ip-other', '300:/sbin/ip:/bin/busybox')
        with self.assertRaisesRegex(pu.Stop, 'same priority 300'):
            pu.alternatives(self.root)

    def test_what_stops_the_build(self):
        for rows, message in ((('300:/sbin/ip:/usr/libexec/gone',), 'is missing'),
                              (('300:/../etc/ip:/bin/busybox',), 'invalid alternative'),
                              (('high:/sbin/ip:/bin/busybox',), 'invalid alternative'),
                              (('300:/bin/busybox:/usr/libexec/ip-full',), 'is a file, not a link')):
            with self.subTest(rows=rows):
                self.offer('ip-full', *rows)
                with self.assertRaisesRegex(pu.Stop, message):
                    pu.alternatives(self.root)
        self.assertEqual((self.root / 'bin/busybox').read_text(), 'bin/busybox')


class ReviewedList(unittest.TestCase):
    """The committed list and how the two builders use it."""

    def test_list(self):
        lock = pu.load_lock()
        version = re.search(r'openwrt\)\s+VER=\$\{MU300_WRT_VER:-([0-9.]+)\}',
                            (TOP / 'openwrt/build-rootfs.sh').read_text()).group(1)
        pro = json.loads((TOP / 'platforms/ums9632/tools/public-inputs.lock.json').read_text())['openwrt']
        self.assertEqual(lock['distribution'], f'OpenWrt {version}')
        self.assertEqual(pro, version)
        for name in lock['upgrades']:
            self.assertFalse(pu.held(name, lock), name)
            self.assertFalse(name == 'kernel' or name.startswith('kmod-'), name)
        self.assertTrue(any('ucode' in h['names'] for h in lock['hold']))
        target = lock['target']
        self.assertEqual(target['release'].rsplit('.', 1)[0], version.rsplit('.', 1)[0])
        self.assertTrue((TOP / 'openwrt/keys/usign' / target['key']).is_file())
        # the C library with musl's CVE-2026-107891 fix; dropbear 2026.95 would refuse a key login the images accept
        self.assertEqual([(r['name'], r['files']['lib/libc.so'][:16]) for r in target['take']],
                         [('libc', '2127d58cf96c6392')])
        self.assertTrue(pu.held('dropbear', lock))
        self.assertIn('dropbear', [r['name'] for r in target['leave']])
        self.assertFalse({r['name'] for r in target['take']} & {r['name'] for r in target['leave']} | (
            {r['name'] for r in target['take']} & set(lock['upgrades'])))

    def test_both_builders_install_the_target_packages_before_the_plan(self):
        text = (TOP / 'openwrt/build-rootfs.sh').read_text()
        at = text.index("/bin/sh -eu -c '")
        head, body = text[:at], text[at:]
        fetch = head.index('package-upgrades.py" target-fetch --dir "$TARGET_PACKAGES"')
        self.assertLess(fetch, head.index('package-upgrades.py" target-check --warn'))
        self.assertLess(fetch, head.rindex('docker run'))
        self.assertIn('-v "$TARGET_PACKAGES":/in/target-packages:ro', head)
        step = body.index('$pu target --lock /in/package-upgrades.json --root / --dir /in/target-packages || exit 1')
        self.assertLess(max(m.start() for m in re.finditer(r'apk_retry add (?!patch )', body)), step)
        self.assertLess(step, body.index('cp /lib/apk/db/installed /tmp/apk-installed.before'))
        pro = (TOP / 'platforms/ums9632/tools/u30pro-package.py').read_text()
        deps = pro[pro.index('def dependencies():'):pro.index('def remove_whole_disk_upgrades(')]
        self.assertLess(deps.index('stage-wifi.py'), deps.index('target_packages(command)'))
        self.assertLess(deps.index('target_packages(command)'), deps.index('upgrade_packages(command)'))

    def test_build_rootfs_upgrades_before_editing_installed_files(self):
        text = (TOP / 'openwrt/build-rootfs.sh').read_text()
        body = text[text.index("/bin/sh -eu -c '"):]
        self.assertIn('/in/package-upgrades.py:ro', text)
        self.assertIn('/in/package-upgrades.json:ro', text)
        upgrade = body.index('apk_retry upgrade --scripts=no --ignore $keep')
        # every package of the image is added first (patch, the build's own tool, comes after)
        last_add = max(m.start() for m in re.finditer(r'apk_retry add (?!patch )', body))
        for later in ('apk del procd-ujail', 'cp -a "$e" $R/', 'wifi-scripts-no-dfs.patch',
                      'limit-wifi-widths', 'disable-stock-upgrade $R'):
            self.assertLess(upgrade, body.index(later), later)
        self.assertLess(last_add, upgrade)
        # the whole-disk upgrade packages go before the plan: the record names only packages the image has (the G5
        # round on rc1 found owut and luci-app-attendedsysupgrade recorded, then removed)
        self.assertLess(last_add, body.index('apk del luci-app-attendedsysupgrade attendedsysupgrade-common owut'))
        self.assertLess(body.index('apk del luci-app-attendedsysupgrade'), body.index('apk upgrade --simulate'))
        self.assertEqual(body.count('apk del luci-app-attendedsysupgrade'), 1)
        self.assertLess(body.index('$pu check'), upgrade)
        self.assertLess(upgrade, body.index('$pu record'))
        # the links busybox takes back are restored before the image is copied, and a failure stops the build
        restore = body.index('$pu alternatives --root / || exit 1')
        self.assertLess(upgrade, restore)
        self.assertLess(restore, body.index('cp -a "$e" $R/'))
        self.assertIn('--out /usr/share/mu300/package-upgrades.json', body)
        # No retained root here: every build upgrades a new container of the imported base and records against the
        # database it copied in the same run, so a failed record leaves nothing for the next build to record only in
        # part (the UMS9632 prepared root is marked instead: platforms/ums9632/tests/test_u30pro_package_state.py).
        head = text[:text.index("/bin/sh -eu -c '")]
        self.assertTrue(head[head.rindex('docker run'):].startswith('docker run --rm '))
        self.assertTrue(head.rstrip().endswith('mu300-$FLAVOUR-base:$VER'))
        self.assertLess(body.index('cp /lib/apk/db/installed /tmp/apk-installed.before'), body.index('apk upgrade --simulate'))

    def test_upgrades_leave_uci_defaults_to_the_first_boot(self):
        # 2026-12-18: the MU300 build upgraded with package scripts on, so in its container each upgraded package's
        # default_postinst ran /etc/uci-defaults (15_odhcpd without /etc/board.json: dhcp.lan dhcpv4 'disabled') and
        # deleted them. Both builders upgrade without scripts; record stops if an upgraded package's defaults are gone.
        text = (TOP / 'openwrt/build-rootfs.sh').read_text()
        body = text[text.index("/bin/sh -eu -c '"):]
        upgrades = re.findall(r'^\s*(?:apk_retry|apk) upgrade\b(?! --simulate)[^\n]*', body, re.M)
        self.assertEqual([u.strip() for u in upgrades], ['apk_retry upgrade --scripts=no --ignore $keep >/dev/null'])
        upgrade = body.index('apk_retry upgrade --scripts=no')
        # what the scripts did that the image needs: the users the new versions ask for (the alternatives follow the
        # record), each before anything is copied into the image
        users = body.index('add_group_and_user "$f"')
        self.assertLess(upgrade, users)
        self.assertLess(users, body.index('$pu record'))
        self.assertIn('for f in /lib/apk/packages/*.rusers; do [ ! -f "$f" ] || add_group_and_user "$f"; done ) || exit 1',
                      body)
        pro = (TOP / 'platforms/ums9632/tools/u30pro-package.py').read_text()
        pro = pro[pro.index('def upgrade_packages('):pro.index('def dependency_inputs(')]
        self.assertIn("['upgrade', '--scripts=no', '--commit-hooks=no', '--ignore', *keep]", pro)
        self.assertIn("upgrades['record']", pro)

    def test_pro_dependencies_upgrade_after_local_packages(self):
        text = (TOP / 'platforms/ums9632/tools/u30pro-package.py').read_text()
        deps = text[text.index('def dependencies():'):text.index('def upgrade_packages(')]
        self.assertLess(deps.index('stage-wifi.py'), deps.index('upgrade_packages(command)'))
        self.assertLess(deps.index('upgrade_packages(command)'), deps.index('DEPENDENCIES).write_text'))
        self.assertIn("'package_upgrades'", text[text.index('def dependency_inputs():'):])

    def test_pro_roots_remove_the_whole_disk_upgrade_like_the_mu300_images(self):
        # rc3: the U30 Pro and F50 Pro roots kept owut and luci-app-attendedsysupgrade (the base carries them) with
        # only their web pages disabled; they flash whole-disk armsr images
        text = (TOP / 'platforms/ums9632/tools/u30pro-package.py').read_text()
        deps = text[text.index('def dependencies():'):text.index('def remove_whole_disk_upgrades(')]
        self.assertLess(deps.index('stage-wifi.py'), deps.index('remove_whole_disk_upgrades(command)'))
        self.assertLess(deps.index('remove_whole_disk_upgrades(command)'), deps.index('upgrade_packages(command)'))
        pro = re.search(r"^WHOLE_DISK_UPGRADES = \(([^)]*)\)", text, re.M).group(1)
        mu300 = re.search(r'^apk del (luci-app-attendedsysupgrade [^>]*?) >/dev/null',
                          (TOP / 'openwrt/build-rootfs.sh').read_text(), re.M).group(1)
        self.assertEqual(re.findall(r"'([^']+)'", pro), mu300.split())
        # a root prepared before the removal is stale: its record has no 'removed'
        self.assertIn("'removed': list(WHOLE_DISK_UPGRADES)", text[text.index('def dependency_inputs():'):])
        self.assertIn("recorded.get('removed') != current['removed']", text)


IMAGE_ROOT = os.environ.get('MU300_IMAGE_ROOT')
# The 25.12.6 release's, and the reviewed odhcpd-ipv6only 2026.12.14's: 15_odhcpd is the same file in both
ODHCPD_DEFAULTS = '74127917302aef81ef1edee7088345314a9e40dbcd3e4ae0a422a70f36ef4e8a'
DHCP_CONFIG = 'a3ab720d8cd674dced9d6c22963a900e700480d9e666285c52c0cf0a418ba5bb'


@unittest.skipUnless(IMAGE_ROOT, 'MU300_IMAGE_ROOT (an extracted MU300 root built from this revision) not set')
class ImageRoot(unittest.TestCase):
    """A built MU300 root: the uci-defaults of the packages its build upgraded are left to the first boot (the images
    built before 2026-12-18 had run them in the build container: 15_odhcpd without /etc/board.json disabled the DHCP of
    the LAN)."""

    def setUp(self):
        self.root = Path(IMAGE_ROOT)
        self.receipt = json.loads((self.root / pu.RECEIPT).read_text(encoding='utf-8'))

    def sha256(self, path):
        return hashlib.sha256((self.root / path).read_bytes()).hexdigest()

    def test_dhcp_is_left_to_the_first_boot(self):
        self.assertIn('odhcpd-ipv6only', {u['name'] for u in self.receipt['upgrades']})
        self.assertEqual(self.sha256('etc/uci-defaults/15_odhcpd'), ODHCPD_DEFAULTS)
        self.assertEqual(self.sha256('etc/config/dhcp'), DHCP_CONFIG)

    def test_the_c_library_is_the_later_releases(self):
        self.assertEqual(pu.target_problems(self.root, pu.load_lock()), [])
        self.assertEqual([t['name'] for t in self.receipt['target']], ['libc'])
        self.assertIn('libc=1.2.5-r5', (self.root / 'etc/apk/world').read_text().split())

    def test_every_upgraded_package_keeps_its_uci_defaults(self):
        found = pu.first_boot_defaults(self.root, [u['name'] for u in self.receipt['upgrades']])
        self.assertTrue(found)
        self.assertEqual([f'{n}: {p}' for n, p in found if not (self.root / p.lstrip('/')).is_file()], [])


if __name__ == '__main__':
    unittest.main()
