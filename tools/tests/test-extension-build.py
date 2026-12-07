"""Offline tests for tools/build-extension.py and the recipes (no network, no containers)."""
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import runpy
import sys
import tarfile
import tempfile
import unittest
from unittest import mock
import zipfile

TOP = next(p for p in Path(__file__).resolve().parents if (p / 'installer').is_dir())
sys.path.insert(0, str(TOP / 'installer'))
spec = importlib.util.spec_from_file_location('build_extension', TOP / 'tools' / 'build-extension.py')
be = importlib.util.module_from_spec(spec)
spec.loader.exec_module(be)
from backend import extension as extlib  # noqa: E402

IDS = ('passwall2', 'openclash', 'nikki', 'homeproxy')


class Recipes(unittest.TestCase):
    def test_recipes_validate(self):
        for ident in IDS:
            with self.subTest(ident):
                recipe = be.load_recipe(ident)
                self.assertEqual(recipe['id'], ident)
                self.assertEqual(recipe['group'], 'proxy')
                self.assertEqual(recipe['openwrt'], '25.12.6')
                self.assertEqual(recipe['arch'], 'aarch64_generic')
                self.assertEqual(recipe['platforms'], ['ums9620', 'ums9632'])
                self.assertRegex(be.recipe_version(recipe), r'^[0-9][0-9.]*-[0-9]+$')

    def test_every_source_is_pinned_and_licensed(self):
        for ident in IDS:
            for s in be.load_recipe(ident)['sources']:
                with self.subTest(ident=ident, source=s['name']):
                    self.assertRegex(s['commit'], r'^[0-9a-f]{40}$')
                    self.assertTrue(s['url'].startswith('https://github.com/'))
                    self.assertTrue(s['license'])
                    if s['license_file'] is None:  # only where upstream really has none, and say so
                        self.assertIn('license file', s['note'])
                    else:
                        self.assertTrue(s['license_file'])

    def test_world_covers_built_packages_that_nothing_depends_on(self):
        for ident in IDS:
            recipe = be.load_recipe(ident)
            top = recipe['sdk']['packages'][0]['outputs'][0]
            self.assertIn(top, recipe['world'])
        self.assertIn('xray-core', be.load_recipe('passwall2')['world'])
        self.assertIn('openclash-core-mihomo', be.load_recipe('openclash')['world'])
        # the core each app reaches through a virtual or variant dependency is named, as Kconfig would pick it
        self.assertIn('nikki-core-mihomo', be.load_recipe('nikki')['world'])
        self.assertIn('sing-box', be.load_recipe('homeproxy')['world'])

    def test_proxy_extensions_share_one_group(self):
        # each takes over DNS and the transparent proxy rules: at most one may be installed
        self.assertEqual({be.load_recipe(i)['group'] for i in IDS}, {'proxy'})

    def test_shared_cores_are_one_version_one_binary_one_pin(self):
        # Only one proxy extension is installed at a time; the cores are shared in the build and the release:
        # every recipe that ships mihomo ships the same pinned release binary, and every recipe that installs
        # sing-box takes the signed official package, so a core upgrade is one change and a missed one fails here.
        recipes = [be.load_recipe(i) for i in sorted(p.parent.name for p in be.RECIPES.glob('*/recipe.json'))]
        mihomo = [(r['id'], d) for r in recipes for d in r.get('downloads', []) if d['name'] == 'mihomo']
        self.assertEqual(sorted(i for i, _ in mihomo), ['nikki', 'openclash'])
        pin = lambda d: (d['version'], d['file'], d['url'], d['sha256'])
        self.assertEqual({pin(d) for _, d in mihomo}, {pin(mihomo[0][1])}, mihomo)
        sources = [(r['id'], s) for r in recipes for s in r['sources'] if s['name'] == 'mihomo']
        self.assertEqual({(s['commit'], s.get('tag'), s.get('sha256'), s['license']) for _, s in sources},
                         {(sources[0][1]['commit'], 'v' + mihomo[0][1]['version'], mihomo[0][1]['sha256'],
                           'GPL-3.0-only')})
        # no recipe compiles mihomo itself (upstream recipes call it mihomo-meta or mihomo-alpha)
        for r in recipes:
            built = [o for p in r['sdk']['packages'] for o in p['outputs']]
            self.assertFalse([o for o in built if o.startswith('mihomo')], r['id'])
        users = [r for r in recipes if 'sing-box' in r['world']]
        self.assertEqual(sorted(r['id'] for r in users), ['homeproxy', 'passwall2'])
        for r in recipes:
            built = [o for p in r['sdk']['packages'] for o in p['outputs']] + r['sdk'].get('local_packages', [])
            self.assertFalse([o for o in built if o.startswith('sing-box')], r['id'])
            self.assertFalse([d for d in r.get('downloads', []) if 'sing-box' in d['name']], r['id'])

    def test_nikki_ships_the_openclash_mihomo_where_nikki_runs_it(self):
        recipe = be.load_recipe('nikki')
        (download,) = recipe['downloads']
        self.assertEqual((download['package'], download['installed_as']), ('nikki-core-mihomo', '/usr/bin/mihomo'))
        source = [s for s in recipe['sources'] if s['name'] == download['source']][0]
        self.assertEqual(download['sha256'], source['sha256'])
        makefile = (be.RECIPES / 'nikki' / 'packages' / 'nikki-core-mihomo' / 'Makefile').read_text()
        for token in ('@VERSION@', '@FILE@', '@URL_DIR@', '@SHA256@'):
            self.assertIn(token, makefile)
        self.assertNotIn(download['sha256'], makefile)  # the recipe is the one place that holds it
        self.assertIn('$(1)/usr/bin/mihomo', makefile)  # nikki.init: PROG="/usr/bin/mihomo"
        self.assertIn('PROVIDES:=mihomo', makefile)  # nikki depends on the virtual mihomo
        self.assertNotIn('go_version', recipe['sdk'])  # nothing is compiled from Go here
        packages = {p['name']: p for p in recipe['sdk']['packages']}
        self.assertEqual(sorted(packages), ['luci-app-nikki', 'nikki'])
        self.assertEqual(packages['luci-app-nikki']['expect']['PKG_VERSION'], recipe['version']['upstream'])
        self.assertEqual({p['source'] for p in packages.values()}, {'openwrt-nikki'})

    def test_nikki_patches_change_only_the_app_makefile_metadata(self):
        recipe = be.load_recipe('nikki')
        (pkg,) = [p for p in recipe['sdk']['packages'] if p.get('patches')]
        self.assertEqual(pkg['name'], 'luci-app-nikki')
        changes = []
        for name in pkg['patches']:
            text = (be.RECIPES / 'nikki' / 'patches' / name).read_text(encoding='utf-8')
            self.assertEqual([line[6:] for line in text.splitlines() if line.startswith('+++ b/')], ['Makefile'])
            removed = [line[1:] for line in text.splitlines() if line.startswith('-') and not line.startswith('---')]
            added = [line[1:] for line in text.splitlines()
                     if line.startswith('+') and not line.startswith('+++') and not line.startswith('+#')]
            changes.append((removed, added))
        self.assertEqual(changes, [
            # 0001: luci-base is no longer a build selection (the SDK would compile it and its C helpers) but still
            # a dependency of the APK; OpenWrt requires a version constraint on extra dependencies
            (['LUCI_DEPENDS:=+luci-base +nikki'], ['LUCI_DEPENDS:=+nikki', 'LUCI_EXTRA_DEPENDS:=luci-base (>=0)']),
            # 0002: translations carry the app's version, not the time the source was fetched
            ([], ['PKG_PO_VERSION:=$(PKG_VERSION)']),
        ])

    def test_homeproxy_takes_sing_box_from_the_official_feed(self):
        recipe = be.load_recipe('homeproxy')
        outputs = [o for p in recipe['sdk']['packages'] for o in p['outputs']]
        self.assertNotIn('sing-box', outputs)  # the signed 25.12.6 package, resolved from the feeds
        self.assertNotIn('sing-box-tiny', recipe['world'])  # the tiny variant has no with_wireguard
        self.assertEqual(recipe['downloads'], [])
        self.assertNotIn('go_version', recipe['sdk'])
        (app,) = recipe['sdk']['packages']
        # upstream has no tags and no PKG_VERSION: luci.mk derives the version from the commit, which it can read
        # only when the package directory is the checkout itself, .git included
        self.assertEqual(app['path'], '.')
        self.assertNotIn('patches', app)
        self.assertRegex(recipe['version']['upstream'], r'^[0-9]{2}\.[0-9]{3}\.[0-9]{5}$')
        (source,) = recipe['sources']
        self.assertIn('%s~%s' % (recipe['version']['upstream'], source['commit'][:7]), source['note'])

    def test_passwall2_also_installs_the_sing_box_core(self):
        # the signed official package: nothing built here provides it, the dependency check resolves it
        recipe = be.load_recipe('passwall2')
        self.assertIn('sing-box', recipe['world'])
        built = [o for p in recipe['sdk']['packages'] for o in p['outputs']]
        self.assertNotIn('sing-box', built)
        self.assertIn('sing-box', recipe['description'])

    def test_passwall2_patch_counts_modules_built_into_the_kernel(self):
        recipe = be.load_recipe('passwall2')
        (pkg,) = [p for p in recipe['sdk']['packages'] if p.get('patches')]
        self.assertEqual(pkg['name'], 'luci-app-passwall2')
        # a changed app under the same version would be skipped by apk on devices that have build 2
        self.assertGreater(pkg['release'], int(pkg['expect']['PKG_RELEASE']))
        (name,) = pkg['patches']
        text = (be.RECIPES / 'passwall2' / 'patches' / name).read_text(encoding='utf-8')
        touched = [line[6:] for line in text.splitlines() if line.startswith('+++ b/')]
        self.assertEqual(touched, ['luasrc/model/cbi/passwall2/client/global.lua',
                                   'luasrc/model/cbi/passwall2/client/other.lua'])
        removed = [line for line in text.splitlines() if line.startswith('-') and not line.startswith('---')]
        self.assertEqual(removed, [])  # only adds; the lsmod check itself stays as upstream wrote it
        added = '\n'.join(line[1:] for line in text.splitlines() if line.startswith('+') and not line.startswith('+++'))
        for needle in ('/proc/sys/kernel/osrelease', '/modules.builtin', 'mods = mods ..'):
            self.assertEqual(added.count(needle), 2, needle)

    def test_passwall2_pins_agree_with_each_other(self):
        recipe = be.load_recipe('passwall2')
        sources = {s['name']: s for s in recipe['sources']}
        packages = {p['name']: p for p in recipe['sdk']['packages']}
        for name in ('xray-core', 'geoview'):
            self.assertEqual(packages[name]['expect']['PKG_HASH'], sources[name]['sha256'])
        self.assertEqual(sources['chinadns-ng']['sha256'],
                         '42ddd494200ec6d88b35902927688d316bc23e06e6c08d9e01eb2412196ab845')
        # a rebuilt xray must outrank the identically versioned official package
        self.assertGreater(packages['xray-core']['release'], 1)
        self.assertEqual(packages['luci-app-passwall2']['expect']['PKG_VERSION'], recipe['version']['upstream'])

    def test_openclash_download_is_pinned_once(self):
        recipe = be.load_recipe('openclash')
        (download,) = recipe['downloads']
        source = [s for s in recipe['sources'] if s['name'] == download['source']][0]
        self.assertEqual(download['sha256'], source['sha256'])
        self.assertEqual(download['installed_as'], '/etc/openclash/core/clash_meta')
        makefile = (be.RECIPES / 'openclash' / 'packages' / 'openclash-core-mihomo' / 'Makefile').read_text()
        for token in ('@VERSION@', '@FILE@', '@URL_DIR@', '@SHA256@'):
            self.assertIn(token, makefile)
        self.assertIn('/etc/openclash/core/clash_meta', makefile)
        self.assertNotIn(download['sha256'], makefile)  # the recipe is the one place that holds it

    def test_stamp_changes_with_recipe_content(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / 'recipe.json').write_text('{}')
            a = be.recipe_stamp(d)
            (d / 'recipe.json').write_text('{"x":1}')
            self.assertNotEqual(a, be.recipe_stamp(d))

    def test_stamp_changes_with_a_patch(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            (d / 'recipe.json').write_text('{}')
            (d / 'patches').mkdir()
            (d / 'patches' / '0001-x.patch').write_text('one')
            a = be.recipe_stamp(d)
            (d / 'patches' / '0001-x.patch').write_text('two')
            self.assertNotEqual(a, be.recipe_stamp(d))

    def good(self):
        return json.loads(json.dumps(be.load_recipe('passwall2')))

    def test_validation_rejects_bad_recipes(self):
        def mutate(f):
            r = self.good()
            f(r)
            return r
        cases = {
            'short commit': lambda r: r['sources'][0].update(commit='abc123'),
            'http url': lambda r: r['sources'][0].update(url='http://github.com/x/y'),
            'no license': lambda r: r['sources'][0].pop('license'),
            'unknown source': lambda r: r['sdk']['packages'][0].update(source='nope'),
            'wrong openwrt': lambda r: r.update(openwrt='25.12.7'),
            'wrong arch': lambda r: r.update(arch='x86_64'),
            'empty world': lambda r: r.update(world=[]),
            'duplicate world': lambda r: r.update(world=['a', 'a']),
            'bad id': lambda r: r.update(id='Bad Id'),
            'bad version': lambda r: r['version'].update(build=0),
            'path escape': lambda r: r['sdk']['packages'][0].update(path='../x'),
            'duplicate outputs': lambda r: r['sdk']['packages'][1].update(outputs=['luci-app-passwall2']),
            'patch outside patches/': lambda r: r['sdk']['packages'][0].update(patches=['../recipe.json']),
            'patch not a .patch': lambda r: r['sdk']['packages'][0].update(patches=['notes.txt']),
            'missing patch file': lambda r: r['sdk']['packages'][0].update(patches=['0099-nothing.patch']),
            'patches not a list': lambda r: r['sdk']['packages'][0].update(patches='0001-x.patch'),
            'patch listed twice': lambda r: r['sdk']['packages'][1].update(patches=r['sdk']['packages'][0]['patches']),
        }
        for label, f in cases.items():
            with self.subTest(label), self.assertRaises(be.BuildError):
                be.validate_recipe(mutate(f), None)

    def test_unknown_recipe(self):
        with self.assertRaises(be.BuildError):
            be.load_recipe('nonexistent')


class Packaging(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.dir = Path(self.td.name)
        self.recipe = be.load_recipe('passwall2')
        self.apks = []
        for name in ('luci-app-passwall2-26.11.23-r1.apk', 'xray-core-26.11.9-r100.apk', 'unzip-6.0-r9.apk'):
            p = self.dir / name
            p.write_bytes(('payload of ' + name).encode() * 50)
            self.apks.append(p)
        self.licenses = {'LICENSES/%s.txt' % s['name']: b'licence text' for s in self.recipe['sources']}

    def test_manifest_fields(self):
        m = be.build_manifest(self.recipe, self.apks)
        self.assertEqual(m['format'], 1)
        self.assertEqual((m['id'], m['group'], m['openwrt'], m['arch']), ('passwall2', 'proxy', '25.12.6', 'aarch64_generic'))
        self.assertEqual(m['version'], '26.11.23-4')
        self.assertEqual(m['platforms'], ['ums9620', 'ums9632'])
        self.assertEqual([p['file'] for p in m['packages']],
                         sorted('apk/' + p.name for p in self.apks))
        x = [p for p in m['packages'] if 'xray' in p['file']][0]
        self.assertEqual(x['sha256'], hashlib.sha256(self.apks[1].read_bytes()).hexdigest())
        self.assertEqual(x['bytes'], self.apks[1].stat().st_size)
        self.assertEqual(m['world'], self.recipe['world'])
        src = {s['name']: s for s in m['sources']}
        self.assertEqual(src['xray-core']['license'], 'MPL-2.0')
        self.assertEqual(len(src['xray-core']['commit']), 40)

    def test_written_package_verifies_with_the_installer_library(self):
        out = self.dir / 'out' / be.package_filename(self.recipe)
        be.write_package(out, be.build_manifest(self.recipe, self.apks), self.apks, self.licenses)
        self.assertTrue(out.name.endswith('.fusion-ext.zip'))
        ext = extlib.load_extension(out)
        extlib.check_compatibility(ext, '25.12.6', 'aarch64_generic', 'ums9632')
        self.assertEqual(ext.world[0], 'luci-app-passwall2')
        self.assertEqual(len(ext.packages), 3)
        self.assertEqual(len(ext.licenses), len(self.recipe['sources']))
        self.assertEqual(list((self.dir / 'out').glob('*.part')), [])

    def test_patches_are_recorded_and_shipped_where_every_reader_accepts_them(self):
        (name,) = [n for p in self.recipe['sdk']['packages'] for n in p.get('patches', [])]
        patch = be.RECIPES / 'passwall2' / 'patches' / name
        m = be.build_manifest(self.recipe, self.apks)
        self.assertEqual(m['patches'], [{'package': 'luci-app-passwall2', 'source': 'openwrt-passwall2',
                                         'file': 'LICENSES/patches/' + name,
                                         'sha256': hashlib.sha256(patch.read_bytes()).hexdigest()}])
        members = be.patch_members(self.recipe)
        self.assertEqual(members, {'LICENSES/patches/' + name: patch.read_bytes()})
        out = self.dir / 'patched.fusion-ext.zip'
        be.write_package(out, m, self.apks, {**self.licenses, **members})
        ext = extlib.load_extension(out)  # format 1 readers: LICENSES/ members and unknown manifest fields are fine
        self.assertIn('LICENSES/patches/' + name, ext.licenses)
        with zipfile.ZipFile(out) as z:
            self.assertEqual(z.read('LICENSES/patches/' + name), patch.read_bytes())

    def test_a_recipe_without_patches_records_none(self):
        recipe = be.load_recipe('openclash')
        self.assertNotIn('patches', be.build_manifest(recipe, self.apks))
        self.assertEqual(be.patch_members(recipe), {})

    def test_output_is_named_as_the_catalog_and_the_bundle_name_it(self):
        # extensions-index refuses a package of another name, and a bundle holds the packages by these names
        catalog = runpy.run_path(str(TOP / 'installer/backend/fusion_extensions.py'))
        for ident in IDS:
            with self.subTest(ident):
                recipe = be.load_recipe(ident)
                self.assertEqual(be.package_filename(recipe), catalog['file_name'](ident, be.recipe_version(recipe)))
                self.assertNotIn('/', be.package_filename(recipe))

    def test_package_is_reproducible(self):
        a, b = self.dir / 'a.fusion-ext.zip', self.dir / 'b.fusion-ext.zip'
        for out in (a, b):
            be.write_package(out, be.build_manifest(self.recipe, self.apks), self.apks, self.licenses)
        self.assertEqual(a.read_bytes(), b.read_bytes())

    def test_tampered_package_is_rejected(self):
        out = self.dir / 'x.fusion-ext.zip'
        be.write_package(out, be.build_manifest(self.recipe, self.apks), self.apks, self.licenses)
        bad = self.dir / 'bad.fusion-ext.zip'
        with zipfile.ZipFile(out) as src, zipfile.ZipFile(bad, 'w') as dst:
            for info in src.infolist():
                data = src.read(info)
                if info.filename.endswith('xray-core-26.11.9-r100.apk'):
                    data = data[:-1] + b'!'
                dst.writestr(info, data)
        with self.assertRaises(extlib.ExtensionIntegrityError):
            extlib.load_extension(bad)

    def test_apk_identity(self):
        self.assertEqual(be.apk_identity('xray-core-26.11.9-r100.apk'), ('xray-core', '26.11.9-r100'))
        self.assertEqual(be.apk_identity('luci-i18n-passwall2-zh-cn-26.11.23.apk'),
                         ('luci-i18n-passwall2-zh-cn', '26.11.23'))
        self.assertEqual(be.apk_identity('libruby3.4-3.4.13-r1.apk'), ('libruby3.4', '3.4.13-r1'))
        self.assertEqual(be.apk_identity('v2ray-geoip-202610050438-r1.apk'), ('v2ray-geoip', '202610050438-r1'))
        with self.assertRaises(be.BuildError):
            be.apk_identity('nonsense.apk')


SIM_OK = """\
(1/4) Installing libyaml (0.2.5-r2)
(2/4) Installing lyaml (6.2.7-r2)
(3/4) Installing xray-core (26.11.9-r100)
(4/4) Installing luci-app-passwall2 (26.11.23-r1)
OK: 70.0 MiB in 260 packages
"""


class DependencyCheck(unittest.TestCase):
    built = {'xray-core': '26.11.9-r100', 'luci-app-passwall2': '26.11.23-r1'}

    def test_parse(self):
        rows = be.parse_simulation(SIM_OK)
        self.assertEqual(rows[2], ('Installing', 'xray-core', '26.11.9-r100'))
        self.assertEqual(len(rows), 4)

    def test_accepts_a_clean_resolution(self):
        ship = be.check_simulation(be.parse_simulation(SIM_OK), self.built, [])
        self.assertIn(('lyaml', '6.2.7-r2'), ship)
        self.assertEqual(len(ship), 4)

    def test_rejects_any_change_to_the_default_image(self):
        for verb in ('Upgrading', 'Downgrading', 'Purging', 'Reinstalling', 'Replacing'):
            text = SIM_OK + '(5/5) %s dnsmasq-full (2.93-r2)\n' % verb
            with self.subTest(verb), self.assertRaises(be.BuildError) as ctx:
                be.check_simulation(be.parse_simulation(text), self.built, [])
            self.assertIn('dnsmasq-full', str(ctx.exception))

    def test_rejects_when_a_feed_package_outranks_the_built_one(self):
        text = SIM_OK.replace('xray-core (26.11.9-r100)', 'xray-core (26.11.9-r1)')
        with self.assertRaises(be.BuildError) as ctx:
            be.check_simulation(be.parse_simulation(text), self.built, [])
        self.assertIn('xray-core', str(ctx.exception))

    def test_rejects_a_built_package_nothing_installs(self):
        text = '\n'.join(SIM_OK.splitlines()[:3])
        with self.assertRaises(be.BuildError):
            be.check_simulation(be.parse_simulation(text), self.built, [])


class DefaultRootfs(unittest.TestCase):
    def make_tar(self, path, extra=None):
        files = {
            './lib/apk/db/installed': b'P:busybox\nV:1\n\n',
            './etc/apk/world': b'busybox\n',
            './etc/apk/arch': b'aarch64_generic\n',
            './etc/apk/keys/openwrt-25.12.pem': b'KEY',
            './etc/apk/repositories.d/distfeeds.list':
                b'# comment\nhttps://downloads.openwrt.org/releases/25.12.6/packages/aarch64_generic/base/packages.adb\n',
            './etc/openwrt_release': b"DISTRIB_RELEASE='25.12.6'\nDISTRIB_ARCH='aarch64_generic'\n",
            './etc/passwd': b'must not be extracted',
            './usr/bin/busybox': b'ELF',
        }
        files.update(extra or {})
        with tarfile.open(path, 'w:gz') as t:
            for name, data in files.items():
                info = tarfile.TarInfo(name)
                info.size = len(data)
                t.addfile(info, io.BytesIO(data))

    def test_reads_only_the_apk_state_from_tar_and_zip(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            tar = d / 'mu300-openwrt.tar.gz'
            self.make_tar(tar)
            wrapped = d / 'release.zip'
            with zipfile.ZipFile(wrapped, 'w') as z:
                z.write(tar, 'payload/mu300-openwrt.tar.gz')
            for source in (tar, wrapped):
                info, digest = be.read_default_apk_db(source, d / 'root')
                self.assertEqual(info, {'release': '25.12.6', 'arch': 'aarch64_generic', 'profile': None})
                self.assertTrue((d / 'root/lib/apk/db/installed').is_file())
                self.assertFalse((d / 'root/etc/passwd').exists())
                self.assertFalse((d / 'root/usr').exists())
                self.assertEqual(len(digest), 64)
                self.assertEqual(be.read_feeds(d / 'root'),
                                 ['https://downloads.openwrt.org/releases/25.12.6/packages/aarch64_generic/base/packages.adb'])

    def test_missing_apk_database_is_an_error(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            with tarfile.open(d / 'empty.tar.gz', 'w:gz') as t:
                info = tarfile.TarInfo('./etc/hostname')
                info.size = 0
                t.addfile(info, io.BytesIO(b''))
            with self.assertRaises(be.BuildError):
                be.read_default_apk_db(d / 'empty.tar.gz', d / 'root')

    def test_reads_the_image_profile_and_no_other_mu300_file(self):
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.make_tar(d / 'pro.tar.gz', {'./etc/mu300/release.json': b'{"format": 1, "profile": "f50pro"}',
                                             './etc/mu300/model': b'f50pro\n'})
            info, _ = be.read_default_apk_db(d / 'pro.tar.gz', d / 'root')
            self.assertEqual(info['profile'], 'f50pro')
            self.assertFalse((d / 'root/etc/mu300/model').exists())
            self.assertEqual(be.image_platform(info, 'pro.tar.gz'), 'ums9632')
            self.make_tar(d / 'bad.tar.gz', {'./etc/mu300/release.json': b'{not json'})
            with self.assertRaisesRegex(be.BuildError, 'unreadable'):
                be.read_default_apk_db(d / 'bad.tar.gz', d / 'root')

    def test_image_profiles_map_to_platforms_explicitly(self):
        self.assertEqual({p: be.image_platform({'profile': p}, p) for p in ('mu300', 'u30pro', 'f50pro')},
                         {'mu300': 'ums9620', 'u30pro': 'ums9632', 'f50pro': 'ums9632'})
        for profile in (None, 'e5', ''):
            with self.subTest(profile=profile), self.assertRaisesRegex(be.BuildError, 'no known image profile'):
                be.image_platform({'profile': profile}, 'image.tar.gz')

    def test_every_declared_platform_needs_an_image(self):
        recipe = {'platforms': ['ums9620', 'ums9632']}
        be.check_image_coverage(recipe, [('a', 'ums9620'), ('b', 'ums9632'), ('c', 'ums9632')])
        with self.assertRaisesRegex(be.BuildError, 'no default image of ums9632'):
            be.check_image_coverage(recipe, [('a', 'ums9620')])
        with self.assertRaisesRegex(be.BuildError, 'b is a ums9632 image; the recipe declares only ums9620'):
            be.check_image_coverage({'platforms': ['ums9620']}, [('a', 'ums9620'), ('b', 'ums9632')])

    def test_a_missing_platform_image_stops_before_any_fetch_or_build(self):
        # PassWall2 declares ums9620 and ums9632: built against the U30 Air image alone it failed on the Pro images
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            self.make_tar(d / 'mu300.tar.gz', {'./etc/mu300/release.json': b'{"profile": "mu300"}'})
            with mock.patch.object(be, 'fetch_sources') as fetch, mock.patch.object(be, 'build_sdk') as sdk:
                with self.assertRaisesRegex(be.BuildError, 'no default image of ums9632'):
                    be.main(['passwall2', '--workspace', str(d / 'ws'), '--output', str(d / 'out'),
                             '--default-rootfs', str(d / 'mu300.tar.gz')])
            fetch.assert_not_called()
            sdk.assert_not_called()


class Containers(unittest.TestCase):
    """Every container the build starts runs with an init process as PID 1, which reaps the orphans of
    the SDK's make runs; without it they piled up as zombies until the process limit stopped a build."""

    def test_every_container_run_has_an_init(self):
        calls = []

        class Engine:
            def run(self, *args, capture=False, check=True):
                calls.append(args)

        recipe = be.load_recipe('passwall2')
        checkouts = {s['name']: Path('/src') / s['name'] for s in recipe['sources']}
        with tempfile.TemporaryDirectory() as td:
            be.build_sdk(Engine(), recipe, be.RECIPES / 'passwall2', checkouts, Path(td), 4)
            be.depcheck_container(Engine(), Path(td), 'simulate')
            be.make_index(Engine(), Path(td))
        runs = [c for c in calls if c[0] == 'run']
        self.assertEqual(len(runs), 3)
        for c in runs:
            self.assertEqual(c[:3], ('run', '--rm', '--init'), c)


class Layout(unittest.TestCase):
    def test_container_scripts_exist_and_are_pinned(self):
        inner = (be.RECIPES / 'build-inner.py').read_text()
        self.assertIn('cbf3343bc3d6dc6180fc84077b966c13596a79904adaadbfe68409d563b0b596', inner)  # same SDK as block-mount
        self.assertIn('25.12.6', inner)
        self.assertTrue((be.RECIPES / 'depcheck.sh').is_file())
        self.assertTrue((be.RECIPES / 'sdk.Dockerfile').is_file())
        # recipe patches apply exactly or stop the build: dry run first, no fuzz, no rejects left behind
        for flag in ("'--fuzz=0'", "'--dry-run'", "'--reject-file=-'", "'/recipe/patches/'"):
            self.assertIn(flag, inner)
        self.assertIn(' patch ', ' ' + (be.RECIPES / 'sdk.Dockerfile').read_text().replace('\\', ' ') + ' ')
        # a new volume: the existing build volumes stay untouched
        self.assertEqual(be.SDK_VOLUME, 'fusion-ext-sdk-25.12.6')
        source = (TOP / 'tools' / 'build-extension.py').read_text()
        for old in ('mu300-block-sdk-25.12.6', 'e5-openwrt-src-25.12.6'):
            self.assertNotIn(old, source)


if __name__ == '__main__':
    unittest.main()
