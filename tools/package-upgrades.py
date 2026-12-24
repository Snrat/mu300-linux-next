#!/usr/bin/env python3
"""Upgrade an image's packages to the reviewed versions of its distribution's feeds.

The images start from the official OpenWrt armsr rootfs and only `apk add` packages, so what the rootfs already
carried stayed at its release version (the B25 images were 39 packages behind the 25.12.6 feeds). The reviewed list
openwrt/package-upgrades.json names the target version of every package an upgrade may change and the packages held
back, each hold with its reason. Both builders run, after all their `apk add`:

  package-upgrades.py target-fetch --dir D                 the packages of a later point release (below), pinned
  package-upgrades.py target --root R --dir D              install them in R (the U30 Pro builder: install_target)
  package-upgrades.py ignore --root R                      the names for `apk upgrade --ignore`
  apk upgrade --simulate --ignore NAMES > PLAN
  package-upgrades.py check  --root R --plan PLAN          stop unless PLAN is exactly reviewed upgrades
  apk upgrade --scripts=no --ignore NAMES
  package-upgrades.py record --root R --plan PLAN --before DB --out RECEIPT
                                                           also stops when an upgraded package's uci-defaults are gone
  package-upgrades.py alternatives --root R                put back the links other packages took from busybox

(openwrt/build-rootfs.sh in its build container, platforms/ums9632/tools/u30pro-package.py on the prepared root,
which applies the alternatives itself.)

Never upgraded: kernel and kmod-* (the base system's kernel records stay, docs/NATIVE-KERNEL-APK.zh-CN.md), every
package pinned in world (local builds are pinned by checksum: hostapd/wpad, wifi-scripts, libiwinfo, block-mount,
lpac, Aurora; base-files and libc by version) and the list's holds. A planned upgrade of a package built from the
same source as a pinned local build stops the build: rebuild the local package from that source instead of mixing
versions. Anything else in the plan that the list does not name, at that version, stops it too; the feeds change
every day. Refresh the list from what the build left (`refresh --plan PLAN... [--db INSTALLED] --write`), review
the changes, commit, build again.

The target feed (libc, dropbear, mtd, the kernel's packages) is another matter: each point release has its own, so the
feeds of the images' release never show what a later one fixed in it, and a fix can come under an unchanged version:
25.12.7's libc 1.2.5-r5 has musl's CVE-2026-107891 fix, 25.12.6's libc 1.2.5-r5 does not. The list's "target" section
names the later release, the packages taken from it (file, SHA-256, the installed files' SHA-256) and those left with
the reason. World keeps the base system's own entry (libc=1.2.5-r5): apk leaves an installed package of a satisfying
version alone, so neither `apk upgrade` nor `apk add` on the device brings the old one back.

  package-upgrades.py target-check [--release X] [--warn]  compare the signed sha256sums of the images' release and
      of the newest point release (or X) by file hash; name what the list does not. --warn (the builds): only say so,
      also when the network or the signature check fails

  package-upgrades.py notes [--lang zh|en] RECEIPT|ROOTFS.tar.gz|RELEASE.zip ...
      the images' upgrades as a Markdown table, for the release notes (fusion-release.py index --notes-zh/-en);
      any one ZIP of a Fusion release holds every product's image

Python standard library only; it runs with the image's python3 inside the build container as well.
"""
import argparse
import fnmatch
import hashlib
import io
import json
import os
import re
import runpy
import subprocess
import sys
import tarfile
import tempfile
import urllib.request
import zipfile
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
LOCK = TOP / 'openwrt/package-upgrades.json'
RECEIPT = 'usr/share/mu300/package-upgrades.json'
DOWNLOADS = 'https://downloads.openwrt.org/'
TARGET_FEED = DOWNLOADS + 'releases/{release}/targets/armsr/armv8/'
KERNEL = ('kernel', 'kmod-*')
PLAN_LINE = re.compile(r'^\(\s*\d+/\d+\)\s+(\w+)\s+(\S+)\s+\((.*)\)\s*$')


class Stop(Exception):
    """A plan or an image the reviewed list does not allow."""


def load_lock(path=LOCK):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    if data.get('format') != 1 or not isinstance(data.get('upgrades'), dict) or not isinstance(data.get('hold'), list):
        raise Stop(f'{path}: not a format 1 package upgrade list')
    for hold in data['hold']:
        if not hold.get('names') or not str(hold.get('reason', '')).strip():
            raise Stop(f'{path}: every hold needs names and a reason')
    check_target(path, data.get('target'))
    return data


