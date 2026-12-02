#!/usr/bin/env python3
"""Compile one extension recipe's packages in the pinned OpenWrt 25.12.6 armsr/armv8 SDK.

Runs inside the SDK container (Python 3.10, standard library only). Mounts:
  /cache   named volume holding the SDK (fusion-ext-sdk-25.12.6)
  /src     the pinned source checkouts, one directory per recipe source (read-only)
  /recipe  openwrt/extensions/<id> (read-only): recipe.json, packages/ and patches/
  /out     receives apk/*.apk
Nothing here selects an unpinned input: the SDK archive is checked against its SHA-256, the
feeds come from the commits in the SDK's own feeds.conf.default, every package Makefile is
compared with the values the recipe expects, and downloads are verified by the package recipes.
"""
import fcntl
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys

SDK = 'openwrt-sdk-25.12.6-armsr-armv8_gcc-14.3.0_musl.Linux-x86_64'
SDK_SHA256 = 'cbf3343bc3d6dc6180fc84077b966c13596a79904adaadbfe68409d563b0b596'
SDK_URL = 'https://downloads.openwrt.org/releases/25.12.6/targets/armsr/armv8/%s.tar.zst' % SDK
JOBS = os.environ.get('JOBS', '4')


def run(*args, **kw):
    print('+', ' '.join(args), flush=True)
    subprocess.run(args, check=True, **kw)


def sha256(path):
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for block in iter(lambda: f.read(1 << 20), b''):
            h.update(block)
    return h.hexdigest()


def ensure_sdk():
    os.chdir('/cache')
    lock = open('/cache/build.lock', 'w')
    fcntl.flock(lock, fcntl.LOCK_EX)
    if not os.path.isdir(SDK):
        if not os.path.exists('sdk.tar.zst'):
            run('curl', '-fsSL', '--retry', '3', '-o', 'sdk.tar.zst.part', SDK_URL)
            if sha256('sdk.tar.zst.part') != SDK_SHA256:
                sys.exit('SDK archive does not match the pinned SHA-256')
            os.rename('sdk.tar.zst.part', 'sdk.tar.zst')
        if sha256('sdk.tar.zst') != SDK_SHA256:
            sys.exit('SDK archive does not match the pinned SHA-256')
        run('tar', '--zstd', '-xf', 'sdk.tar.zst')
    return lock


def makefile_values(path):
    values = {}
    with open(path, encoding='utf-8') as f:
        for line in f:
            m = re.match(r'([A-Z_]+):=(.*)$', line.rstrip('\n'))
            if m and m.group(1) not in values:
                values[m.group(1)] = m.group(2).strip()
    return values


