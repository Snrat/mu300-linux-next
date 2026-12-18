"""Fail closed when KVM is only requested, or optional modules never get shipped."""
import hashlib
import gzip
import importlib.util
import io
import re
import runpy
import shutil
import subprocess
import tarfile
import tempfile
import unittest
from pathlib import Path

from helpers import TOP

spec = importlib.util.spec_from_file_location('container_support', TOP / 'upstream/check-container-support.py')
support = importlib.util.module_from_spec(spec)
spec.loader.exec_module(support)
AUDIT = runpy.run_path(str(TOP / 'upstream/audit-bundle.py'))


class ContainerSupport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.out = Path(self.tmp.name)
        (self.out / 'modules').mkdir()
        for name in ('modules.builtin', 'modules.builtin.modinfo'):
            (self.out / name).write_bytes(b'builtin metadata')
        self.config = {key: 'y' for key in support.BUILTIN}
        self.config.update({key: 'm' for key in support.MODULES})
        # a kernel configured from the whole fragment, as build.sh configures one
        fragment = (TOP / 'upstream/mu300-mainline.config').read_text(encoding='utf-8')
        self.config.update({k.removeprefix('CONFIG_'): v for k, v in re.findall(r'^(CONFIG_\w+)=(.*)$', fragment, re.M)})
        (self.out / 'Image').write_bytes(b'Linux version 6.18.54 test Image')
        for name in support.MODULES.values():
            (self.out / 'modules' / f'{name}.ko').write_bytes(name.encode() + b'\0vermagic=6.18.54 SMP\0')
        (self.out / 'modules/dependency.ko').write_bytes(b'needed dependency\0vermagic=6.18.54 SMP\0')
        (self.out / 'modules/sipa-dele.ko').write_bytes(
            b'vermagic=6.18.54 SMP\0sipa_dele_wait\0sipa_dele_ready\0')
        self.write_config()
        (self.out / 'modules.in-tree').write_text('\n'.join(p.name for p in (self.out / 'modules').glob('*.ko')) + '\n')
        self.manifests()

    def write_config(self, extra=''):
        config = ''.join(f'CONFIG_{k}={v}\n' for k, v in self.config.items()) + extra
        (self.out / 'kernel.config').write_text(config)
        (self.out / 'Image').write_bytes(b'Linux version 6.18.54 test Image' + b'IKCFG_ST' + gzip.compress(config.encode()) + b'IKCFG_ED')

    def manifests(self):
        for manifest, names in [('kernel.sha256', ['Image', 'kernel.config']),
                                ('modules.sha256', ['Image', 'kernel.config'] +
                                 sorted(f'modules/{p.name}' for p in (self.out / 'modules').glob('*.ko')))]:
            (self.out / manifest).write_text(''.join(
                f'{hashlib.sha256((self.out / n).read_bytes()).hexdigest()}  {n}\n' for n in names))

    def test_complete_output_passes(self):
        support.check(self.out)

    def test_old_delegate_without_readiness_cannot_ship_with_new_loader(self):
        (self.out / 'modules/sipa-dele.ko').write_bytes(b'vermagic=6.18.54 SMP\0')
        self.manifests()
        with self.assertRaisesRegex(ValueError, 'handshake readiness ABI'):
            support.check(self.out)

    def test_config_without_kvm_cannot_ship(self):
        self.config['KVM'] = 'n'
        self.write_config()
        self.manifests()
        with self.assertRaisesRegex(ValueError, 'KVM'):
            support.check(self.out)

    def test_incomplete_ebpf_or_tracing_cannot_ship(self):
        for feature in ('BPF_JIT', 'DEBUG_INFO_BTF', 'DEBUG_INFO_BTF_MODULES',
                        'PERF_EVENTS', 'KPROBE_EVENTS', 'FUNCTION_GRAPH_TRACER',
                        'BPF_UNPRIV_DEFAULT_OFF'):
            with self.subTest(feature=feature):
                self.config[feature] = 'n'
                self.write_config()
                self.manifests()
                with self.assertRaisesRegex(ValueError, feature):
                    support.check(self.out)
                self.config[feature] = 'y'

    def test_bpf_network_module_cannot_be_omitted(self):
        (self.out / 'modules/act_bpf.ko').unlink()
        self.manifests()
        with self.assertRaisesRegex(ValueError, 'act_bpf'):
            support.check(self.out)

    def test_btf_build_dependencies_and_no_early_debug_modules(self):
        self.assertIn('pahole', (TOP/'upstream/Dockerfile').read_text())
        self.assertIn('--strip-debug', (TOP/'upstream/build-modules.sh').read_text())
        self.assertIn('BTF missing from built module', (TOP/'upstream/build-modules.sh').read_text())
        self.assertIn('BTF missing from the linked kernel', (TOP/'upstream/build.sh').read_text())
        for script in ('build.sh', 'build-modules.sh'):
            btf_checks = [line for line in (TOP/'upstream'/script).read_text().splitlines()
                          if 'readelf' in line and '|' in line]
            self.assertTrue(btf_checks)
            for line in btf_checks:
                self.assertNotIn('grep -Eq', line)  # SIGPIPE under pipefail
                self.assertIn('>/dev/null', line)
        early = (TOP/'upstream/module-order.txt').read_text()
        for name in ('act_bpf', 'sch_netem', 'ifb', 'ipvtap', 'geneve'):
            self.assertNotIn(name, early)

    def test_old_builtin_cpufreq_cannot_silently_omit_voltage(self):
        self.config['ARM_SPRD_CPUFREQ_V2'] = 'y'
        self.write_config()
        self.manifests()
        with self.assertRaisesRegex(ValueError, 'boot voltage profiles'):
            support.check(self.out)

    def test_missing_builtin_index_rejected_before_any_packaging(self):
        (self.out / 'modules.builtin').unlink()
        with self.assertRaisesRegex(ValueError, 'modules.builtin missing'):
            support.check(self.out)

    def test_missing_required_module_even_if_manifest_is_regenerated(self):
        (self.out / 'modules/vhost_net.ko').unlink()
        self.manifests()
        with self.assertRaisesRegex(ValueError, 'vhost_net'):
            support.check(self.out)

    def test_missing_non_shortlisted_dependency(self):
        (self.out / 'modules/dependency.ko').unlink()
        self.manifests()
        with self.assertRaisesRegex(ValueError, 'dependency'):
            support.check(self.out)

    def test_changed_image_or_config_invalidates_old_modules(self):
        (self.out / 'Image').write_bytes(b'new build same release')
        # A kernel-only rebuild refreshes kernel.sha256, never modules.sha256.
        (self.out / 'kernel.sha256').write_text(''.join(
            f'{hashlib.sha256((self.out / n).read_bytes()).hexdigest()}  {n}\n'
            for n in ['Image', 'kernel.config']))
        with self.assertRaisesRegex(ValueError, 'modules.sha256'):
            support.check(self.out)

    def test_modified_or_extra_module_rejected(self):
        (self.out / 'modules/vhost_net.ko').write_bytes(b'old module')
        with self.assertRaisesRegex(ValueError, 'no longer matches'):
            support.check(self.out)
        self.manifests()
        (self.out / 'modules/stale.ko').write_bytes(b'stale')
        with self.assertRaisesRegex(ValueError, 'stale'):
            support.check(self.out)

    def test_hyphen_underscore_collision_rejected(self):
        (self.out / 'modules/vhost-net.ko').write_bytes(b'alias\0vermagic=6.18.54 SMP\0')
        self.manifests()
        with self.assertRaisesRegex(ValueError, 'collide'):
            support.check(self.out)

    def test_mixed_kernel_modules_rejected_even_with_fresh_hashes(self):
        (self.out / 'modules/vhost_net.ko').write_bytes(b'vermagic=7.2.8 SMP\0')
        self.manifests()
        with self.assertRaisesRegex(ValueError, 'vermagic'):
            support.check(self.out)

    def test_fragment_and_packaging_routes_keep_support(self):
        support.config_check(TOP / 'upstream/mu300-mainline.config')
        for path in ['upstream/make-bundle.sh', 'tools/build-openwrt-tf-magisk.sh',
                     'openwrt/build-rootfs.sh']:
            self.assertIn('check-container-support.py', (TOP / path).read_text())
        builder = (TOP / 'upstream/build-modules.sh').read_text()
        self.assertIn('INSTALL_MOD_STRIP=1', builder)
        self.assertIn('modules_install', builder)
        self.assertIn('modules.in-tree.names', builder)
        early = (TOP / 'upstream/module-order.txt').read_text()
        self.assertNotIn('vhost_net', early)
        self.assertNotIn('br_netfilter', early)

    def test_a_kernel_built_before_the_fragment_changed_cannot_ship(self):
        # 1.3.4 added the RA route options wifi-client and uplink-share rely on; packaging read only the fragment's
        # PR #228 part, and an output built before them passed (1.3.4 review)
        options = ('IPV6_ROUTER_PREF', 'IPV6_ROUTE_INFO')
        for key in options:
            del self.config[key]
        for extra, got in (('', 'unset'), ('# CONFIG_IPV6_ROUTER_PREF is not set\n', 'n')):
            with self.subTest(got=got):
                self.write_config(extra)
                self.manifests()
                with self.assertRaises(ValueError) as caught:
                    support.check(self.out)
                self.assertIn(f'CONFIG_IPV6_ROUTER_PREF want y got {got}', str(caught.exception))
                self.assertIn('CONFIG_IPV6_ROUTE_INFO want y got unset', str(caught.exception))
                self.assertIn('rebuild the kernel', str(caught.exception))
        for key in options:
            self.config[key] = 'y'
        self.write_config()
        self.manifests()
        support.check(self.out)

    def test_disabled_and_ignored_options_are_compared_as_the_build_compares_them(self):
        # =n stays off, as a module too
        for value in ('y', 'm'):
            with self.subTest(value=value):
                self.config['RANDOMIZE_BASE'] = value
                self.write_config()
                with self.assertRaisesRegex(ValueError, f'CONFIG_RANDOMIZE_BASE want n got {value}'):
                    support.config_check(self.out / 'kernel.config')
        del self.config['RANDOMIZE_BASE']
        self.write_config('# CONFIG_RANDOMIZE_BASE is not set\n')
        support.config_check(self.out / 'kernel.config')
        # config-ignored.txt: only a kernel without the symbol passes
        del self.config['PROC_SYSCTL']
        self.write_config()
        support.config_check(self.out / 'kernel.config')
        self.write_config('# CONFIG_PROC_SYSCTL is not set\n')
        with self.assertRaisesRegex(ValueError, 'CONFIG_PROC_SYSCTL want y got n'):
            support.config_check(self.out / 'kernel.config')
        # an option the fragment sets otherwise, anywhere in it
        self.config['PROC_SYSCTL'] = 'y'
        self.config['DMIID'] = 'y'
        self.config['SYSCTL'] = 'm'
        self.write_config()
        with self.assertRaises(ValueError) as caught:
            support.config_check(self.out / 'kernel.config')
        self.assertIn('CONFIG_SYSCTL want y got m, CONFIG_DMIID want n got y', str(caught.exception))

    def test_a_fragments_not_set_line_and_merge_order(self):
        wanted = AUDIT['fragment_settings']('CONFIG_A=y\n# CONFIG_B is not set\nCONFIG_C=m\n#CONFIG_D=y\n', 'CONFIG_C=y\n')
        self.assertEqual(wanted, {'CONFIG_A': 'y', 'CONFIG_B': 'n', 'CONFIG_C': 'y'})
        mismatches = AUDIT['fragment_mismatches']
        self.assertEqual(mismatches('CONFIG_A=y\n# CONFIG_B is not set\nCONFIG_C=y\n', wanted), [])
        self.assertEqual(mismatches('CONFIG_A=y\nCONFIG_C=y\n', wanted), [])
        self.assertEqual(mismatches('CONFIG_A=y\nCONFIG_B=m\nCONFIG_C=m\n', wanted),
                         ['CONFIG_B want n got m', 'CONFIG_C want y got m'])
        self.assertEqual(AUDIT['ignored_options']('# reason\nCONFIG_A\nCONFIG_B=y\n CONFIG_C\n'), {'CONFIG_A'})

    @unittest.skipUnless(shutil.which('bash') and shutil.which('grep'), 'bash and grep required')
    def test_packaging_and_build_sh_agree(self):
        # the packaging check and build.sh's own loop (as test_kernel_config_ignored runs it) on the same .config
        source = (TOP / 'upstream/build.sh').read_text(encoding='utf-8')
        loop = source[source.index('\nbad=\n') + 1:source.index('\n# on failure show the compiler')]
        fragment = (TOP / 'upstream/mu300-mainline.config').read_text(encoding='utf-8')
        whole = dict(re.findall(r'^(CONFIG_\w+)=(.*)$', fragment, re.M))

        def build_sh(config):
            with tempfile.TemporaryDirectory(prefix='mu300-config-agree-') as tmp:
                root = Path(tmp)
                (root / 'out').mkdir()
                (root / 'out/.config').write_text(config)
                shutil.copy(TOP / 'upstream/mu300-mainline.config', root / 'mu300-mainline.config')
                shutil.copy(TOP / 'upstream/config-ignored.txt', root / 'config-ignored.txt')
                script = 'set -eo pipefail\nPORT="$PWD"\nO="$PWD/out"\n' + loop
                return subprocess.run(['bash', '-c', script], cwd=root, capture_output=True, text=True).returncode == 0

        def packaging(config):
            try:
                AUDIT['fragment_check'](config, TOP / 'upstream/mu300-mainline.config', TOP / 'upstream/config-ignored.txt')
            except ValueError:
                return False
            return True

        def config(drop=(), **values):
            return ''.join(f'{k}={v}\n' for k, v in {**whole, **{'CONFIG_' + k: v for k, v in values.items()}}.items()
                           if k not in drop)
        cases = {'whole': (config(), True),
                 'without the RA route options': (config(drop=('CONFIG_IPV6_ROUTER_PREF', 'CONFIG_IPV6_ROUTE_INFO')), False),
                 'a kernel without PROC_SYSCTL': (config(drop=('CONFIG_PROC_SYSCTL',)), True),
                 'PROC_SYSCTL not set': (config(drop=('CONFIG_PROC_SYSCTL',)) + '# CONFIG_PROC_SYSCTL is not set\n', False),
                 'a disabled option enabled': (config(RANDOMIZE_BASE='y'), False),
                 'a module built in': (config(VIRTIO_NET='y'), False)}
        for case, (text, passes) in cases.items():
            with self.subTest(case):
                self.assertEqual((build_sh(text), packaging(text)), (passes, passes))

    def test_final_rootfs_requires_identical_modules_and_builtin_indexes(self):
        for name in ('modules.builtin', 'modules.builtin.modinfo'):
            (self.out / name).write_bytes(b'builtin metadata')
        archive = self.out / 'rootfs.tar.gz'
        paths = list((self.out / 'modules').glob('*.ko')) + [
            self.out / 'modules.builtin', self.out / 'modules.builtin.modinfo']
        def write_tar(skip=None, damage=None):
            with tarfile.open(archive, 'w:gz') as tar:
                for path in paths:
                    if path.name == skip:
                        continue
                    data = b'wrong' if path.name == damage else path.read_bytes()
                    info = tarfile.TarInfo('./lib/modules/6.18.54/' + path.name)
                    info.size = len(data)
                    tar.addfile(info, io.BytesIO(data))
        write_tar()
        support.check_rootfs(self.out, archive, '6.18.54')
        write_tar(skip='modules.builtin')
        with self.assertRaisesRegex(ValueError, 'missing'):
            support.check_rootfs(self.out, archive, '6.18.54')
        write_tar(damage='vhost_net.ko')
        with self.assertRaisesRegex(ValueError, 'differs'):
            support.check_rootfs(self.out, archive, '6.18.54')
