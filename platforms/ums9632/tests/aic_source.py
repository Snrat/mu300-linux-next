"""Cuts functions and types out of the AIC8800 driver for the host fixtures. AIC_TEST_SOURCE: the aic8800 directory of
another tree, to see that a test fails on the driver as it was."""
import os
import re
import subprocess
from pathlib import Path

TOP = Path(__file__).resolve().parents[1]
BASE = Path(os.environ.get('AIC_TEST_SOURCE', TOP / 'devices/u30pro/native/kernel/ums9632/overlay/drivers/unisoc_platform/aic8800'))
FIXTURES = TOP / 'tests/fixtures'


def read(name):
    return (BASE / name).read_text()


def between(text, start, stop):
    at = text.index(start)
    return text[at:text.index(stop, at + len(start))]


def body(text, at):
    """from `at` to the closing brace in the first column: braces of the branches for other kernels need not match"""
    return text[at:text.index('\n}', at) + 2]


def function(text, name, optional=False):
    match = re.search(r'(?m)^(?:static |inline |struct |unsigned )*[\w]+ \**' + name + r'\([^;{]*\)\s*\{', text)
    if not match:
        if optional:
            return ''
        raise AssertionError('not in the driver: ' + name)
    return body(text, match.start()) + '\n'


def struct(text, name):
    return body(text, re.search(r'(?m)^struct ' + name + r' \{', text).start()) + ';\n'


def build(folder, name, code, *flags):
    folder = Path(folder)
    source = folder / (name + '.c')
    source.write_text(code)
    result = subprocess.run(['cc', '-std=gnu11', '-g', '-O1', '-Wall', '-Werror', '-Wno-unused-function', '-Wno-unused-variable', '-Wno-unused-but-set-variable',
                             '-Wno-misleading-indentation', '-fsanitize=address,undefined', '-fno-sanitize-recover=all', '-fno-sanitize=alignment',
                             '-fno-omit-frame-pointer', '-fno-strict-aliasing', '-I', str(FIXTURES), *flags, str(source), '-o', str(folder / name)], capture_output=True, text=True)
    if result.returncode:
        raise AssertionError(result.stderr[:6000])
    return folder / name


def run(program, *args):
    try:
        result = subprocess.run([str(program), *args], capture_output=True, text=True, timeout=20, env={**os.environ, 'ASAN_OPTIONS': 'detect_leaks=0'})
    except subprocess.TimeoutExpired:
        return 'does not end'
    return '' if not result.returncode else (result.stdout + result.stderr)[:3000] or f'exit {result.returncode}'
