"""Offline tests for tools/build-extension.py and the recipes (no network, no containers)."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import runpy
import shutil
import subprocess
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

# the extensions that take over DNS and the transparent proxy rules, and the ones that install beside any other
PROXY_IDS = ('passwall2', 'openclash', 'nikki', 'homeproxy')
IDS = PROXY_IDS + ('fusion-portal',)


def patch_changes(ident, name):
    """{file: (removed lines, added lines)} of a recipe patch."""
    files, body = {}, False
    for line in (be.RECIPES / ident / 'patches' / name).read_text(encoding='utf-8').splitlines():
        if line.startswith('+++ b/'):
            removed, added = files.setdefault(line[6:], ([], []))
            body = True
        elif body and line.startswith('-') and not line.startswith('--- a/'):
            removed.append(line[1:])
        elif body and line.startswith('+'):
            added.append(line[1:])
    return files


def sh(script, **env):
    result = subprocess.run(['sh', '-c', script], text=True, capture_output=True, env={'PATH': '/usr/bin:/bin', **env})
    return result.returncode, result.stdout + result.stderr


class Recipes(unittest.TestCase):
    def test_recipes_validate(self):
        for ident in IDS:
            with self.subTest(ident):
                recipe = be.load_recipe(ident)
                self.assertEqual(recipe['id'], ident)
                self.assertEqual(recipe.get('group'), 'proxy' if ident in PROXY_IDS else None)
                self.assertEqual(recipe['openwrt'], '25.12.6')
                self.assertEqual(recipe['arch'], 'aarch64_generic')
                self.assertEqual(recipe['platforms'], ['ums9620', 'ums9632'])
                self.assertRegex(be.recipe_version(recipe), r'^[0-9][0-9.]*-[0-9]+$')

    def test_every_recipe_is_known_here(self):
        self.assertEqual(sorted(IDS), sorted(p.parent.name for p in be.RECIPES.glob('*/recipe.json')))

    def test_an_extension_without_a_group_says_so_nowhere(self):
        # an absent group is what every reader takes as "beside any other"
        manifest = be.build_manifest(be.load_recipe('fusion-portal'), [])
        self.assertNotIn('group', manifest)
        self.assertEqual(manifest['min_system'], 'fusion-1.3.5')

    def test_min_system_is_optional_checked_and_passed_on(self):
        recipe = json.loads((be.RECIPES / 'nikki/recipe.json').read_text(encoding='utf-8'))
        self.assertNotIn('min_system', be.build_manifest(recipe, []))
        recipe['min_system'] = 'fusion-1.4.0'
        be.validate_recipe(recipe)
        self.assertEqual(be.build_manifest(recipe, [])['min_system'], 'fusion-1.4.0')
        for bad in ('1.4.0', 'fusion-1.4', 14, 'fusion-1.4.0\n'):
            recipe['min_system'] = bad
            with self.subTest(bad), self.assertRaisesRegex(be.BuildError, 'bad min_system'):
                be.validate_recipe(recipe)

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
        self.assertEqual({be.load_recipe(i)['group'] for i in PROXY_IDS}, {'proxy'})

    def test_shared_cores_are_one_version_one_binary_one_pin(self):
        # Only one proxy extension is installed at a time; the cores are shared in the build and the release:
        # every recipe that ships mihomo ships the same pinned release binary, and every recipe that installs
        # sing-box or Xray takes the signed official package, so a core upgrade is one change and a missed one
        # fails here. (Compiled here, Xray got the older Go of the SDK's pinned packages feed.)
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
        self.assertEqual([r['id'] for r in recipes if 'xray-core' in r['world']], ['passwall2'])
        for r in recipes:
            built = [o for p in r['sdk']['packages'] for o in p['outputs']] + r['sdk'].get('local_packages', [])
            for core in ('sing-box', 'xray'):
                self.assertFalse([o for o in built if o.startswith(core)], r['id'])
                self.assertFalse([d for d in r.get('downloads', []) if core in d['name']], r['id'])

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

    def test_nikki_patches_change_the_app_makefile_metadata_and_the_subscription_labels(self):
        recipe = be.load_recipe('nikki')
        (pkg,) = [p for p in recipe['sdk']['packages'] if p.get('patches')]
        self.assertEqual(pkg['name'], 'luci-app-nikki')
        depends, translations, labels = [patch_changes('nikki', name) for name in pkg['patches']]
        code = lambda change: {f: (removed, [line for line in added if not line.startswith('#')])
                               for f, (removed, added) in change.items()}
        # 0001: luci-base is no longer a build selection (the SDK would compile it and its C helpers) but still
        # a dependency of the APK; OpenWrt requires a version constraint on extra dependencies
        self.assertEqual(code(depends), {'Makefile': (
            ['LUCI_DEPENDS:=+luci-base +nikki'], ['LUCI_DEPENDS:=+nikki', 'LUCI_EXTRA_DEPENDS:=luci-base (>=0)'])})
        # 0002: translations carry the app's version, not the time the source was fetched
        self.assertEqual(code(translations), {'Makefile': ([], ['PKG_PO_VERSION:=$(PKG_VERSION)'])})
        # 0003: labels only; the value a choice stores stays the section id
        view = 'htdocs/luci-static/resources/view/nikki/'
        self.assertEqual(sorted(labels), [view + 'app.js', view + 'editor.js', view + 'profile.js'])
        for name in ('app.js', 'editor.js'):
            (removed,), (added,) = labels[view + name]
            self.assertEqual(removed.split("_('Subscription:')")[0], added.split("_('Subscription:')")[0])
        self.assertEqual(labels[view + 'profile.js'][0], [])

    @unittest.skipUnless(shutil.which('node'), 'Node.js is needed to run the LuCI expressions')
    def test_nikki_shows_the_stored_name_of_old_subscriptions(self):
        # before 1.27.0 a subscription was an unnamed section with a name option, since then a named one without it
        view = 'htdocs/luci-static/resources/view/nikki/'
        (name,) = [n for n in be.load_recipe('nikki')['sdk']['packages'][0]['patches'] if n.startswith('0003-')]
        changes = patch_changes('nikki', name)
        lines = {f: '\n'.join(changes[view + f][1]) for f in ('app.js', 'editor.js', 'profile.js')}
        script = """
            const sections = {cfg0a1b2c: {'.name': 'cfg0a1b2c', name: 'My airport'}, home: {'.name': 'home'}};
            const uci = {get: (config, section, option) => sections[section][option]};
            const _ = (text) => text, nikki = {subscriptionsDir: '/etc/nikki/subscriptions'}, s = {}, out = {};
            %(profile.js)s
            for (const subscription of Object.values(sections)) {
                const o = {value: (value, label) => (out[value] = label)};
                %(app.js)s
                %(editor.js)s
                out[subscription['.name']] = s.sectiontitle(subscription['.name']);
            }
            console.log(JSON.stringify(out));
        """ % lines
        result = subprocess.run(['node', '-'], input=script, text=True, capture_output=True, encoding='utf-8')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            'subscription:cfg0a1b2c': 'Subscription:My airport', 'subscription:home': 'Subscription:home',
            '/etc/nikki/subscriptions/cfg0a1b2c.yaml': 'Subscription:My airport',
            '/etc/nikki/subscriptions/home.yaml': 'Subscription:home',
            'cfg0a1b2c': 'My airport', 'home': 'home'})

    def test_the_portal_is_built_from_this_repository_without_any_feed(self):
        recipe = be.load_recipe('fusion-portal')
        (source,), (package,) = recipe['sources'], recipe['sdk']['packages']
        self.assertEqual(source['url'], 'https://github.com/Snrat/mu300-linux-next')
        self.assertTrue((TOP / source['license_file']).is_file())
        self.assertTrue((TOP / package['path'] / 'Makefile').is_file())
        # nothing to compile and nothing from elsewhere: no feed is updated for it, no other package is shipped
        self.assertEqual((recipe['sdk']['feeds'], recipe['sdk'].get('feed_installs', []), recipe['downloads']), ([], [], []))
        self.assertEqual(recipe['world'], package['outputs'])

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

    def test_passwall2_installs_both_official_cores(self):
        # the signed official packages: nothing built here provides them, the dependency check resolves them
        recipe = be.load_recipe('passwall2')
        built = [o for p in recipe['sdk']['packages'] for o in p['outputs']]
        for core in ('xray-core', 'sing-box'):
            self.assertIn(core, recipe['world'])
            self.assertNotIn(core, built)
        self.assertIn('Xray and sing-box cores', recipe['description'])
        (xray,) = [s for s in recipe['sources'] if s['name'] == 'xray-core']
        self.assertIn('signed OpenWrt 25.12.6 package', xray['note'])

    def test_both_kernels_have_what_passwall2_looks_for(self):
        # Our kernels have these built in, so /proc/modules never lists them. PassWall2 (get_transparent_proxy_support
        # in luasrc/passwall2/api.lua) then reads /proc/config.gz: without NFT_REDIR and NFT_TPROXY it hides the
        # transparent proxy options, without NF_TPROXY_IPV6 the IPv6 one.
        pro = runpy.run_path(str(TOP / 'platforms/ums9632/tools/u30pro-build.py'))
        native = pro['NATIVE'] / 'kernel/ums9632'
        command = pro['kernel_command']({'kernel_objects': Path('objects')}, 1)
        extra = [b for a, b in zip(command, command[1:]) if a == '--extra-config']
        kernels = {
            'ums9620': [TOP / 'upstream/mu300-mainline.config'],
            'ums9632': [native / name for name in ['minimal.config', *extra]],
        }
        self.assertEqual(sorted(kernels), sorted(be.load_recipe('passwall2')['platforms']))
        for platform, files in kernels.items():
            options = {}
            for path in files:  # merged in this order over allnoconfig; the last setting wins
                for line in path.read_text(encoding='utf-8').splitlines():
                    name, sep, value = line.partition('=')
                    if sep and name.startswith('CONFIG_'):
                        options[name[7:]] = value
                    elif line.startswith('# CONFIG_') and line.endswith(' is not set'):
                        options[line[9:-11]] = 'n'
            # NF_TPROXY_IPV6 is not named: NFT_TPROXY selects it if NF_TABLES_IPV6 (net/netfilter/Kconfig)
            for option in ('IKCONFIG', 'IKCONFIG_PROC', 'NFT_REDIR', 'NFT_TPROXY', 'NF_TABLES_IPV6'):
                with self.subTest(platform=platform, option=option):
                    self.assertEqual(options.get(option), 'y')
            for option in ('IPV6', 'NF_TPROXY_IPV6'):  # on by default and by that select, unless turned off
                with self.subTest(platform=platform, option=option):
                    self.assertEqual(options.get(option, 'y'), 'y')

    def passwall2_patches(self):
        (pkg,) = [p for p in be.load_recipe('passwall2')['sdk']['packages'] if p.get('patches')]
        self.assertEqual(pkg['name'], 'luci-app-passwall2')
        return pkg, pkg['patches']

    @unittest.skipUnless(os.name == 'posix', 'runs the functions with sh')
    def test_passwall2_intercepts_ipv6_dns_of_the_whole_lan(self):
        """A mobile network's /64 is shared with the LAN: the router's own address there is a /128, the prefix a route."""
        _, names = self.passwall2_patches()
        utils = patch_changes('passwall2', names[1])['root/usr/share/passwall2/utils.sh'][1]
        ours = patch_changes('passwall2', names[2])
        self.assertEqual(sorted(ours), ['root/etc/hotplug.d/iface/98-passwall2', 'root/usr/share/passwall2/utils.sh'])
        function = utils[utils.index('get_lan_cidrs() {'):]
        function = function[:function.index('}') + 1]
        address = function.index('\t\tip -o "-$family" addr show dev "$device" 2>/dev/null')
        fixed = function[:address + 1] + ours['root/usr/share/passwall2/utils.sh'][1] + function[address + 1:]
        ip = r"""ip() { case "$*" in
"-o -4 addr show dev br-lan") echo '7: br-lan    inet 192.168.77.1/24 brd 192.168.77.255 scope global br-lan' ;;
"-o -6 addr show dev br-lan") echo '7: br-lan    inet6 2001:db8:1:2::5/128 scope global nodad'
  echo '7: br-lan    inet6 fd66:1126:7956::1/60 scope global noprefixroute'; echo '7: br-lan    inet6 fe80::1/64 scope link' ;;