def main():
    recipe = json.load(open('/recipe/recipe.json', encoding='utf-8'))
    sdk = recipe['sdk']
    lock = ensure_sdk()
    os.chdir('/cache/' + SDK)
    os.environ['FORCE_UNSAFE_CONFIGURE'] = '1'

    for feed in sdk['feeds']:
        if not os.path.isdir('feeds/' + feed):
            run('./scripts/feeds', 'update', feed)
    # The recipe may move the default Go to the version the pinned source needs; start from the
    # feed's own file every time so one recipe never leaks into the next.
    values = 'feeds/packages/lang/golang/golang-values.mk'
    if os.path.exists(values):
        run('git', '-C', 'feeds/packages', 'checkout', '-q', '--', 'lang/golang/golang-values.mk')
        if sdk.get('go_version'):
            text = open(values, encoding='utf-8').read()
            text, n = re.subn(r'(?m)^GO_DEFAULT_VERSION:=.*$', 'GO_DEFAULT_VERSION:=' + sdk['go_version'], text)
            if n != 1:
                sys.exit('unexpected golang-values.mk in the pinned packages feed')
            open(values, 'w', encoding='utf-8').write(text)
    if sdk.get('go_version'):
        major = sdk['go_version']
        run('./scripts/feeds', 'install', '-p', 'packages', 'golang', 'golang' + major, 'golang-bootstrap')
    for name in sdk.get('feed_installs', []):
        run('./scripts/feeds', 'install', name)

    # Stage the recipe's packages as top-level package directories.
    outputs = []
    for pkg in sdk['packages']:
        dest = 'package/' + pkg['name']
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree('/src/%s/%s' % (pkg['source'], pkg['path']), dest, symlinks=False)
        mk = dest + '/Makefile'
        have = makefile_values(mk)
        for key, want in pkg.get('expect', {}).items():
            if have.get(key) != want:
                sys.exit('%s: %s is %r, the recipe pins %r' % (pkg['name'], key, have.get(key), want))
        if 'release' in pkg:
            text = open(mk, encoding='utf-8').read()
            text, n = re.subn(r'(?m)^PKG_RELEASE:=.*$', 'PKG_RELEASE:=%d' % pkg['release'], text)
            if n != 1:
                sys.exit('%s: no single PKG_RELEASE to override' % pkg['name'])
            open(mk, 'w', encoding='utf-8').write(text)
        # The recipe's own changes to the pinned source, in order: each must apply exactly (no fuzz, no
        # reversed guess, no rejects), checked by a dry run before anything is written.
        for patch in pkg.get('patches', []):
            for dry in (['--dry-run'], []):
                run('patch', '-p1', '--force', '--fuzz=0', '--no-backup-if-mismatch', '--reject-file=-',
                    *dry, '-d', dest, '-i', '/recipe/patches/' + patch)
        outputs += [(name, pkg['name']) for name in pkg['outputs']]
    for name in sdk.get('local_packages', []):
        dest = 'package/' + name
        shutil.rmtree(dest, ignore_errors=True)
        shutil.copytree('/recipe/packages/' + name, dest)
        download = [d for d in recipe['downloads'] if d['package'] == name]
        if len(download) != 1:
            sys.exit('local package %s needs exactly one download in the recipe' % name)
        d = download[0]
        url_dir, _, file = d['url'].rpartition('/')
        if file != d['file']:
            sys.exit('download url and file name disagree for %s' % name)
        text = open(dest + '/Makefile', encoding='utf-8').read()
        for token, value in (('@VERSION@', d['version']), ('@FILE@', d['file']),
                             ('@URL_DIR@', url_dir + '/'), ('@SHA256@', d['sha256'])):
            text = text.replace(token, value)
        open(dest + '/Makefile', 'w', encoding='utf-8').write(text)
        outputs.append((name, name))

    config = ['CONFIG_ALL_NONSHARED=n', 'CONFIG_ALL_KMODS=n', 'CONFIG_ALL=n', 'CONFIG_BUILDBOT=n',
              'CONFIG_SIGNED_PACKAGES=n']
    # Translation packages are not selectable on their own: the recipe enables their LUCI_LANG_* symbols
    # (booleans in this tree, so =y).
    config += ['CONFIG_PACKAGE_%s=m' % name for name in
               [p['name'] for p in sdk['packages']] + list(sdk.get('local_packages', []))]
    for pkg in sdk['packages']:
        config += pkg.get('config', [])
    with open('.config', 'w') as f:
        f.write('\n'.join(config) + '\n')
    run('make', 'defconfig')
    final = open('.config').read()
    for name, _ in outputs:
        if 'CONFIG_PACKAGE_%s=m' % name not in final and 'CONFIG_PACKAGE_%s=y' % name not in final:
            sys.exit('defconfig dropped %s; the package is not visible to the SDK' % name)

    for old in glob.glob('bin/packages/*/*/*.apk'):
        if any(re.match(re.escape(name) + r'-[0-9]', os.path.basename(old)) for name, _ in outputs):
            os.unlink(old)
    for pkg in [p['name'] for p in sdk['packages']] + list(sdk.get('local_packages', [])):
        run('make', 'package/%s/clean' % pkg)
    for pkg in [p['name'] for p in sdk['packages']] + list(sdk.get('local_packages', [])):
        run('make', '-j' + JOBS, 'package/%s/compile' % pkg, 'V=s')

    os.makedirs('/out/apk', exist_ok=True)
    for old in glob.glob('/out/apk/*'):
        os.unlink(old)
    for name, _ in outputs:
        found = [p for p in glob.glob('bin/packages/*/*/*.apk')
                 if re.match(re.escape(name) + r'-[0-9][^/]*\.apk$', os.path.basename(p))]
        if len(found) != 1:
            sys.exit('expected exactly one APK for %s, found %s' % (name, found))
        shutil.copy(found[0], '/out/apk/' + os.path.basename(found[0]))
        print('built', os.path.basename(found[0]), flush=True)
    lock.close()


if __name__ == '__main__':
    main()
