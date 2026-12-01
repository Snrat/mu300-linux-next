"""The boot codec keeps only what its callers use (phase F removed the differential-OTA parts).

Every top-level definition of installer/runtime/boot-codec/boot.py must be used: named by a caller
elsewhere in the repository (codec['name'], codec().name, boot.name, ...) or used by another kept
definition. And every unambiguous reference to a codec function elsewhere (codec['name'],
CODEC['name'], codec().name) must name one that still exists.
"""
import ast
import re
import subprocess
import unittest
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
CODEC = TOP / 'installer/runtime/boot-codec/boot.py'
RECEIVER = r'(?:codec|CODEC|boot|ota|module|runtime|scope|self\.codec)(?:\(\))?'


def definitions():
    tree = ast.parse(CODEC.read_text(encoding='utf-8'))
    found = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            found[node.name] = node
        elif isinstance(node, ast.Assign):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    found[target.id] = node
    return found


def sources():
    try:
        names = subprocess.check_output(['git', '-C', str(TOP), 'ls-files', '*.py', '*.sh'], text=True).split()
    except (OSError, subprocess.CalledProcessError):
        raise unittest.SkipTest('needs the Git checkout')
    for name in names:
        path = TOP / name
        # this file names the reference forms it looks for
        if path not in (CODEC, Path(__file__).resolve()) and path.is_file():
            yield name, path.read_text(encoding='utf-8', errors='replace')


class CodecScope(unittest.TestCase):
    def test_every_definition_is_used(self):
        defined = definitions()
        referenced = set()
        for _, text in sources():
            for name in defined:
                if re.search(RECEIVER + r"(?:\[['\"]%s['\"]\]|\.%s\b)" % (name, name), text):
                    referenced.add(name)
        used, stack = set(referenced), list(referenced)
        while stack:
            node = defined[stack.pop()]
            names = {n.id for n in ast.walk(node) if isinstance(n, ast.Name)}
            names |= {n.attr for n in ast.walk(node) if isinstance(n, ast.Attribute)}
            for name in names & set(defined):
                if name not in used:
                    used.add(name)
                    stack.append(name)
        self.assertEqual(sorted(set(defined) - used), [], 'boot codec definitions nobody uses')
        # the codec still covers its three users
        for name in ('generic_image', 'native_images', 'metadata', 'write', 'linux_slot'):
            self.assertIn(name, referenced)

    def test_references_name_existing_functions(self):
        defined = set(definitions())
        missing = []
        pattern = re.compile(r"\b(?:codec|CODEC)\[['\"](\w+)['\"]\]|\bcodec\(\)\.(\w+)")
        for name, text in sources():
            for match in pattern.finditer(text):
                wanted = match.group(1) or match.group(2)
                if wanted not in defined and not wanted.isupper():
                    missing.append(f'{name}: {wanted}')
        self.assertEqual(missing, [])

    def test_differential_ota_parts_are_gone(self):
        text = CODEC.read_text(encoding='utf-8')
        defined = definitions()
        for name in ('bind', 'Binder', 'HOOK', 'native_prepare', 'native_commit', 'native_restore',
                     'arm_next_linux', 'signature'):
            self.assertNotIn(name, defined)
        self.assertNotIn('unisoc-ota', text)
        self.assertNotIn('engine.py', text)


if __name__ == '__main__':
    unittest.main()
