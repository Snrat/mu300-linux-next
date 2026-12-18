#!/usr/bin/env python3
"""PR #228: verify the shipped Image's own config and full module inventory."""
import argparse
import gzip
from pathlib import Path
import re


def embedded_config(image):
    data = Path(image).read_bytes()
    start = data.find(b'IKCFG_ST')
    end = data.find(b'IKCFG_ED', start + 8) if start >= 0 else -1
    if end < 0:
        raise ValueError('Image has no embedded kernel config')
    try:
        return gzip.decompress(data[start + 8:end]).decode('utf-8')
    except (OSError, EOFError, UnicodeError) as exc:
        raise ValueError('Image has invalid embedded kernel config') from exc


def settings(text):
    return dict(re.findall(r'^(CONFIG_\w+)=(.*)$', text, re.M))


SETTING = re.compile(r'^(CONFIG_\w+)=(.*)$|^# (CONFIG_\w+) is not set$', re.M)


def fragment_settings(*texts):
    """What config fragments set, merged as merge_config.sh merges them (a later setting of an option wins); a
    '# CONFIG_X is not set' line sets X to n."""
    wanted = {}
    for text in texts:
        for key, value, unset in SETTING.findall(text):
            wanted[unset or key] = 'n' if unset else value
    return wanted


def ignored_options(text):
    """The options a config-ignored.txt lists (whole lines, CONFIG_ name)."""
    return {line for line in text.splitlines() if re.fullmatch(r'CONFIG_\w+', line)}


def fragment_mismatches(config_text, wanted, ignored=frozenset()):
    """How a kernel's .config differs from WANTED (fragment_settings), compared the way build.sh compares the
    fragment with the .config it configured: every option as set; n (=n or '# ... is not set') holds while the option
    is not enabled; an option of IGNORED (config-ignored.txt) passes only when the kernel has no such symbol at all."""
    config, known = {}, set()
    for key, value, unset in SETTING.findall(config_text):
        known.add(unset or key)
        if key:
            config[key] = value
    bad = []
    for key, want in wanted.items():
        got = config.get(key, 'n' if key in known else 'unset')
        if want == 'n':
            if got not in ('n', 'unset'):
                bad.append(f'{key} want n got {got}')
        elif got != want and not (key in ignored and key not in known):
            bad.append(f'{key} want {want} got {got}')
    return bad


def fragment_check(config_text, fragment, ignored=None, name='kernel.config'):
    """The delivered kernel's own config against its whole FRAGMENT (and the config-ignored.txt IGNORED), when it is
    packaged: build.sh compares them only when it configures a kernel, and an output built before the fragment
    changed was packaged as it was (1.3.4: a kernel without the RA route options wifi-client relies on)."""
    text = Path(fragment).read_text(encoding='utf-8')
    skip = ignored_options(Path(ignored).read_text(encoding='utf-8')) if ignored else frozenset()
    bad = fragment_mismatches(config_text, fragment_settings(text), skip)
    if bad:
        raise ValueError(f'{name} differs from {Path(fragment).name} (built before it changed?): ' + ', '.join(bad)
                         + '; rebuild the kernel')


def audit(out, config_name='kernel.config'):
    out = Path(out)
    config = embedded_config(out / 'Image')
    if settings(config) != settings((out / config_name).read_text()):
        raise ValueError('Image embedded configuration differs from ' + config_name)
    expected = (out / 'modules.in-tree').read_text().splitlines()
    if not expected or len({name.replace('-', '_') for name in expected}) != len(expected):
        raise ValueError('Empty or duplicate in-tree module inventory')
    for name in expected:
        if not re.fullmatch(r'[A-Za-z0-9_-]+\.ko', name):
            raise ValueError('Invalid module inventory name: ' + name)
        if not (out / 'modules' / name).is_file():
            raise ValueError('Missing in-tree module: ' + name)
    return config


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path)
    parser.add_argument('--config-name', default='kernel.config')
    args = parser.parse_args()
    audit(args.output, args.config_name)
    print('Image embedded config and complete in-tree module inventory verified')