def check_target(path, target):
    """The optional "target" section: the packages of a later point release's target feed, taken or left."""
    if target is None:
        return
    if not re.fullmatch(r'[0-9]+(\.[0-9]+)+', str(target.get('release'))) or not target.get('key'):
        raise Stop(f'{path}: the target section needs a release and its signing key')
    for row in target.get('take', []) + target.get('leave', []):
        if (not row.get('name') or not str(row.get('reason', '')).strip() or
                target_package(row.get('file', '')) is None or target_package(row['file'])[0] != row['name'] or
                not re.fullmatch('[0-9a-f]{64}', str(row.get('sha256')))):
            raise Stop(f'{path}: every target package needs its name, file, sha256 and a reason: {row.get("name")}')
    for row in target.get('take', []):
        if not row.get('files') or not all(re.fullmatch('[0-9a-f]{64}', v) for v in row['files'].values()):
            raise Stop(f'{path}: {row["name"]} needs the SHA-256 of the files that tell it from the base system\'s')


def lock_digest(path=LOCK):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def installed(root):
    """{name: {'version', 'origin'}} from ROOT/lib/apk/db/installed."""
    found = {}
    text = (Path(root) / 'lib/apk/db/installed').read_text(encoding='utf-8', errors='replace')
    for block in text.split('\n\n'):
        fields = {}
        for line in block.splitlines():
            if len(line) > 2 and line[1] == ':' and line[0] in 'PVo':
                fields.setdefault(line[0], line[2:])
        if 'P' in fields:
            found[fields['P']] = {'version': fields.get('V', ''), 'origin': fields.get('o', '')}
    return found


def pinned(root):
    """World entries with a version or checksum constraint ('name=1.0', 'name><Q1...'): their names."""
    names = set()
    for entry in (Path(root) / 'etc/apk/world').read_text(encoding='utf-8').split():
        name = re.split(r'[<>=~]', entry, maxsplit=1)[0].split('@', 1)[0]
        if name != entry.split('@', 1)[0]:
            names.add(name)
    return names


def distribution(root):
    values = {}
    for line in (Path(root) / 'etc/openwrt_release').read_text(encoding='utf-8').splitlines():
        key, _, value = line.partition('=')
        values[key.strip()] = value.strip().strip('\'"')
    return f"{values.get('DISTRIB_ID', '?')} {values.get('DISTRIB_RELEASE', '?')}"


def check_distribution(root, lock):
    have = distribution(root)
    if have != lock.get('distribution'):
        raise Stop(f"the reviewed package list is for {lock.get('distribution')}, this root is {have}")


def held(name, lock):
    for hold in lock['hold']:
        if any(fnmatch.fnmatchcase(name, p) for p in hold['names']):
            return hold['reason']
    return None


def ignore_names(root, lock):
    """Installed packages an upgrade must leave alone."""
    check_distribution(root, lock)
    pins = pinned(root)
    return sorted(n for n in installed(root)
                  if n in pins or held(n, lock) or any(fnmatch.fnmatchcase(n, p) for p in KERNEL))


def parse_plan(text):
    """[(action, name, detail)] and whether apk finished with OK."""
    actions, ok, errors = [], False, []
    for line in text.splitlines():
        m = PLAN_LINE.match(line.strip())
        if m:
            actions.append(m.groups())
        elif line.startswith('OK:'):
            ok = True
        elif line.startswith('ERROR') or ' error' in line:
            errors.append(line.strip())
    return actions, ok, errors


def source_version(version):
    """2026.11.28~c67b30a5 of 2026.11.28~c67b30a5-r1001: the upstream source, without the package release."""
    return re.sub(r'-r[0-9]+$', '', version or '')


