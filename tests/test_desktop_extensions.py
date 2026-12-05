"""The desktop installer's --extension FILE: checks, the per-group choice, the plain copy into the image and the
neutral default (docs/EXTENSIONS.zh-CN.md requirement 3). No device is used; nothing extension-related runs on
Android beyond copying the selected files into the image."""
import contextlib
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

TOP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_mu300_ext import build, keygen, public_line  # noqa: E402  (the same synthetic packages the device tests use)


def load_installer():
    spec = importlib.util.spec_from_file_location('desktop_installer_ext', TOP / 'desktop/installer.py')
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


installer = load_installer()


def payload(root, platform=None, release='25.12.6', arch='aarch64_generic'):
    """A package root whose OpenWrt payload carries only the markers mu300-ext reads on the device."""
    files = {'etc/openwrt_release': "DISTRIB_ID='OpenWrt'\nDISTRIB_RELEASE='%s'\n" % release,
             'etc/apk/arch': arch + '\n', 'bin/busybox': 'B'}
    if platform is not None:
        files['etc/mu300/platform'] = platform + '\n'
    with tarfile.open(Path(root) / 'mu300-openwrt.tar.gz', 'w:gz') as tar:
        for name, text in files.items():
            data = text.encode()
            member = tarfile.TarInfo('./' + name)
            member.size = len(data)
            tar.addfile(member, io.BytesIO(data))
    return Path(root)


def names():
    """Every extension's id and display name (the recipes), and the upstream project names."""
    found = {'passwall', 'openclash'}
    for base in (TOP, TOP.parents[1] if TOP.parent.name == 'platforms' else TOP):
        for recipe in (base / 'openwrt/extensions').glob('*/recipe.json'):
            data = json.loads(recipe.read_text(encoding='utf-8'))
            found.update((data['id'].lower(), data['name'].lower()))
    return found


class Args:
    """The installer's arguments; the synthetic packages are unsigned, so --allow-unsigned-extension unless given."""
    def __init__(self, extension=(), **kw):
        self.extension = list(extension)
        self.allow_unsigned_extension = True
        self.__dict__.update(kw)