"-6 route show dev br-lan") printf '%s\n' '2001:db8:1:2::77 metric 1024 pref medium' '2001:db8:1:2::/64 metric 128 pref medium' \
  '2001:db8:9::/56 via fd66:1126:7956::2 metric 1024 pref medium' \\
  '2000::/3 proto static metric 1024 pref medium' '3000::/4 proto static metric 1024 pref medium' 'fd66:1126:7956::/60 proto static metric 1024 pref medium' \
  'fe80::/64 proto kernel metric 256 pref medium' ;;
*) exit 9 ;; esac; }
"""
        nets = lambda lines, family: sh(ip + '\n'.join(lines) + '\nget_lan_cidrs %s br-lan' % family)
        own = '2001:db8:1:2::5/128\nfd66:1126:7956::1/60\nfe80::1/64\n'
        self.assertEqual(nets(function, 6), (0, own), "upstream's own: the clients' network is not in it")
        self.assertEqual(nets(fixed, 6), (0, own + '2001:db8:1:2::/64\n'))
        self.assertEqual(nets(fixed, 4), (0, '192.168.77.1/24\n'))
        # every interface event asks again, and once more when the route came after it
        hotplug = '\n'.join(ours['root/etc/hotplug.d/iface/98-passwall2'][1])
        self.assertEqual(hotplug.count('update_lan_sets'), 2)
        self.assertIn('sleep 15', hotplug)

    @unittest.skipUnless(os.name == 'posix', 'runs the function with sh')
    def test_passwall2_can_be_switched_off_during_an_update(self):
        _, names = self.passwall2_patches()
        added = patch_changes('passwall2', names[3])['root/etc/init.d/passwall2'][1]
        function = '\n'.join(added[added.index('all_disabled() {'):added.index('}') + 1])
        get = 'config_n_get() { case "$2" in enabled) echo "$ON" ;; acl_enable) echo "$ACL" ;; *) echo "$3" ;; esac; }\n'
        off = lambda **env: sh(get + function + '\nall_disabled', **env)[0] == 0
        self.assertTrue(off(ON='0', ACL='0'))
        self.assertFalse(off(ON='1', ACL='0'))
        self.assertFalse(off(ON='0', ACL='1'))

    def test_passwall2_logs_no_subscription_link(self):
        _, names = self.passwall2_patches()
        ((path, (removed, added)),) = patch_changes('passwall2', names[4]).items()
        self.assertEqual((path, removed), ('luasrc/passwall2/api.lua', []))
        self.assertIn('\tresult = result:gsub("[Hh][Tt][Tt][Pp][Ss]?://%S+", "[URL]")', added)

    @unittest.skipUnless(os.name == 'posix', 'runs the script with sh')
    def test_passwall2_removal_deletes_only_its_own_firewall_section(self):
        pkg, (name, *_) = self.passwall2_patches()
        # a patched app must not pass for upstream's own release of the same version
        self.assertGreater(pkg['release'], int(pkg['expect']['PKG_RELEASE']))
        changes = patch_changes('passwall2', name)
        self.assertEqual(list(changes), ['Makefile'])
        removed, added = changes['Makefile']
        self.assertEqual(removed, [])
        # postrm: OpenWrt packs it as apk's post-deinstall script, which an update does not run
        self.assertEqual((added[0], added[1], added[-2], added[-1]),
                         ('define Package/$(PKG_NAME)/postrm', '#!/bin/sh', 'endef', ''))
        script = '\n'.join(added[1:-2])
        self.assertIn('rm -f /var/etc/passwall2.include', script)
        with tempfile.TemporaryDirectory() as td:
            include = Path(td) / 'passwall2.include'
            script = script.replace('/var/etc/passwall2.include', str(include)).replace('$$', '$')
            uci = 'uci() { echo "uci $*"; [ "$2" != delete ] || [ -z "$GONE" ]; }\n'
            include.write_text('#')
            self.assertEqual(sh(uci + script, IPKG_INSTROOT='/image'), (0, ''))
            self.assertTrue(include.exists())
            self.assertEqual(sh(uci + script), (0, 'uci -q delete firewall.passwall2\nuci commit firewall\n'))
            self.assertFalse(include.exists())
            # the user deleted the section before: nothing of the firewall configuration is written
            self.assertEqual(sh(uci + script, GONE='1'), (0, 'uci -q delete firewall.passwall2\n'))

    def test_passwall2_pins_agree_with_each_other(self):
        recipe = be.load_recipe('passwall2')
        sources = {s['name']: s for s in recipe['sources']}
        packages = {p['name']: p for p in recipe['sdk']['packages']}
        self.assertEqual(packages['geoview']['expect']['PKG_HASH'], sources['geoview']['sha256'])
        self.assertEqual(sources['chinadns-ng']['sha256'],
                         '42ddd494200ec6d88b35902927688d316bc23e06e6c08d9e01eb2412196ab845')
        app = packages['luci-app-passwall2']['expect']
        self.assertEqual(app['PKG_VERSION'], recipe['version']['upstream'])
        self.assertEqual(sources['openwrt-passwall2']['tag'], '%s-%s' % (app['PKG_VERSION'], app['PKG_RELEASE']))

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

    def openclash_patch(self, number):
        (pkg,) = be.load_recipe('openclash')['sdk']['packages']
        (name,) = [n for n in pkg['patches'] if n.startswith(number + '-')]
        return patch_changes('openclash', name)

    def test_patched_openclash_replaces_the_installed_one(self):
        # extension builds 1 and 2 installed 0.48.002 without a release; apk skips a package of the same version
        (pkg,) = be.load_recipe('openclash')['sdk']['packages']
        self.assertEqual(len(pkg['patches']), 6)
        self.assertNotIn('release', pkg)  # the builder can only replace a PKG_RELEASE line, upstream has none
        self.assertEqual(self.openclash_patch('0003'), {'Makefile': ([], ['PKG_RELEASE:=3'])})

    def test_openclash_accepts_ruby_3_4_numbers_and_still_no_dangerous_syntax(self):
        (change,) = self.openclash_patch('0001').items()
        self.assertEqual(change[0], 'root/usr/share/openclash/YAML.rb')
        old, new = [set(' '.join(lines).split()) for lines in change[1]]
        self.assertEqual(new - old, {'INTEGER', 'FLOAT', 'RATIONAL', 'IMAGINARY', 'REGX', 'VCALL'})
        self.assertEqual(old - new, set())
        # commands in backticks, globals, definitions and constants by path stay refused
        self.assertFalse(new & {'XSTR', 'DXSTR', 'GVAR', 'GASGN', 'DEFN', 'DEFS', 'CLASS', 'COLON2', 'COLON3'})

    @unittest.skipUnless(os.name == 'posix', 'runs the function with sh')
    def test_openclash_watchdog_notices_a_lost_tun_default_route(self):
        (change,) = self.openclash_patch('0002').items()
        self.assertEqual(change[0], 'root/usr/share/openclash/openclash_watchdog.sh')
        removed, added = change[1]
        function = '\n'.join(added[added.index('proxy_tun_route_missing()'):added.index('}') + 1])
        for option in ('en_mode', 'ipv6_mode'):  # the loop reads both modes the function looks at
            self.assertEqual(len([line for line in added if line.startswith('   %s=$(uci_get_config' % option)]), 1)
        self.assertEqual(len([line for line in added if line.endswith('&& proxy_tun_route_missing; then')]), 1)
        (old_check,) = [line.split(' && ')[-1].split(';')[0] for line in removed if 'table 354' in line]

        throw = 'throw 10.0.0.0/8 \nthrow 192.168.0.0/16 '
        tun, tproxy = 'default dev utun scope link ', 'local default dev lo scope host '
        tun6 = 'default dev utun metric 1024 pref medium'
        ip = ('ip() { case "$*" in "route list table 354") echo "$V4" ;; "-6 route list table 354") echo "$V6" ;; '
              '*) exit 9 ;; esac; }\n')
        missing = lambda check, **env: sh(ip + function + '\n' + check, **env) == (0, '')
        cases = {
            # en_mode, ipv6_mode, IPv4 table, IPv6 table: route missing
            'TUN, normal': ('fake-ip-tun', '0', throw + '\n' + tun, '', False),
            'TUN, route lost, throw entries left': ('fake-ip-tun', '0', throw, '', True),
            'mixed, route lost': ('redir-host-mix', '0', throw, '', True),
            'TUN, table empty': ('redir-host-tun', '0', '', '', True),
            'TUN for both, normal': ('fake-ip-tun', '2', throw + '\n' + tun, tun6, False),
            'TUN for both, IPv6 route lost': ('fake-ip-tun', '3', throw + '\n' + tun, '', True),
            # utun carries IPv6 alone: the IPv4 table has no TUN route and needs none
            'IPv6-only TUN, normal': ('fake-ip', '2', throw + '\n' + tproxy, tun6, False),
            'IPv6-only TUN, route lost': ('fake-ip', '2', throw + '\n' + tproxy, 'fe80::/64 dev utun', True),
            'no TUN': ('fake-ip', '0', throw + '\n' + tproxy, '', False),
            'no TUN, mode unset': ('', '0', '', '', False),
        }
        for label, (en_mode, ipv6_mode, v4, v6, expected) in cases.items():
            with self.subTest(label):
                env = {'en_mode': en_mode, 'ipv6_mode': ipv6_mode, 'V4': v4, 'V6': v6}
                self.assertEqual(missing('proxy_tun_route_missing', **env), expected)
        # what v0.48.002 looked at: the throw entries keep the table from ever being empty
        self.assertEqual(old_check, '[ -z "$(ip route list table 354)" ]')
        self.assertFalse(missing(old_check, en_mode='fake-ip-tun', ipv6_mode='0', V4=throw, V6=''))

    @unittest.skipUnless(os.name == 'posix', 'runs the function with sh')
    def test_openclash_watchdog_notices_missing_rules(self):
        ((path, (_, added)),) = self.openclash_patch('0004').items()
        self.assertEqual(path, 'root/usr/share/openclash/openclash_watchdog.sh')
        function = '\n'.join(added[added.index('proxy_rules_missing()'):added.index('}') + 1])
        # "firewall" is skipped after ten reloads in five minutes: that is one way the rules went missing
        self.assertIn('         /etc/init.d/openclash reload "manual"', added)
        nft = 'nft() { case "$*" in "list chain inet fw4 dstnat") echo "$NAT" ;; "list chain inet fw4 mangle_prerouting") echo "$MANGLE" ;; *) exit 9 ;; esac; }\n'
        missing = lambda mode, nat='', mangle='', fw4='/sbin/fw4': sh(
            nft + function + '\nproxy_rules_missing', en_mode=mode, NAT=nat, MANGLE=mangle, FW4=fw4) == (0, '')
        nat = 'meta nfproto { ipv4 } ip protocol tcp counter packets 3 bytes 180 jump openclash'
        dns = 'udp dport 53 counter packets 3 bytes 180 jump openclash_dns_redirect'
        mangle = 'meta nfproto { ipv4 } counter packets 3 bytes 180 jump openclash_mangle'
        for mode in ('fake-ip', 'redir-host', 'redir-host-mix'):
            self.assertFalse(missing(mode, nat=nat + '\n' + dns), mode)
            self.assertTrue(missing(mode, nat=dns, mangle=mangle), mode)
        for mode in ('fake-ip-tun', 'redir-host-tun'):
            self.assertFalse(missing(mode, mangle=mangle), mode)
            self.assertTrue(missing(mode, nat=nat), mode)
        self.assertFalse(missing('fake-ip', fw4=''))  # iptables is not looked at

    @unittest.skipUnless(os.name == 'posix', 'runs the lines with sh')
    def test_openclash_takes_over_nothing_that_comes_from_the_wan(self):
        ((path, (removed, added)),) = self.openclash_patch('0005').items()
        self.assertEqual(path, 'root/etc/init.d/openclash')
        names = '\n'.join(added[added.index("   not_wan=$(nft list chain inet fw4 input 2>/dev/null |awk '"):][:11])
        self.assertTrue(names.endswith('&& not_wan="iifname != { $not_wan }"'), names)
        rules = [line.strip() for line in added if line.strip().startswith('nft ')]
        self.assertEqual(len(rules), 14)  # TCP, UDP and TUN, DNS in both modes, for IPv4 and IPv6
        plain = lambda rule: rule.replace('$not_wan ', '').replace('nft "', 'nft \'').rstrip('"\'')
        self.assertEqual([plain(r) for r in rules], [line.strip().rstrip('"\'') for line in removed])
        chain = r"""nft() { case "$*" in "list chain inet fw4 input") printf '%s\n' 'type filter hook input priority filter; policy drop;' \
  'iif "lo" accept comment "!fw4: Accept traffic from loopback"' \
  'iifname { "br-lan", "eth9" } jump input_lan comment "!fw4: Handle lan IPv4/IPv6 input traffic"' "$WAN" ;; *) echo "$*" ;; esac; }