def check_plan(root, lock, text):
    """The planned upgrades as {name: (from, to)}; raises Stop with every problem found."""
    check_distribution(root, lock)
    db, pins = installed(root), pinned(root)
    local_origins = {db[n]['origin']: n for n in pins if n in db and db[n]['origin']}
    actions, ok, errors = parse_plan(text)
    problems, plan = list(errors), {}
    if not ok:
        problems.append('apk did not finish the simulation (no OK line)')
    for action, name, detail in actions:
        if action != 'Upgrading':
            problems.append(f'{action} {name} ({detail}): an upgrade only upgrades')
            continue
        old, _, new = detail.partition(' -> ')
        if any(fnmatch.fnmatchcase(name, p) for p in KERNEL):
            problems.append(f'{name} {old} -> {new}: kernel records stay as the base system has them')
        elif name in pins:
            problems.append(f'{name} {old} -> {new}: pinned in world')
        elif held(name, lock):
            problems.append(f'{name} {old} -> {new}: held ({held(name, lock)})')
        elif (db.get(name, {}).get('origin') in local_origins and
              source_version(db[local_origins[db[name]['origin']]]['version']) != source_version(new)):
            # a local build pinned in world (the MU300 libiwinfo with its AP scan patch): its siblings move only to
            # the source it was rebuilt from
            problems.append(f'{name} {old} -> {new}: built from the same source as the local {local_origins[db[name]["origin"]]}; '
                            f'rebuild that package from the new source first')
        elif lock['upgrades'].get(name) != new:
            want = lock['upgrades'].get(name)
            problems.append(f'{name} {old} -> {new}: not reviewed' + (f' (the list has {want})' if want else ''))
        plan[name] = (old, new)
    if problems:
        raise Stop('the planned package upgrades differ from openwrt/package-upgrades.json:\n  ' + '\n  '.join(problems)
                   + '\nRefresh the list from this plan (package-upgrades.py refresh --plan PLAN --write), review it, '
                   'commit and build again.')
    return plan


def target_package(file):
    """(name, version) of an APK's file name, or None."""
    m = re.fullmatch(r'(.+)-([0-9][^-]*(?:-r[0-9]+)?)\.apk', file)
    return m.groups() if m else None


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def download(url):
    request = urllib.request.Request(url, headers={'User-Agent': 'mu300-package-upgrades/1'})
    with urllib.request.urlopen(request, timeout=30) as source:
        return source.read()


def target_file(row, directory):
    """The pinned APK of ROW in DIRECTORY, checked."""
    path = Path(directory) / row['file']
    if not path.is_file():
        raise Stop(f'{path} is missing: package-upgrades.py target-fetch --dir {directory}')
    if digest(path) != row['sha256']:
        raise Stop(f'{path} is not the reviewed package (SHA-256 {row["sha256"]})')
    return path


def fetch_target(lock, directory):
    """Download the taken target packages DIRECTORY lacks; a later build finds them there and needs no network."""
    paths, target = [], lock.get('target') or {}
    for row in target.get('take', []):
        path = Path(directory) / row['file']
        if not path.exists():
            data = download(TARGET_FEED.format(release=target['release']) + 'packages/' + row['file'])
            if hashlib.sha256(data).hexdigest() != row['sha256']:
                raise Stop(f'{row["file"]} of OpenWrt {target["release"]} is not the reviewed package')
            path.parent.mkdir(parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix=path.name + '.', delete=False) as part:
                part.write(data)
            os.chmod(part.name, 0o644)
            os.replace(part.name, path)
        paths.append(target_file(row, directory))
    return paths


def install_target(root, lock, directory, apk=('apk',), seen=None):
    """Install the taken target packages in ROOT with the command APK, which sees DIRECTORY as SEEN. Only a package
    of the version the base system has: apk pins a package it adds from a file by checksum in world, and world gets
    the base system's entries back, which the new package satisfies as well. Without that, the pin would stand in the
    way of a libc that a user or a later feed brings."""
    check_distribution(root, lock)
    rows = (lock.get('target') or {}).get('take', [])
    if not rows:
        return []
    have = installed(root)
    for row in rows:
        target_file(row, directory)
        name, version = target_package(row['file'])
        if have.get(name, {}).get('version') != version:
            raise Stop(f'{name}: the image has {have.get(name, {}).get("version")}; only the same version, {version}, '
                       'is replaced from the target feed')
    world = Path(root) / 'etc/apk/world'
    before = world.read_bytes()
    try:
        subprocess.run([*apk, 'add', '--scripts=no', '--commit-hooks=no', '--no-network', '--allow-untrusted',
                        *(f'{seen or directory}/{row["file"]}' for row in rows)], check=True)
    finally:
        world.write_bytes(before)
    problems = target_problems(root, lock)
    now = installed(root)
    problems += [f'{n}: {have.get(n, {}).get("version")} -> {now.get(n, {}).get("version")}'
                 for n in sorted(set(have) | set(now)) if have.get(n) != now.get(n)]
    if problems:
        raise Stop('the target packages changed something else, or not what the list names:\n  ' + '\n  '.join(problems))
    return [row['name'] for row in rows]


