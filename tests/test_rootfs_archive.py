"""tools/rootfs-archive.py: one canonical tar form for every image's root filesystem."""
import io
import runpy
import tarfile
import tempfile
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
LIB = runpy.run_path(str(TOP / 'tools/rootfs-archive.py'))
EPOCH = 1796000000


def entry(name, data=None, **fields):
    info = tarfile.TarInfo(name)
    for key, value in fields.items():
        setattr(info, key, value)
    if data is not None:
        info.size = len(data)
    return info, data


def archive(path, entries, fmt=tarfile.GNU_FORMAT):
    with tarfile.open(path, 'w:gz', format=fmt) as out:
        for info, data in entries:
            out.addfile(info, io.BytesIO(data) if data is not None else None)


def read(path):
    with tarfile.open(path, 'r:gz') as t:
        return [(m, t.extractfile(m).read() if m.isfile() else None) for m in t.getmembers()]


class Canonical(unittest.TestCase):
    def setUp(self):
        self.dir = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = self.dir / 'mu300-openwrt.tar.gz'
        long = './usr/share/' + 'deep/' * 25 + 'file.txt'
        archive(self.path, [
            entry('.', type=tarfile.DIRTYPE, mode=0o755, mtime=11),
            entry('./usr/bin/hard', type=tarfile.LNKTYPE, linkname='./usr/bin/tool', mode=0o755, mtime=12),
            entry('./usr', type=tarfile.DIRTYPE, mode=0o755, mtime=13),
            entry('./usr/bin', type=tarfile.DIRTYPE, mode=0o755, mtime=14),
            entry('./usr/bin/tool', b'#!/bin/sh\n', mode=0o4755, uid=0, gid=0, uname='root', gname='root', mtime=15),
            entry('./etc/shadow', b'root:x\n', mode=0o600, uid=0, gid=42, uname='root', gname='shadow', mtime=16),
            entry('./etc', type=tarfile.DIRTYPE, mode=0o755, mtime=17),
            entry('./usr/bin/sh', type=tarfile.SYMTYPE, linkname='busybox', mode=0o777, mtime=18),
            entry(long, b'long name\n', mode=0o644, mtime=19),
        ])

    def test_names_order_time_and_content(self):
        LIB['canonicalize'](self.path, EPOCH)
        got = read(self.path)
        names = [m.name for m, _ in got]
        self.assertNotIn('.', names)
        self.assertFalse(any(n.startswith('./') for n in names))
        self.assertEqual(names[-1], 'usr/bin/hard', 'hard links come after every other member')
        self.assertEqual(names[:-1], sorted(names[:-1]))
        self.assertEqual({m.mtime for m, _ in got}, {EPOCH})
        by = {m.name: (m, d) for m, d in got}
        tool, data = by['usr/bin/tool']
        self.assertEqual((data, tool.mode, tool.uname), (b'#!/bin/sh\n', 0o4755, 'root'))
        shadow, data = by['etc/shadow']
        self.assertEqual((data, shadow.mode, shadow.gid, shadow.gname), (b'root:x\n', 0o600, 42, 'shadow'))
        self.assertEqual(by['usr/bin/hard'][0].linkname, 'usr/bin/tool')
        self.assertEqual(by['usr/bin/sh'][0].linkname, 'busybox')
        self.assertIn('usr/share/' + 'deep/' * 25 + 'file.txt', by)
        with tarfile.open(self.path, 'r:gz') as t:
            self.assertFalse(any(m.pax_headers for m in t.getmembers()))

    def test_idempotent_and_independent_of_input_order_and_format(self):
        LIB['canonicalize'](self.path, EPOCH)
        first = self.path.read_bytes()
        LIB['canonicalize'](self.path, EPOCH)
        self.assertEqual(self.path.read_bytes(), first)
        # The same files written by another tool (PAX, other order, other times) give the same bytes.
        other = self.dir / 'other.tar.gz'
        entries = [(m, d) for m, d in read(self.path)]
        for info, _ in entries:
            info.mtime = 1795974462.25
        archive(other, list(reversed(entries)), fmt=tarfile.PAX_FORMAT)
        LIB['canonicalize'](other, EPOCH)
        self.assertEqual(other.read_bytes(), first)
        self.assertEqual(self.path.read_bytes()[4:8], b'\0\0\0\0', 'no time in the gzip header')

    def test_extended_attributes_and_broken_archives_are_refused(self):
        bad = self.dir / 'xattr.tar.gz'
        info, data = entry('usr/bin/ping', b'x', mode=0o755)
        info.pax_headers = {'SCHILY.xattr.security.capability': 'cap'}
        archive(bad, [(info, data)], fmt=tarfile.PAX_FORMAT)
        before = bad.read_bytes()
        with self.assertRaisesRegex(ValueError, 'SCHILY.xattr.security.capability'):
            LIB['canonicalize'](bad, EPOCH)
        self.assertEqual(bad.read_bytes(), before, 'a refused archive is left unchanged')
        dup = self.dir / 'dup.tar.gz'
        archive(dup, [entry('./a', b'1'), entry('a', b'2')])
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            LIB['canonicalize'](dup, EPOCH)
        dangling = self.dir / 'dangling.tar.gz'
        archive(dangling, [entry('a', type=tarfile.LNKTYPE, linkname='missing')])
        with self.assertRaisesRegex(ValueError, 'outside the archive'):
            LIB['canonicalize'](dangling, EPOCH)

    def test_a_build_host_owner_is_refused(self):
        # dikeckaan/mu300-linux#558/#560: a file taken from the build host keeps its builder's uid (1001 on a CI
        # runner); /opt/mu300 is root's. System accounts (gid 42 above) and nobody stay as they are.
        for fields in (dict(uid=1001, gid=1001), dict(uid=0, gid=1000), dict(uid=70000, gid=0)):
            path = self.dir / 'host.tar.gz'
            archive(path, [entry('./etc/x', b'x\n', mode=0o644, **fields)])
            before = path.read_bytes()
            with self.assertRaisesRegex(ValueError, 'build host owner.*etc/x'):
                LIB['canonicalize'](path, EPOCH)
            self.assertEqual(path.read_bytes(), before, 'a refused archive is left as it was')
        path = self.dir / 'opt.tar.gz'
        archive(path, [entry('./opt/mu300/lib/release.pub', b'k\n', mode=0o644, uid=0, gid=5)])
        with self.assertRaisesRegex(ValueError, 'opt/mu300/lib/release.pub'):
            LIB['canonicalize'](path, EPOCH)
        archive(path, [entry('./var/empty', type=tarfile.DIRTYPE, mode=0o755, uid=65534, gid=65534),
                       entry('./etc/shadow', b'root:x\n', mode=0o600, uid=0, gid=42)])
        self.assertEqual(LIB['canonicalize'](path, EPOCH), 2)

    def test_both_build_families_canonicalize_before_hashing(self):
        rootfs = (TOP / 'openwrt/build-rootfs.sh').read_text(encoding='utf-8')
        strip = rootfs.index('python3 "$TOP/openwrt/no-vpn-payload.py"')
        canonical = rootfs.index('python3 "$TOP/tools/rootfs-archive.py"')
        self.assertLess(strip, canonical)
        package = (TOP / 'platforms/ums9632/tools/u30pro-package.py').read_text(encoding='utf-8')
        written = package.index("tarfile.open(package_root/'mu300-openwrt.tar.gz','w:gz'")
        canonical = package.index("canonical['canonicalize'](package_root/'mu300-openwrt.tar.gz'")
        hashed = package.index("tools/tf-payload-manifest.py'))['manifest'](package_root)")
        self.assertLess(written, canonical)
        self.assertLess(canonical, hashed)

    def test_mu300_package_checks_read_canonical_names(self):
        # The B16 build stopped here: the required-file list compared "./NAME" with canonical names.
        script = (TOP / 'tools/build-openwrt-tf-magisk.sh').read_text(encoding='utf-8')
        self.assertIn('''tar -tzf "$ROOTFS" | sed 's|^[.]/||; s|^|./|' > "$ROOTFS_LIST"''', script)
        self.assertIn('tar -xOzf "$ROOTFS" etc/config/luci', script)
        self.assertNotIn('tar -xOzf "$ROOTFS" ./', script)


if __name__ == '__main__':
    unittest.main()