"""
        comment = ' jump input_wan comment "!fw4: Handle wan IPv4/IPv6 input traffic"'
        for wan, expected in (('iifname "sipa_eth0"' + comment, {'"sipa_eth0"'}),
                              ('iifname { "wlan0", "sipa_eth0" }' + comment, {'"sipa_eth0"', '"wlan0"'}),
                              ('iifname { "eth9", "sipa_eth0" }' + comment, {'"sipa_eth0"'}),  # eth9 is in the LAN zone too
                              ('iifname "eth9"' + comment, set()),
                              ('', set())):  # no WAN zone, as on an access point: as before
            code, out = sh(chain + names + '\necho "$not_wan"\n' + '\n'.join(rules), WAN=wan)
            guard, *lines = out.splitlines()
            self.assertEqual(set(re.findall('"[^"]*"', guard)), expected)
            self.assertEqual(guard, 'iifname != { %s }' % guard[13:-2] if expected else '')
            self.assertEqual(len(lines), 14)
            for line in lines:
                self.assertRegex(line, r'fw4 (dstnat|mangle_prerouting)( position 0)? ' + re.escape(guard) + ' ?(meta nfproto|ip6 nexthdr)')

    def test_openclash_sends_no_secret_age_key(self):
        changes = self.openclash_patch('0006')
        removed, added = changes['root/usr/share/openclash/openclash_curl.sh']
        self.assertEqual(len([line for line in removed if 'X-Age-Public-Key: ${SECRET_KEY}' in line]), 4)
        self.assertFalse([line for line in added if 'SECRET_KEY' in line])
        self.assertIn('    case "$AGE_PUBLIC_KEY" in age1*) ;; *) AGE_PUBLIC_KEY="" ;; esac', added)
        (call,) = [line for line in changes['root/usr/share/openclash/openclash.sh'][1] if line.startswith('DOWNLOAD_FILE_CURL')]
        self.assertNotIn('SECRET_KEY', call)
        # the core by its own path: the link /etc/openclash/clash is made by the first start, which needs this download
        asked = '\n'.join(changes['root/usr/share/openclash/openclash.sh'][1])
        self.assertIn('age_core="/etc/openclash/core/clash_meta"', asked)
        self.assertNotIn('"$CLASH"', asked)

    def test_every_patch_file_is_listed_by_its_recipe(self):
        # a file left behind is never applied, but it still counts in the recipe stamp
        for ident in IDS:
            with self.subTest(ident):
                files = [p.name for p in (be.RECIPES / ident / 'patches').rglob('*') if p.is_file()]
                listed = [name for _, _, name, _ in be.recipe_patches(be.load_recipe(ident))]
                self.assertEqual(sorted(files), sorted(listed))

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
        for name in ('luci-app-passwall2-26.12.1-r3.apk', 'xray-core-26.11.9-r2.apk', 'unzip-6.0-r9.apk'):
            p = self.dir / name
            p.write_bytes(('payload of ' + name).encode() * 50)
            self.apks.append(p)
        self.licenses = {'LICENSES/%s.txt' % s['name']: b'licence text' for s in self.recipe['sources']}

    def test_manifest_fields(self):
        m = be.build_manifest(self.recipe, self.apks)
        self.assertEqual(m['format'], 1)
        self.assertEqual((m['id'], m['group'], m['openwrt'], m['arch']), ('passwall2', 'proxy', '25.12.6', 'aarch64_generic'))
        self.assertEqual(m['version'], '26.12.1-2')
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

    def test_a_package_has_the_version_of_the_source_named_for_it(self):
        # xray-core is taken from the feed, which moves on; the signed manifest would name the old source for it
        def manifest(name):
            path = self.dir / name
            path.write_bytes(b'x')
            return be.build_manifest(self.recipe, [path])
        for name in ('xray-core-26.12.1-r1.apk', 'xray-core-26.11.90-r2.apk', 'geoview-0.2.10-r1.apk'):
            with self.subTest(name), self.assertRaisesRegex(be.BuildError, name.rsplit('-', 1)[0]):
                manifest(name)
        # the package release is not part of the source version; a source without a tag or package claims nothing
        for name in ('xray-core-26.11.9-r3.apk', 'geoview-0.2.9-r1.apk', 'chinadns-ng-2025.08.09-r1.apk',
                     'tcping-0.3-r1.apk', 'sing-box-1.13.22-r1.apk', 'luci-i18n-passwall2-ru-26.12.1.apk'):
            with self.subTest(name):
                self.assertEqual(manifest(name)['packages'][0]['file'], 'apk/' + name)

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
        names = [n for p in self.recipe['sdk']['packages'] for n in p.get('patches', [])]
        content = {'LICENSES/patches/' + n: (be.RECIPES / 'passwall2' / 'patches' / n).read_bytes() for n in names}
        m = be.build_manifest(self.recipe, self.apks)
        self.assertEqual(m['patches'], [{'package': 'luci-app-passwall2', 'source': 'openwrt-passwall2', 'file': file,
                                         'sha256': hashlib.sha256(data).hexdigest()} for file, data in content.items()])
        members = be.patch_members(self.recipe)
        self.assertEqual(members, content)
        out = self.dir / 'patched.fusion-ext.zip'
        be.write_package(out, m, self.apks, {**self.licenses, **members})
        ext = extlib.load_extension(out)  # format 1 readers: LICENSES/ members and unknown manifest fields are fine
        self.assertLessEqual(set(content), set(ext.licenses))
        with zipfile.ZipFile(out) as z:
            self.assertEqual({file: z.read(file) for file in content}, content)

    def test_a_recipe_without_patches_records_none(self):
        recipe = be.load_recipe('homeproxy')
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
                if info.filename.endswith('xray-core-26.11.9-r2.apk'):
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
(1/5) Installing libyaml (0.2.5-r2)
(2/5) Installing lyaml (6.2.7-r2)
(3/5) Installing geoview (0.2.9-r1)
(4/5) Installing xray-core (26.11.9-r2)
(5/5) Installing luci-app-passwall2 (26.12.1-r3)
OK: 70.0 MiB in 260 packages
"""