def taken(root, lock):
    """The list's taken target packages that ROOT has."""
    have = installed(root)
    return [row for row in (lock.get('target') or {}).get('take', []) if row['name'] in have]


def target_problems(root, lock):
    """Files of ROOT that are not those of the taken target packages: the version cannot tell."""
    return [f'{row["name"]}: /{path} is not the one of OpenWrt {lock["target"]["release"]}\'s {row["file"]}'
            for row in taken(root, lock) for path, want in row['files'].items()
            if not (Path(root) / path).is_file() or digest(Path(root) / path) != want]


def signed_sums(release, key):
    """{package file: SHA-256} of RELEASE's target feed, from its sha256sums with a valid usign signature by KEY."""
    base = TARGET_FEED.format(release=release)
    sums, signature = download(base + 'sha256sums'), download(base + 'sha256sums.sig')
    with tempfile.TemporaryDirectory() as folder:
        files = Path(folder) / 'sha256sums', Path(folder) / 'sha256sums.sig'
        files[0].write_bytes(sums)
        files[1].write_bytes(signature)
        why = runpy.run_path(str(TOP / 'tools/usign-verify.py'))['verify'](
            TOP / 'openwrt/keys/usign' / key, files[1], files[0])
    if why:
        raise Stop(f'{base}sha256sums: {why}')
    return dict((name, want) for want, name in
                re.findall(r'^([0-9a-f]{64}) \*packages/(\S+\.apk)$', sums.decode(), re.M))


def newest_release(base):
    """The newest point release of BASE's series that downloads.openwrt.org lists (25.12.6: 25.12.*)."""
    series = base.rsplit('.', 1)[0]
    listed = json.loads(download(DOWNLOADS + '.versions.json'))['versions_list']
    points = [int(v.rsplit('.', 1)[1]) for v in listed if re.fullmatch(re.escape(series) + r'\.[0-9]+', v)]
    return f'{series}.{max(points + [int(base.rsplit(".", 1)[1])])}'


def target_changes(old, new):
    """[(name, file before or None, file, SHA-256)] of the packages whose file differs between two target feeds
    ({file: SHA-256}), whatever their versions say; the kernel's packages aside."""
    before = {}
    for file, want in old.items():
        before[target_package(file)[0]] = file, want
    return [(name, before.get(name, (None, None))[0], file, want)
            for file, want in sorted(new.items()) for name in [target_package(file)[0]]
            if not any(fnmatch.fnmatchcase(name, p) for p in KERNEL) and before.get(name, (None, None))[1] != want]


def check_target_feed(lock, release=None):
    """(newest release, the changes the list neither takes nor leaves, as text)."""
    base = lock['distribution'].split()[-1]
    target = lock.get('target') or {}
    release = release or newest_release(base)
    if release == base:
        return release, []
    known = {(row['name'], row['sha256']) for row in target.get('take', []) + target.get('leave', [])}
    changes = target_changes(signed_sums(base, target['key']), signed_sums(release, target['key']))
    return release, [f'{name}: {before or "(new)"} -> {file}' +
                     (' (same version, other content)' if before == file else '')
                     for name, before, file, want in changes if (name, want) not in known]


def first_boot_defaults(root, names):
    """[(name, /etc/uci-defaults/...)] that the packages NAMES install: an upgrade leaves them to the device's first
    boot. With package scripts on, apk runs each upgraded package's post-upgrade script, and OpenWrt's default_postinst
    sources the package's uci-defaults there and deletes them whenever IPKG_INSTROOT is empty, as it is in a build
    container: 15_odhcpd then found no /etc/board.json and disabled the LAN's DHCP (docs/FINDINGS.md, 2026-12-18)."""
    found = []
    for name in sorted(names):
        listing = Path(root) / 'lib/apk/packages' / f'{name}.list'
        if listing.is_file():
            found += [(name, line.strip()) for line in listing.read_text(encoding='utf-8', errors='replace').splitlines()
                      if line.startswith('/etc/uci-defaults/')]
    return found


