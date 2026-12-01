"""One test entry covers the shared tests and every platform's tests, locally and in CI."""
import os
import runpy
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from helpers import missing, requires, skip_missing

TOP = Path(__file__).resolve().parents[1]
RUN = runpy.run_path(str(TOP / 'tools/run-tests.py'))
WORKFLOW = TOP / '.github/workflows/tests.yml'


class Suites(unittest.TestCase):
    def test_every_test_directory_is_a_suite(self):
        expected = {TOP / 'tests'} | {p for p in (TOP / 'platforms').glob('*/tests') if p.is_dir()}
        self.assertEqual(set(RUN['SUITES'].values()), expected)

    def test_ci_runs_the_platform_suite(self):
        workflow = WORKFLOW.read_text(encoding='utf-8')
        self.assertIn('python3 tools/run-tests.py --only ums9632', workflow)
        self.assertFalse((TOP / 'platforms/ums9632/.github').exists(), 'GitHub never runs a nested workflow')

    def test_ci_runs_the_tests_that_need_root_as_root(self):
        workflow = WORKFLOW.read_text(encoding='utf-8')
        self.assertRegex(workflow, r'sudo env .*\s+python3 tools/run-tests.py --root')
        # sudo -E is ignored by Ubuntu 26.04's sudo: the ubus tests need their environment passed by name.
        for name in ('PATH', 'MU300_TEST_UBUSD', 'MU300_TEST_UBUS'):
            self.assertIn(f'"{name}=${name}"', workflow)

    def test_ci_builds_the_ucode_the_tests_run(self):
        workflow = WORKFLOW.read_text(encoding='utf-8')
        self.assertIn('tools/build-test-ucode.sh', workflow)
        self.assertIn('MU300_TEST_UBUSD', workflow)

    def test_ci_locks_with_gnu_mkdir(self):
        self.assertIn('coreutils-from-gnu coreutils-from-uutils-', WORKFLOW.read_text(encoding='utf-8'))

    def test_root_pass_runs_only_the_tests_marked_root(self):
        with tempfile.TemporaryDirectory() as directory:
            (Path(directory) / 'test_marked.py').write_text(
                'import unittest\n'
                'class Root(unittest.TestCase):\n'
                '    mu300_needs = ("root",)\n'
                '    def test_a(self): pass\n'
                'class Plain(unittest.TestCase):\n'
                '    def test_b(self): pass\n'
                '    def test_c(self): pass\n'
                'Plain.test_c.mu300_needs = ("root", "ucode")\n')
            result = subprocess.run([sys.executable, '-c', RUN['ROOT_ONLY'], '-v'], cwd=directory,
                                    capture_output=True, text=True, timeout=60,
                                    env=dict(os.environ, PYTHONDONTWRITEBYTECODE='1'))
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('2 tests need UID 0', result.stdout)
        self.assertIn('test_a', result.stderr)
        self.assertIn('test_c', result.stderr)
        self.assertNotIn('test_b', result.stderr)

    @unittest.skipIf(hasattr(os, 'geteuid') and os.geteuid() == 0, 'checks the refusal of a user other than root')
    def test_root_pass_refuses_a_user_other_than_root(self):
        result = subprocess.run([sys.executable, str(TOP / 'tools/run-tests.py'), '--root'],
                                capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 2)
        self.assertIn('run it as root', result.stderr)


class Host(unittest.TestCase):
    @requires('sh', 'mkdir', why='the race runs in a shell')
    def test_mkdir_admits_one_of_two_concurrent_callers(self):
        # The device scripts take locks with mkdir (BusyBox's on the device). Ubuntu 26.04's uutils mkdir 0.10 let
        # both of two concurrent callers succeed; CI installs GNU coreutils instead.
        race = '''i=0; both=0
while [ $i -lt 100 ]; do
  d=$1/lock.$i
  ( mkdir "$d" 2>/dev/null && echo a ) > "$1/a" & ( mkdir "$d" 2>/dev/null && echo b ) > "$1/b" & wait
  [ -s "$1/a" ] && [ -s "$1/b" ] && both=$((both + 1))
  i=$((i + 1))
done
echo "$both"'''
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(['sh', '-c', race, 'sh', directory], capture_output=True, text=True, timeout=120)
        self.assertEqual(result.returncode, 0, result.stderr)
        version = (subprocess.run(['mkdir', '--version'], capture_output=True, text=True).stdout.splitlines() or [''])[0]
        self.assertEqual(result.stdout.strip(), '0', f'{shutil.which("mkdir")} ({version or "no --version"}) let '
                         'two concurrent mkdir of one directory both succeed; the device scripts lock with mkdir')


class Requires(unittest.TestCase):
    def test_missing_names_each_absent_dependency(self):
        here = sys.executable
        self.assertEqual(missing(here, 'python:unittest'), [])
        absent = 'mu300-no-such-command'
        self.assertEqual(missing(absent, '/mu300/no/such/path', 'python:mu300_no_such_module'),
                         [absent, '/mu300/no/such/path', 'python:mu300_no_such_module'])
        root = hasattr(os, 'geteuid') and os.geteuid() == 0
        self.assertEqual(missing('root'), [] if root else ['UID 0'])
        self.assertEqual(missing('linux'), [] if sys.platform.startswith('linux') else ['a Linux host'])

    def test_requires_skips_with_the_missing_names_and_keeps_the_needs(self):
        class Case(unittest.TestCase):
            @requires('mu300-no-such-command', 'python:unittest', why='an example')
            def test_absent(self):
                pass

            @requires('python:unittest')
            def test_present(self):
                pass

        self.assertEqual(Case.test_absent.mu300_needs, ('mu300-no-such-command', 'python:unittest'))
        self.assertEqual(Case.test_absent.__unittest_skip_why__, 'needs mu300-no-such-command: an example')
        self.assertFalse(getattr(Case.test_present, '__unittest_skip__', False))
        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(Case).run(result)
        self.assertEqual([(test.id().rsplit('.', 1)[1], why) for test, why in result.skipped],
                         [('test_absent', 'needs mu300-no-such-command: an example')])
        self.assertEqual(result.testsRun, 2)

    def test_requires_keeps_what_a_base_class_or_an_outer_mark_needs(self):
        @requires('python:unittest')
        class Base(unittest.TestCase):
            pass

        @requires(sys.executable)
        class Sub(Base):
            @requires('python:os')
            @requires('python:sys')
            def test_a(self):
                pass

        self.assertEqual(Sub.mu300_needs, (sys.executable, 'python:unittest'))
        self.assertEqual(Base.mu300_needs, ('python:unittest',))
        self.assertEqual(Sub.test_a.mu300_needs, ('python:os', 'python:sys'))

    def test_skip_missing_skips_a_running_test_with_the_same_reason(self):
        class Case(unittest.TestCase):
            def test_helper(self):
                skip_missing(self, 'python:unittest')
                skip_missing(self, '/mu300/no/such/path', why='an example')
                self.fail('not skipped')

        result = unittest.TestResult()
        Case('test_helper').run(result)
        self.assertEqual([why for _, why in result.skipped], ['needs /mu300/no/such/path: an example'])


if __name__ == '__main__':
    unittest.main()
