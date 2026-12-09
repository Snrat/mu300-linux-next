#!/usr/bin/env python3
"""Rewrite a root filesystem archive in the one canonical form every image uses.

Both build families (openwrt/build-rootfs.sh for UMS9620, u30pro-package.py for
UMS9632) pass their mu300-openwrt.tar.gz through canonicalize() before any hash
of it is recorded. Then a file that is the same in two images is the same tar
member, byte for byte, and the Fusion bundle stores it once.

The canonical form:
- member names have no "./" prefix and there is no entry for the root itself;
- every member's modification time is the source commit time (SOURCE_DATE_EPOCH,
  else the repository's last commit), the same for every image of one build;
- GNU format, no PAX records (a PAX record that carries more than the standard
  path/size/owner/time fields, such as an extended attribute, is refused, never
  dropped);
- members sorted by name, hard links after every other member;
- gzip with no name or time in its header.
Content, mode, owner, group, link targets and device numbers are kept as they are.
An owner or group of a build host's user is refused: see foreign_owner().

usage: rootfs-archive.py ARCHIVE [--mtime EPOCH]
"""
import argparse
import gzip
import io
import os
from pathlib import Path
import subprocess
import tarfile
import tempfile

TOP = Path(__file__).resolve().parents[1]
# PAX keys that only restate fields the GNU header carries (or that do not survive anyway).
PLAIN_PAX = {'path', 'linkpath', 'size', 'uid', 'gid', 'uname', 'gname', 'mtime', 'atime', 'ctime'}


def source_epoch(repo=TOP):
    """The build's single timestamp: SOURCE_DATE_EPOCH, else the last commit's time."""
    value = os.environ.get('SOURCE_DATE_EPOCH')
    if value is None:
        value = subprocess.run(['git', '-C', str(repo), 'log', '-1', '--format=%ct'],
                               capture_output=True, text=True, check=True).stdout.strip()
    if not value.isdigit():
        raise ValueError('Invalid source time for the root filesystem archive: %r' % value)
    return int(value)


def canonical_name(name):
    while name.startswith('./'):
        name = name[2:]
    return name.rstrip('/')


def members(archive):
    """Read every member (with its data) in canonical form."""
    seen = set()
    with tarfile.open(archive, 'r|*') as source:
        for member in source:
            name = canonical_name(member.name)
            if name in ('', '.'):
                continue
            extra = set(member.pax_headers) - PLAIN_PAX
            if extra:
                raise ValueError('%s: archive member carries %s; refusing to drop it' % (name, ', '.join(sorted(extra))))
            if name in seen:
                raise ValueError('Duplicate archive member: ' + name)
            seen.add(name)
            data = source.extractfile(member).read() if member.isfile() else None
            info = tarfile.TarInfo(name)
            info.type = member.type
            info.mode = member.mode
            info.uid, info.gid = member.uid, member.gid
            info.uname, info.gname = member.uname, member.gname
            info.linkname = canonical_name(member.linkname) if member.islnk() else member.linkname
            info.devmajor, info.devminor = member.devmajor, member.devminor
            info.size = len(data) if data is not None else 0
            yield info, data


def foreign_owner(info):
    """A member the build took from the host with its builder's ids. Image files belong to the system: root, the
    system accounts below 1000 (shadow, ...) and nobody (65534). A uid or gid from 1000 up is a build host's user
    (a CI runner's 1001, a desktop's 1000), and on the device the next account someone adds would own the file;
    everything of /opt/mu300 is root's. dikeckaan/mu300-linux#558/#560: images shipped /opt/mu300/lib/release.pub as
    1001:1001, and their updater refused every update after it. Ours were root's (1.2.1, checked 2026-12-09)."""
    if any(i >= 1000 and i != 65534 for i in (info.uid, info.gid)):
        return True
    return (info.name == 'opt/mu300' or info.name.startswith('opt/mu300/')) and (info.uid, info.gid) != (0, 0)


def write(entries, destination, epoch):
    entries = sorted(entries, key=lambda entry: (entry[0].islnk(), entry[0].name))
    with open(destination, 'wb') as raw, \
            gzip.GzipFile(filename='', fileobj=raw, mode='wb', compresslevel=6, mtime=0) as compressed, \
            tarfile.open(fileobj=compressed, mode='w', format=tarfile.GNU_FORMAT) as archive:
        for info, data in entries:
            info.mtime = epoch
            archive.addfile(info, io.BytesIO(data) if data is not None else None)
    return len(entries)


def canonicalize(archive, epoch):
    """Rewrite ARCHIVE in place in canonical form; return the number of members."""
    archive = Path(archive)
    entries = list(members(archive))
    names = {info.name for info, _ in entries}
    foreign = ['%s (%d:%d)' % (info.name, info.uid, info.gid) for info, _ in entries if foreign_owner(info)]
    if foreign:
        raise ValueError('%d archive members keep a build host owner, e.g. %s' % (len(foreign), ', '.join(foreign[:3])))
    for info, _ in entries:
        if info.islnk() and info.linkname not in names:
            raise ValueError('Hard link to a file outside the archive: %s -> %s' % (info.name, info.linkname))
    fd, temporary = tempfile.mkstemp(prefix=archive.name + '.canonical.', dir=archive.parent)
    os.close(fd)
    try:
        count = write(entries, temporary, epoch)
        os.chmod(temporary, archive.stat().st_mode & 0o777)
        os.replace(temporary, archive)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)
    return count


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('archive', type=Path)
    parser.add_argument('--mtime', type=int, help='member time (default: SOURCE_DATE_EPOCH or the last commit)')
    args = parser.parse_args(argv)
    epoch = args.mtime if args.mtime is not None else source_epoch()
    count = canonicalize(args.archive, epoch)
    print('Canonical root filesystem archive: %d members, time %d' % (count, epoch), flush=True)


if __name__ == '__main__':
    main()