def record(root, lock, text, before_db, lock_sha=None):
    """After the upgrade: verify it and return the receipt."""
    plan = check_plan_after(lock, text)
    before = parse_db_text(before_db)
    after = installed(root)
    problems = []
    for name, (old, new) in plan.items():
        if after.get(name, {}).get('version') != new:
            problems.append(f'{name}: {after.get(name, {}).get("version")} installed, {new} planned')
    for name, info in before.items():
        if name in plan:
            continue
        now = after.get(name, {}).get('version')
        if now != info['version']:
            problems.append(f'{name}: changed from {info["version"]} to {now} outside the plan')
    for name in sorted(set(after) - set(before)):
        problems.append(f'{name}: installed by the upgrade')
    problems += [f'{name}: {path} is gone, so the package\'s scripts ran it in the build'
                 for name, path in first_boot_defaults(root, plan) if not (Path(root) / path.lstrip('/')).is_file()]
    pins = pinned(root)
    for name, want in lock['upgrades'].items():
        have = after.get(name, {}).get('version')
        # a local build pinned in world has its own package release (r1001): the source is what must match
        if have is not None and name in pins and source_version(have) == source_version(want):
            continue
        if have is not None and have != want:
            problems.append(f'{name}: the image has {have}, the reviewed list {want}')
    problems += target_problems(root, lock)
    if problems:
        raise Stop('the upgraded image does not match the reviewed package list:\n  ' + '\n  '.join(problems)
                   + '\nA package added at a newer version than the list names: refresh the list (package-upgrades.py '
                   'refresh --plan PLAN --db INSTALLED --write), review it, commit and build again.')
    return {'format': 1, 'distribution': lock['distribution'], 'reviewed': lock.get('reviewed'),
            'list_sha256': lock_sha, 'held': sorted({n for n in after if held(n, lock)}),
            'target': [{'name': row['name'], 'version': target_package(row['file'])[1],
                        'release': lock['target']['release'], 'sha256': row['sha256']}
                       for row in taken(root, lock)],
            'upgrades': [{'name': n, 'from': plan[n][0], 'to': plan[n][1]} for n in sorted(plan)]}


def alternatives(root):
    """Point every link named in lib/apk/packages/*.alternatives at its highest priority; returns what changed.

    busybox carries its applet links as package files, so upgrading it puts them back over the links other packages
    took (/sbin/ip of ip-full, /usr/bin/flock of flock), and only those packages' own install scripts would restore
    them. fusion-1.3.3-batch1 shipped busybox's ip that way: no `ip monitor`, so no IPv6 neighbour learning."""
    root = Path(root)
    offers = {}
    for manifest in sorted((root / 'lib/apk/packages').glob('*.alternatives')):
        for row in manifest.read_text(encoding='utf-8').split():
            parts = row.split(':')
            if len(parts) != 3 or not parts[0].isdigit() or not all(
                    n.startswith('/') and '..' not in n.split('/') for n in parts[1:]):
                raise Stop(f'{manifest}: invalid alternative {row}')
            offers.setdefault(parts[1], set()).add((int(parts[0]), parts[2]))
    changed = []
    for link, offered in sorted(offers.items()):
        best = max(offered)[0]
        targets = sorted(target for priority, target in offered if priority == best)
        if len(targets) > 1:
            raise Stop(f'{link}: {" and ".join(targets)} have the same priority {best}')
        target, path = targets[0], root / link.lstrip('/')
        if not (root / target.lstrip('/')).is_file():
            raise Stop(f'{link}: its alternative {target} is missing')
        now = os.readlink(path) if path.is_symlink() else None
        if now == target:
            continue
        if now is None and path.exists():
            raise Stop(f'{link} is a file, not a link to {target}')
        path.unlink(missing_ok=True)
        path.symlink_to(target)
        changed.append((link, now, target))
    return changed


def check_plan_after(lock, text):
    actions, ok, errors = parse_plan(text)
    if errors or not ok or any(a != 'Upgrading' for a, _, _ in actions):
        raise Stop('the recorded plan is not a checked upgrade plan')
    return {name: tuple(detail.split(' -> ', 1)) for _, name, detail in actions}


def parse_db_text(text):
    found = {}
    for block in text.split('\n\n'):
        p = re.search(r'^P:(.*)$', block, re.M)
        v = re.search(r'^V:(.*)$', block, re.M)
        if p:
            found[p.group(1)] = {'version': v.group(1) if v else ''}
    return found


