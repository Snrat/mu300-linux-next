"""One test entry covers the shared tests and every platform's tests, locally and in CI."""
import runpy
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
RUN = runpy.run_path(str(TOP / 'tools/run-tests.py'))


class Suites(unittest.TestCase):
    def test_every_test_directory_is_a_suite(self):
        expected = {TOP / 'tests'} | {p for p in (TOP / 'platforms').glob('*/tests') if p.is_dir()}
        self.assertEqual(set(RUN['SUITES'].values()), expected)

    def test_ci_runs_the_platform_suite(self):
        workflow = (TOP / '.github/workflows/tests.yml').read_text(encoding='utf-8')
        self.assertIn('python3 tools/run-tests.py --only ums9632', workflow)
        self.assertFalse((TOP / 'platforms/ums9632/.github').exists(), 'GitHub never runs a nested workflow')


if __name__ == '__main__':
    unittest.main()