class Choice(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.dir = Path(self.td.name)
        self.root = payload(self.dir)

    def choose(self, files, answers):
        out = io.StringIO()
        with patch('builtins.input', side_effect=list(answers)) as asked, contextlib.redirect_stdout(out):
            chosen = installer.choose_extensions(Args(files), self.root)
        return chosen, out.getvalue(), [c.args[0] for c in asked.call_args_list]

    def test_no_extension_means_no_question_and_no_text(self):
        out = io.StringIO()
        with patch('builtins.input', side_effect=AssertionError('asked')), contextlib.redirect_stdout(out):
            self.assertEqual(installer.choose_extensions(Args(), self.root), [])
            self.assertEqual(installer.choose_extensions(object(), self.root), [])   # the GUI's arguments
        self.assertEqual(out.getvalue(), '')

    def test_one_extension_is_a_yes_no_question_defaulting_to_no(self):
        alpha = build(self.dir, 'alpha')
        for answer, selected in (('', False), ('no', False), ('n', False), ('yes', True), ('Y', True)):
            with self.subTest(answer=answer):
                chosen, out, prompts = self.choose([alpha], [answer])
                self.assertEqual([e.id for e, _ in chosen], ['alpha'] if selected else [])
                self.assertEqual(len(prompts), 1)
                self.assertIn('Alpha 1.0-1', prompts[0])
                self.assertIn('[no]', prompts[0])
                self.assertIn('Alpha 1.0-1: not signed, integrity checked only (--allow-unsigned-extension)', out)
        with self.assertRaisesRegex(ValueError, 'Answer yes or no'):
            self.choose([alpha], ['maybe'])

    def test_unsigned_needs_the_option_and_a_signature_must_verify(self):
        alpha = build(self.dir, 'alpha')
        with patch('builtins.input', side_effect=AssertionError('asked')), \
                self.assertRaisesRegex(Exception, 'is not signed, so its origin cannot be verified; only for a package '
                                                  'you built yourself, add --allow-unsigned-extension'):
            installer.choose_extensions(Args([alpha], allow_unsigned_extension=False), self.root)
        if not shutil.which('ssh-keygen'):
            self.skipTest('needs OpenSSH ssh-keygen')
        # the packaged layout with a test release key in fusion-signers
        support = self.dir / 'support'
        support.mkdir()
        for name in ('gpt.py', 'extension.py', 'fusion_signature.py'):
            shutil.copyfile(TOP / 'installer/backend' / name, support / name)
        key, other = keygen(self.dir / 'key'), keygen(self.dir / 'other')
        (support / 'fusion-signers').write_text('fusion-test namespaces="mu300-fusion-extension" %s\n' % public_line(key))
        signed = build(Path(tempfile.mkdtemp(dir=self.dir)), 'alpha', key=key)
        foreign = build(Path(tempfile.mkdtemp(dir=self.dir)), 'alpha', key=other)
        with patch.object(installer, '_gpt_path', support / 'gpt.py'):
            chosen, out, _ = self.choose_strict([signed], ['yes'])
            self.assertEqual([e.id for e, _ in chosen], ['alpha'])
            self.assertIn('Alpha 1.0-1: signed by / 签名者: fusion-test', out)
            with self.assertRaisesRegex(Exception, 'The extension signature is not valid: The signing key is not an '
                                                   'allowed Fusion release key'):
                self.choose_strict([foreign], ['yes'], allow_unsigned_extension=True)

    def choose_strict(self, files, answers, allow_unsigned_extension=False):
        out = io.StringIO()
        with patch('builtins.input', side_effect=list(answers)), contextlib.redirect_stdout(out):
            chosen = installer.choose_extensions(Args(files, allow_unsigned_extension=allow_unsigned_extension),
                                                 self.root)
        return chosen, out.getvalue(), None

    def test_two_of_a_group_are_none_a_or_b_defaulting_to_none(self):
        alpha, beta = build(self.dir, 'alpha'), build(self.dir, 'beta')
        for answer, expected in (('', []), ('0', []), ('1', ['alpha']), ('2', ['beta'])):
            with self.subTest(answer=answer):
                chosen, out, prompts = self.choose([alpha, beta], [answer])
                self.assertEqual([e.id for e, _ in chosen], expected)
                self.assertEqual(prompts, ['Choose / 选择 [0]: '])
                self.assertIn('0 None / 不安装', out)
                self.assertIn('1 Alpha 1.0-1', out)
                self.assertIn('2 Beta 1.0-1', out)
                self.assertIn('"proxy"', out)
        for bad in ('3', '-1', 'alpha'):
            with self.assertRaisesRegex(ValueError, 'Invalid choice'):
                self.choose([alpha, beta], [bad])

    def test_groups_are_asked_separately_and_ungrouped_ones_alone(self):
        files = [build(self.dir, 'alpha'), build(self.dir, 'gamma', group=None), build(self.dir, 'beta'),
                 build(self.dir, 'delta', group='dns')]
        chosen, out, prompts = self.choose(files, ['2', 'yes', 'yes'])
        self.assertEqual([e.id for e, _ in chosen], ['beta', 'gamma', 'delta'])
        self.assertEqual(len(prompts), 3)

    def test_imports_are_checked_against_the_payload(self):
        for platform, platforms, ok in ((None, ['ums9620'], True), ('u30pro', ['ums9632'], True),
                                        (None, ['ums9632'], False), ('u30pro', ['ums9620'], False)):
            with self.subTest(platform=platform, platforms=platforms):
                root = payload(Path(tempfile.mkdtemp(dir=self.dir)), platform)
                path = build(Path(tempfile.mkdtemp(dir=self.dir)), platforms=platforms)
                with patch('builtins.input', return_value='yes'), contextlib.redirect_stdout(io.StringIO()):
                    if ok:
                        self.assertEqual(len(installer.choose_extensions(Args([path]), root)), 1)
                    else:
                        with self.assertRaisesRegex(Exception, 'not this platform'):
                            installer.choose_extensions(Args([path]), root)
        self.assertEqual(installer.payload_target(payload(Path(tempfile.mkdtemp(dir=self.dir)), 'u30pro')),
                         ('25.12.6', 'aarch64_generic', 'ums9632'))
        self.assertEqual(installer.payload_target(self.root), ('25.12.6', 'aarch64_generic', 'ums9620'))
        with self.assertRaisesRegex(ValueError, 'Unknown platform marker'):
            installer.payload_target(payload(Path(tempfile.mkdtemp(dir=self.dir)), 'f50'))
        old = payload(Path(tempfile.mkdtemp(dir=self.dir)), release='24.10.4')
        with self.assertRaisesRegex(Exception, 'OpenWrt 25.12.6, but this package carries OpenWrt 24.10.4'):
            installer.choose_extensions(Args([build(self.dir, 'alpha')]), old)
        tampered = build(Path(tempfile.mkdtemp(dir=self.dir)), mutate=lambda m: m.append(('README', b'x')))
        with self.assertRaisesRegex(Exception, 'Unlisted file in the package: README'):
            installer.choose_extensions(Args([tampered]), self.root)
        twice = build(Path(tempfile.mkdtemp(dir=self.dir)), 'alpha', description='rebuilt')
        with self.assertRaisesRegex(Exception, 'imported more than once'):
            installer.choose_extensions(Args([build(self.dir, 'alpha'), twice]), self.root)


class Staging(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.dir = Path(self.td.name)
        self.root = payload(self.dir)

    def selected(self, *idents):
        files = [build(self.dir, i, group=None) for i in idents]
        with patch('builtins.input', return_value='yes'), contextlib.redirect_stdout(io.StringIO()):
            return installer.choose_extensions(Args(files), self.root)

    def test_payload_carries_the_unchanged_files_and_their_checksums(self):
        selected = self.selected('alpha', 'beta')
        android = object.__new__(installer.Android)
        android.bb = '/tmp/busybox'
        android.p = '/tmp/payload'
        android.args = Args(extensions=selected)
        pushed, put = {}, {}
        def keep(path, name):
            pushed[name] = Path(path).read_bytes() if name.startswith('extensions/') else b''
        with patch.object(android, 'push', side_effect=keep), \
             patch.object(android, 'put', side_effect=lambda data, name: put.__setitem__(name, data)), \
             patch.object(android, 'shell'), patch.object(android, 'run'):
            android.prepare_payload(self.root, tf=True)
        files = {n: d for n, d in pushed.items() if n.startswith('extensions/')}
        self.assertEqual(sorted(files), ['extensions/alpha-1.0-1.fusion-ext.zip', 'extensions/beta-1.0-1.fusion-ext.zip'])
        for ext, checksum in selected:
            self.assertEqual(files['extensions/%s-1.0-1.fusion-ext.zip' % ext.id], Path(ext.path).read_bytes())
        self.assertEqual(put['extensions.sha256'], ''.join('%s  %s-1.0-1.fusion-ext.zip\n' % (c, e.id) for e, c in selected))
        # no selection: nothing about extensions reaches the device
        android.args = Args()
        pushed.clear(); put.clear()
        with patch.object(android, 'push', side_effect=lambda path, name: pushed.__setitem__(name, b'')), \
             patch.object(android, 'put', side_effect=lambda data, name: put.__setitem__(name, data)), \
             patch.object(android, 'shell'), patch.object(android, 'run'):
            android.prepare_payload(self.root, tf=True)
        self.assertFalse([n for n in list(pushed) + list(put) if 'extension' in n])
        # the preparation stage of a reset installation carries no rootfs, so no extensions either
        android.args = Args(extensions=selected)
        pushed.clear()
        with patch.object(android, 'push', side_effect=lambda path, name: pushed.__setitem__(name, b'')), \
             patch.object(android, 'put'), patch.object(android, 'shell'), patch.object(android, 'run'):
            android.prepare_payload(self.root, with_rootfs=False)
        self.assertFalse([n for n in pushed if 'extension' in n])

    def test_a_file_changed_after_import_is_refused(self):
        selected = self.selected('alpha')
        Path(selected[0][0].path).write_bytes(b'replaced')
        with self.assertRaisesRegex(ValueError, 'changed after it was imported'):
            installer.staged_extensions(selected)

    def test_records_and_resume(self):
        selected = self.selected('alpha')
        rows = installer.extension_records(selected)
        ext, checksum = selected[0]
        self.assertEqual(rows, [{'id': 'alpha', 'version': '1.0-1', 'manifest_sha256': ext.manifest_sha256,
                                 'file': str(ext.path), 'sha256': checksum}])
        json.dumps(rows)
        self.assertEqual(installer.resume_extensions(Args(extensions=[]), None), [])
        again = installer.resume_extensions(Args(extensions=[]), rows)
        self.assertEqual([(e.id, e.manifest_sha256) for e, _ in again], [('alpha', ext.manifest_sha256)])
        self.assertEqual(installer.resume_extensions(Args(['x'], extensions=selected), rows), selected)
        other = build(Path(tempfile.mkdtemp(dir=self.dir)), 'alpha', group=None, description='rebuilt')
        with patch('builtins.input', return_value='yes'), contextlib.redirect_stdout(io.StringIO()):
            rebuilt = installer.choose_extensions(Args([other]), self.root)
        with self.assertRaisesRegex(ValueError, 'differ from those chosen'):
            installer.resume_extensions(Args([other], extensions=rebuilt), rows)
        os.unlink(ext.path)
        with self.assertRaisesRegex(ValueError, 'give them again with --extension FILE'):
            installer.resume_extensions(Args(extensions=[]), rows)

    def shell(self):
        for candidate in ('sh', 'bash'):
            found = shutil.which(candidate)
            if found and shutil.which('sha256sum'):
                return found
        self.skipTest('needs sh and sha256sum')

    def payload_dir(self, selected):
        p = self.dir / 'p'
        (p / 'extensions').mkdir(parents=True)
        rows = installer.staged_extensions(selected)
        for path, name, _ in rows:
            shutil.copyfile(path, p / 'extensions' / name)
        (p / 'extensions.sha256').write_text(''.join('%s  %s\n' % (c, n) for _, n, c in rows), newline='\n')
        return p

    def test_image_assembly_copies_the_files_and_checks_them(self):
        sh = self.shell()
        text = (TOP / 'desktop/android-image.sh').read_text(encoding='utf-8')
        start = text.index('# Extension packages the user selected')
        block = text[start:text.index('\nfi\n', start) + 4]
        self.assertNotRegex(block, r'\b(unzip|apk|tar)\b')
        selected = self.selected('alpha', 'beta')
        p = self.payload_dir(selected)
        for mode in ('image', 'tf'):
            with self.subTest(mode=mode):
                r = self.dir / ('root-' + mode)
                (r / 'etc/mu300').mkdir(parents=True)
                if mode == 'image':
                    script = 'set -eu\nP=%s\nR=%s\n%s' % (p.as_posix(), r.as_posix(), block)
                else:
                    (p / 'desktop-settings.env').write_text("SSID=''\nWIFI_KEY=''\nAPN=''\n", newline='\n')
                    script = 'set -eu\nP=%s\n. %s\ndesktop_configure %s\n' % (
                        p.as_posix(), (TOP / 'desktop/configure.sh').as_posix(), r.as_posix())
                result = subprocess.run([sh, '-c', script], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                pending = r / 'etc/mu300/extensions/pending'
                self.assertEqual(sorted(x.name for x in pending.iterdir()),
                                 ['alpha-1.0-1.fusion-ext.zip', 'beta-1.0-1.fusion-ext.zip'])
                for ext, _ in selected:
                    self.assertEqual((pending / ('%s-1.0-1.fusion-ext.zip' % ext.id)).read_bytes(), Path(ext.path).read_bytes())
        (p / 'extensions/alpha-1.0-1.fusion-ext.zip').write_bytes(b'corrupted upload')
        r = self.dir / 'root-bad'
        (r / 'etc/mu300').mkdir(parents=True)
        result = subprocess.run([sh, '-c', 'set -eu\nP=%s\nR=%s\n%s' % (p.as_posix(), r.as_posix(), block)],
                                capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)


class Command(unittest.TestCase):
    def run_main(self, argv, answers=('',)):
        out = io.StringIO()
        with tempfile.TemporaryDirectory() as t, \
             patch.object(installer, 'package_root', return_value=payload(t)), \
             patch.object(installer, 'verify', return_value={'kernel': '7.2'}), \
             patch('builtins.input', side_effect=list(answers)), \
             patch.object(installer, 'install', return_value=installer.Outcome('checked', 'test')) as install, \
             patch.object(installer, 'update', return_value=installer.Outcome('checked', 'test')), \
             contextlib.redirect_stdout(out):
            extensions = [build(Path(t), name) for name in self.build_names]
            installer.main([a if a != '{ext}' else str(extensions.pop(0)) for a in argv])
        return install.call_args.args[0] if install.called else None, out.getvalue()

    build_names = ()

    def test_option_is_repeatable_and_reaches_the_installation(self):
        self.build_names = ('alpha', 'beta')
        args, out = self.run_main(['--part', '--extension', '{ext}', '--extension', '{ext}',
                                   '--allow-unsigned-extension'], answers=['2'])
        self.assertEqual(len(args.extension), 2)
        self.assertEqual([e.id for e, _ in args.extensions], ['beta'])
        self.assertIn('Beta 1.0-1', out)

    def test_without_the_option_nothing_extension_related_is_asked_or_printed(self):
        self.build_names = ()
        for argv in (['--part'], ['--tf'], []):
            with self.subTest(argv=argv):
                args, out = self.run_main(argv, answers=['1'])
                self.assertEqual(args.extensions, [])
                self.assertNotRegex(out, re.compile('xtension|扩展', re.I))

    def test_only_for_installations(self):
        self.build_names = ('alpha',)
        for flag in ('--update', '--boot-openwrt', '--check', '--check-boot', '--probe'):
            with self.subTest(flag=flag), self.assertRaisesRegex(ValueError, 'new installation or a reinstall only'):
                self.run_main([flag, '--extension', '{ext}'])
        with self.assertRaisesRegex(ValueError, 'new installation or a reinstall only'):
            self.run_main(['--extension', '{ext}'], answers=['6'])   # Update, from the menu


class Neutral(unittest.TestCase):
    """Requirement 3: without an imported package no extension's name appears in the installer's interface, help,
    prompts, logs or translations; the only trace is the neutral import option."""
    SUFFIXES = {'.py', '.sh', '.ps1', '.cmd', '.ts', '.tsx', '.js', '.jsx', '.json', '.html', '.css', '.rs', '.kt',
                '.kts', '.java', '.xml', '.tsv', '.toml', '.txt', '.properties', '.md'}
    SKIP = {'tests', 'docs', 'node_modules', 'target', 'dist', '.git'}

    def sources(self):
        installer_dir = (TOP / 'installer').resolve()
        roots = [installer_dir / n for n in ('ui', 'backend')]
        roots += [TOP / 'desktop', TOP / 'i18n']
        files = [p for p in installer_dir.glob('*.py')]
        files += [TOP / n for n in ('install.sh', 'install.ps1', 'install.cmd', 'uninstall.sh', 'uninstall.ps1',
                                    'uninstall.cmd')]
        for base in roots:
            if base.is_dir():
                files += [p for p in base.rglob('*') if p.is_file() and p.suffix in self.SUFFIXES and
                          not self.SKIP & set(p.relative_to(base).parts)]
        return [p for p in files if p.is_file() and p.name not in ('README.md', 'AGENTS.md', 'GUIDE.md')]

    def test_no_extension_name_in_the_installer_sources_or_translations(self):
        if not (TOP / 'installer').is_dir():
            self.skipTest('installer/ is a symbolic link this checkout did not create')
        words = names()
        self.assertTrue({'passwall2', 'openclash'} <= words or {'passwall', 'openclash'} <= words)
        found = []
        sources = self.sources()
        self.assertGreater(len(sources), 50)
        for path in sources:
            text = path.read_bytes().decode('utf-8', 'replace').lower()
            found += ['%s: %s' % (path.relative_to(TOP), w) for w in sorted(words) if w in text]
        self.assertEqual(found, [])

    def test_help_has_only_the_neutral_import_option(self):
        out = io.StringIO()
        with contextlib.redirect_stdout(out), self.assertRaises(SystemExit):
            installer.main(['--help'])
        text = out.getvalue()
        self.assertIn('--extension FILE', text)
        self.assertIn('import an extension package (.fusion-ext.zip)', text)
        self.assertIn('also accept unsigned extension packages', text)
        # [--extension FILE] and [--allow-unsigned-extension] in the usage line, then each option and its help:
        # nothing else
        self.assertEqual(len(re.findall('extension', text, re.I)), 6)
        for word in names():
            self.assertNotIn(word, text.lower())

    def test_packaged_installer_finds_the_validator_beside_itself(self):
        # since G6f the products no longer carry the Python installer or its validator copies; the layout
        # below is the one it still finds them in when run from a package folder of its own
        text = (TOP / 'desktop/package.py').read_text(encoding='utf-8')
        for name in ('extension.py', 'fusion_signature.py', 'fusion-signers'):
            self.assertNotIn("'installer/backend/%s', dest" % name, text)
        with tempfile.TemporaryDirectory(prefix='installer package ') as temp:
            root = Path(temp)
            support = root / 'desktop'
            support.mkdir()
            for name in ('gpt.py', 'storage.py', 'extension.py', 'fusion_signature.py', 'fusion-signers'):
                shutil.copyfile(TOP / 'installer/backend' / name, support / name)
            shutil.copyfile(TOP / 'desktop/installer.py', root / 'OpenWrt-Installer.py')
            script = ('import importlib.util,sys\nfrom pathlib import Path\n'
                      "spec=importlib.util.spec_from_file_location('entry',sys.argv[1])\n"
                      'm=importlib.util.module_from_spec(spec);spec.loader.exec_module(m)\n'
                      "lib=m.extension_library()\nassert Path(lib.__file__).resolve()==Path(sys.argv[2]).resolve()\n"
                      "assert lib.SUFFIX=='.fusion-ext.zip'\n"
                      "ext=type('E',(),{'signature':None})()\n"
                      "assert m.extension_origin(lib,ext,True) is None\nprint('ok')\n")
            r = subprocess.run([sys.executable, '-I', '-c', script, str(root / 'OpenWrt-Installer.py'),
                                str(support / 'extension.py')], capture_output=True, text=True)
            self.assertEqual(r.stdout.strip(), 'ok', r.stderr)

    def test_one_desktop_serves_both_platforms(self):
        # The extension code above is the only copy: the UMS9632 packages assemble the
        # shared desktop/ (platform='u30pro' adds the boot codec and its native boot marker).
        pro = TOP / 'platforms/ums9632'
        if not pro.is_dir():
            self.skipTest('the repository tree checks the platform packaging')
        self.assertEqual(sorted(p.name for p in (pro / 'desktop').iterdir() if p.name != '__pycache__'), ['native_u30pro.py'])
        package = (pro / 'tools/u30pro-package.py').read_text(encoding='utf-8')
        self.assertIn("runpy.run_path(str(REPO/'desktop/package.py'))['assemble'](", package)
        self.assertIn("platform='u30pro')", package)


if __name__ == '__main__':
    unittest.main()