def refresh(lock, plans, db_text=None):
    """The list with the targets of PLANS (texts) for every package they upgrade, and with the version DB_TEXT (an
    installed database after `apk add`) has of a listed package that was installed at another version; and the
    changes."""
    targets, changes = dict(lock['upgrades']), []
    for name, info in (parse_db_text(db_text) if db_text else {}).items():
        if name in targets and targets[name] != info['version']:
            changes.append(f'{name}: {targets[name]} -> {info["version"]}')
            targets[name] = info['version']
    for text in plans:
        actions, ok, errors = parse_plan(text)
        if errors or not ok:
            raise Stop('a plan did not finish: ' + '; '.join(errors or ['no OK line']))
        for action, name, detail in actions:
            if action != 'Upgrading':
                raise Stop(f'{action} {name}: only upgrades can be reviewed into the list')
            new = detail.split(' -> ', 1)[1]
            if targets.get(name) != new:
                changes.append(f'{name}: {targets.get(name) or "(new)"} -> {new}')
                targets[name] = new
    data = dict(lock)
    data['upgrades'] = dict(sorted(targets.items()))
    return data, changes


def read_receipts(path):
    """[(label, receipt)] of a source: a receipt, a root filesystem archive, or a release ZIP. A Fusion bundle
    (fusion-bundle.json; tools/fusion-bundle.py) gives one per product, whose root filesystem is the concatenation of
    its parts under components/; an older per-model release gives the receipt of its mu300-openwrt.tar.gz."""
    path = Path(path)
    if path.suffix == '.json':
        return [(path.name, json.loads(path.read_text(encoding='utf-8')))]
    if path.suffix == '.zip':
        with zipfile.ZipFile(path) as z:
            names = set(z.namelist())
            if 'fusion-bundle.json' in names:
                bundle = json.loads(z.read('fusion-bundle.json'))
                receipts = []
                for product, payload in sorted(bundle['payloads'].items()):
                    rootfs = payload['rootfs']
                    data = b''.join(z.read('components/' + part) for part in rootfs['parts'])
                    if hashlib.sha256(data).hexdigest() != rootfs['sha256']:
                        raise Stop(f'{path.name}: the root filesystem of {product} does not match its checksum')
                    receipts.append((product, _tar_receipt(io.BytesIO(data))))
                return receipts
            name = next((n for n in sorted(names) if n.endswith('mu300-openwrt.tar.gz')), None)
            if name is None:
                raise Stop(f'{path.name}: neither a Fusion bundle nor a release with mu300-openwrt.tar.gz')
            return [(path.name, _tar_receipt(io.BytesIO(z.read(name))))]
    with open(path, 'rb') as f:
        return [(path.name, _tar_receipt(f))]


def _tar_receipt(stream):
    with tarfile.open(fileobj=stream, mode='r:gz') as t:
        for member in t:
            if member.name.removeprefix('./') == RECEIPT:
                return json.loads(t.extractfile(member).read())
    raise Stop('no ' + RECEIPT + ' in the image')