class DependencyCheck(unittest.TestCase):
    built = {'geoview': '0.2.9-r1', 'luci-app-passwall2': '26.12.1-r3'}

    def test_parse(self):
        rows = be.parse_simulation(SIM_OK)
        self.assertEqual(rows[2], ('Installing', 'geoview', '0.2.9-r1'))
        self.assertEqual(len(rows), 5)

    def test_accepts_a_clean_resolution(self):
        ship = be.check_simulation(be.parse_simulation(SIM_OK), self.built, [])
        self.assertIn(('lyaml', '6.2.7-r2'), ship)
        self.assertIn(('xray-core', '26.11.9-r2'), ship)
        self.assertEqual(len(ship), 5)

    def test_rejects_any_change_to_the_default_image(self):
        for verb in ('Upgrading', 'Downgrading', 'Purging', 'Reinstalling', 'Replacing'):
            text = SIM_OK + '(6/6) %s dnsmasq-full (2.93-r2)\n' % verb
            with self.subTest(verb), self.assertRaises(be.BuildError) as ctx:
                be.check_simulation(be.parse_simulation(text), self.built, [])
            self.assertIn('dnsmasq-full', str(ctx.exception))

    def test_rejects_when_a_feed_package_outranks_the_built_one(self):
        text = SIM_OK.replace('geoview (0.2.9-r1)', 'geoview (0.2.10-r1)')
        with self.assertRaises(be.BuildError) as ctx:
            be.check_simulation(be.parse_simulation(text), self.built, [])
        self.assertIn('geoview', str(ctx.exception))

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
