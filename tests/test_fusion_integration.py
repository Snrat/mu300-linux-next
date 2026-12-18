"""Check model routing and LAN alias ownership on private fixtures."""
import contextlib
import io
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
BUILD = runpy.run_path(str(ROOT / 'tools/fusion-build.py'))


class FusionBuild(unittest.TestCase):
    def test_group_models_with_same_firmware(self):
        out = io.StringIO()
        with patch.object(sys, 'argv', ['fusion-build', 'plan', '--model', 'U30 Air',
                                       '--model', 'MU5352', '--model', 'MU3356']), contextlib.redirect_stdout(out):
            self.assertEqual(BUILD['main'](), 0)
        plan = json.loads(out.getvalue())
        self.assertEqual([(p['profile'], p['source']) for p in plan],
                         [('mu300-6.18', '.'), ('f50pro-6.18', 'platforms/ums9632')])
        with self.assertRaises(ValueError):
            BUILD['resolve'](['unverified model'])

    def test_preflight_failure_prevents_every_package(self):
        argv = ['fusion-build', 'package']
        with patch.object(sys, 'argv', argv), patch.dict(BUILD['main'].__globals__) as env:
            calls = []
            def execute(step, action):
                calls.append((step['target'], action))
                return int(step['target'] == 'u30pro')
            env['execute'] = execute
            self.assertEqual(BUILD['main'](), 1)
        self.assertEqual(calls, [('mu300', 'check'), ('u30pro', 'check'), ('f50pro', 'check')])

    def test_source_build_assembles_only_new_releases_for_all_three_profiles(self):
        source = runpy.run_path(str(ROOT / 'tools/fusion-source-build.py'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            pro = root / 'platforms/ums9632'
            for tree in (root, pro):
                (tree / 'release').mkdir(parents=True)
            (pro / 'release/u30pro-openwrt-old.zip').touch()
            events = []
            host = root / 'work/artifacts/fusion-host/fixture'

            def build_step(tree, python, script, action, *args, env):
                self.assertFalse(any(name.startswith('OPENWRT_GUI') for name in env))
                events.append(action)
                if action == 'build':
                    self.assertEqual((tree, script), (root, 'tools/build-release.py'))
                    self.assertEqual(args[args.index('--profiles')+1:args.index('--profiles')+3], ('u30pro-6.18', 'f50pro-6.18'))
                    # The UMS9632 package still writes its ZIPs to platforms/ums9632/release.
                    (pro / 'release/u30pro-openwrt-new.zip').touch()
                    (pro / 'release/f50pro-openwrt-new.zip').touch()
                elif action == 'package':
                    self.assertEqual((tree, script), (root, 'tools/build-release.py'))
                    (root / 'release/mu300-openwrt-new.zip').touch()
                else:
                    self.assertEqual((tree, script), (root, 'tools/fusion-build.py'))
                    self.assertEqual(args[:2], ('--host-set', host))
                    self.assertEqual([path.name for path in args[3::2]], [
                        'mu300-openwrt-new.zip', 'u30pro-openwrt-new.zip', 'f50pro-openwrt-new.zip'])

            def build_mu300(work, env, jobs):
                self.assertEqual(work, root / 'work')
                self.assertEqual(jobs, 3)
                events.append('mu300')

            with patch.dict(source['main'].__globals__, ROOT=root, PRO=pro, call=build_step,
                            build_mu300=build_mu300, host_set=lambda work, selected: host,
                            require_linux_builder=lambda: None, rootfs_helper_env=lambda _: {}), \
                    patch('shutil.which', return_value='/mock/docker'), \
                    patch('subprocess.check_output', return_value=''):
                self.assertEqual(source['main'](['--workspace', str(root / 'work'), '--jobs', '3']), 0)
            self.assertEqual(events, ['build', 'mu300', 'package', 'bundle'])

    def test_compile_continues_without_host_programs_and_binds_package_to_revision(self):
        source = runpy.run_path(str(ROOT/'tools/fusion-source-build.py'))
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory).resolve()
            revision = 'a' * 40
            events = []
            editions = []
            hosts = []

            def run(tree, python, script, action, *args, env):
                events.append(action)
                if action == 'bundle':
                    editions.append(args[:2])

            def host_set(workspace, selected):
                # checked before anything is packaged
                self.assertEqual(events[-2:], ['compile', 'mu300'] if len(hosts) == 0 else ['package', 'bundle'])
                self.assertEqual(workspace, work)
                hosts.append(selected)
                return work/'host'

            with patch.dict(source['main'].__globals__, clean_source_revision=lambda: revision,
                            call=run, build_mu300=lambda *args: events.append('mu300'),
                            host_set=host_set, outputs=lambda *args: work/'verified.zip',
                            require_linux_builder=lambda: None, rootfs_helper_env=lambda _: {}), \
                    patch('shutil.which', side_effect=lambda engine: '/mock/'+engine):
                args = ['--workspace', str(work)]
                self.assertEqual(source['main']([*args, '--compile-only']), 0)
                self.assertEqual(events, ['compile', 'mu300'])
                self.assertEqual(json.loads((work/'fusion-build/prepared-source.json').read_text()),
                                 {'source_commit': revision, 'container_engine': 'docker'})
                self.assertEqual(hosts, [])
                self.assertEqual(source['main']([*args, '--package-only']), 0)
                self.assertEqual(events, ['compile', 'mu300', 'package', 'bundle'])
                self.assertEqual(source['main']([*args, '--package-only', '--host-set', str(work/'other')]), 0)
                self.assertEqual(events[-2:], ['package', 'bundle'])
                self.assertEqual(hosts, [None, work/'other'])
                self.assertEqual(editions, [('--host-set', work/'host')] * 2)
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
                    source['main']([*args, '--compile-only', '--host-set', str(work/'other')])
                self.assertIn('--compile-only does not create', errors.getvalue())
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
                    source['main']([*args, '--package-only', '--container-engine', 'podman'])
                self.assertIn('same container engine', errors.getvalue())
                revision = 'b' * 40
                errors = io.StringIO()
                with contextlib.redirect_stderr(errors), self.assertRaises(SystemExit):
                    source['main']([*args, '--package-only'])
                self.assertIn('current source revision', errors.getvalue())

    def test_podman_selection_and_cli_translation(self):
        source = runpy.run_path(str(ROOT/'tools/fusion-source-build.py'))
        with tempfile.TemporaryDirectory() as directory:
            podman = Path(directory)/'podman'
            podman.write_text('#!/bin/sh\nprintf "%s\\n" "$@"\n')
            podman.chmod(0o755)
            with patch('shutil.which', side_effect={'docker': None, 'podman': str(podman)}.get):
                engine, env = source['container_environment']('auto')
            self.assertEqual(engine, 'podman')
            self.assertEqual(env['FUSION_PODMAN'], str(podman))
            self.assertEqual(Path(env['PATH'].split(os.pathsep)[0]), ROOT/'tools/fusion-podman')
            for args, expected in (
                    (['import', '--platform', 'linux/arm64', 'rootfs.tar.gz', 'openwrt'],
                     ['import', '--os', 'linux', '--arch', 'arm64', 'rootfs.tar.gz', 'openwrt']),
                    (['volume', 'create', 'kernel-cache'],
                     ['volume', 'create', '--ignore', 'kernel-cache']),
                    (['run', '--rm', '-v', '/tmp/build root:/target', 'openwrt'],
                     ['run', '--security-opt', 'label=disable', '--rm', '-v', '/tmp/build root:/target', 'openwrt']),
                    (['run', '--rm', 'openwrt'], ['run', '--rm', 'openwrt']),
                    (['image', 'inspect', 'openwrt'], ['image', 'inspect', 'openwrt'])):
                with self.subTest(args=args):
                    output = subprocess.check_output(['docker', *args], env={**os.environ, **env}, text=True)
                    self.assertEqual(output.splitlines(), expected)


class RelayAddress(unittest.TestCase):
    def test_failed_add_preserves_owned_address_and_exit_preserves_existing(self):
        base = 'openwrt/overlay/opt/mu300/bin/ndp-learn'
        # One copy: every image, the UMS9632 ones included, ships the repository's.
        for target in ('',):
            with self.subTest(target=target):
                source = (ROOT / target / base).read_text()
                prefix = source.split('prefix_hosts() {', 1)[1].split('\n\ndrop_old_prefix', 1)[0]
                # the probe, its default route and the alias (PROBE6= to the owned address's functions)
                addresses = source.split('\nPROBE6=', 1)[1].split('\nlast_prefixes=', 1)[0]
                # the LAN's mode as the user has it (the pause's record while the LAN's IPv6 is paused, uci otherwise)
                lan_ra = source.split('\nLAN6_PAUSE=', 1)[1].split('\n\n', 1)[0]
                shell = '''
set -eu
IFACE=sipa_eth8
prefixes=2001:db8:0:0::/64
candidate=2001:db8::10
mode=relay
seen=
prior=
gone=
reject=
uci() { printf '%s\\n' "$mode"; }
ip() {
    case "$*" in
        '-6 route get '*' fibmatch') printf 'default via fe80::1 dev %s metric 10\\n' "$IFACE" ;;
        '-6 route get '*) printf 'via fe80::1 dev %s src %s metric 10\\n' "$IFACE" "$candidate" ;;
        '-6 -o addr show dev br-lan')
            [ -z "$prior" ] || printf '1: br-lan inet6 %s/128 scope global\\n' "$prior"
            [ -z "$seen" ] || printf '1: br-lan inet6 %s/128 scope global\\n' "$seen" ;;
        '-6 addr add '*)
            [ -z "$reject" ] || return 1
            prior=$seen; seen=${4%/128} ;;
        '-6 addr del '*)
            gone=${4%/128}
            if [ "$gone" = "$seen" ]; then seen=; fi
            if [ "$gone" = "$prior" ]; then prior=; fi ;;
        *) return 5 ;;
    esac
}
'''
                shell += '\nLAN6_PAUSE=' + lan_ra + '\nprefix_hosts() {' + prefix + '\nPROBE6=' + addresses + '''
publish_address
[ "$owned_address" = 2001:db8::10 ]
candidate=2001:db8::20
reject=yes
if publish_address; then exit 20; fi
[ "$seen" = 2001:db8::10 ] && [ -z "$gone" ]
reject=
publish_address
[ "$seen" = 2001:db8::20 ] && [ "$gone" = 2001:db8::10 ]
withdraw_address
[ -z "$seen" ] && [ "$gone" = 2001:db8::20 ]
seen=2001:db8::20
gone=
publish_address
withdraw_address
[ "$seen" = 2001:db8::20 ] && [ -z "$gone" ]
'''
                result = subprocess.run(['sh', '-c', shell], env={**os.environ, 'LC_ALL': 'C',
                                        'MU300_LAN6_PAUSE': str(ROOT / 'no-such-lan6-pause')},
                                        capture_output=True, text=True, timeout=5)
                self.assertEqual(result.returncode, 0, result.stderr)


class FusionOTA(unittest.TestCase):
    def test_published_upstream_paths_are_blocked_before_any_runtime_action(self):
        updater = 'rootfs/overlay/opt/mu300/bin/mu300-update'
        with tempfile.TemporaryDirectory() as folder:
            temp = Path(folder)
            (temp / 'image-version').write_text('mu300-fusion-0.1.0-preview.2-test\n')
            check_uid = temp / 'id'
            check_uid.write_text('#!/bin/sh\necho 0\n')
            check_uid.chmod(0o755)
            # Phase F: check is handed to fusion-update (a stand-in here); everything that would install,
            # roll back or clean with the inherited updater is refused.
            stand_in = temp / 'fusion-update'
            stand_in.write_text('#!/bin/sh\necho "MU300 Fusion: fusion-update $*"\n')
            stand_in.chmod(0o755)
            env = dict(os.environ, PATH=str(temp) + ':' + os.environ['PATH'], MU300_BIN=str(temp))
            for path in (ROOT / updater,):  # one copy for every image
                script = temp / 'updater'
                script.write_text(path.read_text().replace('CONF=/etc/mu300', f'CONF="{temp}"'))
                for verb in ('check', 'apply', 'boot', 'kernel', 'rollback', 'rollback-boot', 'clean'):
                    args = [verb, '6.18'] if verb == 'kernel' else [verb]
                    result = subprocess.run(['sh', str(script), *args], env=env,
                                            capture_output=True, text=True, timeout=5)
                    self.assertEqual(result.returncode, int(verb != 'check'), verb)
                    self.assertIn('MU300 Fusion', result.stdout + result.stderr)
                    if verb == 'check':
                        self.assertEqual(result.stdout, 'MU300 Fusion: fusion-update check\n')
                    else:
                        self.assertIn('fusion-update', result.stderr)


class TrafficBackup(unittest.TestCase):
    @unittest.skipUnless(shutil.which('node'), 'requires Node.js')
    def test_csv_and_json_call_distinct_endpoints_with_original_arguments(self):
        script = ROOT / 'openwrt/luci-app-mu300/htdocs/luci-static/resources/mu300/common.js'
        js = '''
const assert = require('node:assert/strict');
const src = require('fs').readFileSync(process.argv[1], 'utf8');
const rpc = {declare: ({method}) => (...args) => ({method, args})};
const M = (new Function('rpc', 'baseclass', '_', src))(rpc, {extend: x => x}, x => x);
assert.deepEqual(M.callTrafficExport('1', true), {method: 'traffic_export', args: ['1', true]});
assert.deepEqual(M.callTrafficImport('0', 'csv', 'replace', true),
                 {method: 'traffic_import', args: ['0', 'csv', 'replace', true]});
assert.deepEqual(M.callTrafficBackupExport('1'), {method: 'traffic_backup_export', args: ['1']});
assert.deepEqual(M.callTrafficBackupImport('json', true, '0'),
                 {method: 'traffic_backup_import', args: ['json', true, '0']});
'''
        subprocess.run(['node', '-e', js, str(script)], check=True, timeout=5)