def notes(receipts, lang='zh'):
    """A Markdown table of the upgrades in RECEIPTS ([(label, receipt)])."""
    rows = {}
    for label, receipt in receipts:
        for u in receipt['upgrades']:
            rows.setdefault((u['name'], u['to']), {}).setdefault(u['from'], []).append(label)
        for t in receipt.get('target', []):  # the same version from a later release's target feed
            build = f'{t["version"]} (OpenWrt {t["release"]})'
            rows.setdefault((t['name'], build), {}).setdefault(t['version'], []).append(label)
    held = sorted({n for _, r in receipts for n in r.get('held', [])})
    dist = sorted({r['distribution'] for _, r in receipts})
    if lang == 'zh':
        out = [f'镜像里的软件包已更新到 {"、".join(dist)} 官方软件源审阅过的版本：', '',
               '| 软件包 | 原版本 | 新版本 | 机型 |', '| --- | --- | --- | --- |']
    else:
        out = [f'The packages of the images are updated to the reviewed versions of the {", ".join(dist)} feeds:', '',
               '| Package | Was | Now | Models |', '| --- | --- | --- | --- |']
    everyone = len(receipts)
    for (name, new), froms in sorted(rows.items()):
        for old, labels in sorted(froms.items()):
            who = ('全部' if lang == 'zh' else 'all') if len(labels) == everyone else ', '.join(labels)
            out.append(f'| {name} | {old} | {new} | {who} |')
    if held:
        out += ['', ('暂不更新（原因见 openwrt/package-upgrades.json）：' if lang == 'zh'
                     else 'Held back (reasons in openwrt/package-upgrades.json): ') + ', '.join(held) + '.']
    return '\n'.join(out) + '\n'


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('ignore', 'check', 'record', 'refresh'):
        p = sub.add_parser(name)
        p.add_argument('--lock', type=Path, default=LOCK)
        if name != 'refresh':
            p.add_argument('--root', type=Path, required=True)
        if name in ('check', 'record'):
            p.add_argument('--plan', type=Path, required=True)
        if name == 'record':
            p.add_argument('--before', type=Path, required=True)
            p.add_argument('--out', type=Path, required=True)
        if name == 'refresh':
            p.add_argument('--plan', type=Path, action='append', default=[])
            p.add_argument('--db', type=Path, help='an installed database the build stopped on')
            p.add_argument('--write', action='store_true')
    p = sub.add_parser('target-fetch')
    p.add_argument('--lock', type=Path, default=LOCK)
    p.add_argument('--dir', type=Path, required=True)
    p = sub.add_parser('target')
    p.add_argument('--lock', type=Path, default=LOCK)
    p.add_argument('--root', type=Path, required=True)
    p.add_argument('--dir', type=Path, required=True)
    p = sub.add_parser('target-check')
    p.add_argument('--lock', type=Path, default=LOCK)
    p.add_argument('--release')
    p.add_argument('--warn', action='store_true')
    p = sub.add_parser('alternatives')
    p.add_argument('--root', type=Path, required=True)
    p = sub.add_parser('notes')
    p.add_argument('--lang', choices=('zh', 'en'), default='zh')
    p.add_argument('source', nargs='+')
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    try:
        if args.command == 'notes':
            print(notes([r for s in args.source for r in read_receipts(s)], args.lang), end='')
            return 0
        if args.command == 'alternatives':
            for link, old, new in alternatives(args.root):
                print(f'{link} -> {new} (was {old or "missing"})')
            return 0
        lock = load_lock(args.lock)
        if args.command == 'target-check':
            try:
                release, unknown = check_target_feed(lock, args.release)
            except (Stop, OSError, ValueError, KeyError) as e:
                if not args.warn:
                    raise Stop(f'the target feeds could not be compared: {e}') from e
                print(f'package-upgrades: warning: the target feeds were not compared: {e}', file=sys.stderr)
                return 0
            if unknown:
                text = (f'the target feed of OpenWrt {release} has packages openwrt/package-upgrades.json neither takes '
                        'nor leaves:\n  ' + '\n  '.join(unknown))
                if not args.warn:
                    raise Stop(text)
                print('package-upgrades: warning: ' + text, file=sys.stderr)
                return 0
            print(f'the target feed of OpenWrt {release} has nothing unreviewed')
        elif args.command == 'target-fetch':
            for path in fetch_target(lock, args.dir):
                print(path)
        elif args.command == 'target':
            print('from the later target feed: ' + (' '.join(install_target(args.root, lock, args.dir)) or 'nothing'))
        elif args.command == 'ignore':
            print(' '.join(ignore_names(args.root, lock)))
        elif args.command == 'check':
            plan = check_plan(args.root, lock, args.plan.read_text(encoding='utf-8', errors='replace'))
            print(f'{len(plan)} reviewed package upgrades')
        elif args.command == 'record':
            receipt = record(args.root, lock, args.plan.read_text(encoding='utf-8', errors='replace'),
                             args.before.read_text(encoding='utf-8', errors='replace'), lock_digest(args.lock))
            args.out.parent.mkdir(parents=True, exist_ok=True)
            args.out.write_text(json.dumps(receipt, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
            print(f'{len(receipt["upgrades"])} packages upgraded: {args.out}')
        else:
            data, changes = refresh(lock, [p.read_text(encoding='utf-8', errors='replace') for p in args.plan],
                                    args.db.read_text(encoding='utf-8', errors='replace') if args.db else None)
            print('\n'.join(changes) or 'no changes')
            if args.write and changes:
                args.lock.write_text(json.dumps(data, indent=1, ensure_ascii=False) + '\n', encoding='utf-8')
    except Stop as e:
        print('package-upgrades: ' + str(e), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
