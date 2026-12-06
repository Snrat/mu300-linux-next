#!/usr/bin/env python3
"""Rewrite the frozen layer 1 baselines (baselines/) for a change of the synthetic bundle's bytes.

G5 retired the Python reference, so layer 1 can no longer be recorded again. A change to a file the bundle
carries (a device script such as desktop/boot/mu300-gpt) still changes the hashes layer 1 holds: the model
packages' names, their manifest, an uploaded file's SHA-256. Those, and only those, are rewritten here:

    cp -r installer/conformance/baselines /tmp/before-ref
    python3 installer/conformance/rehash.py --replace OLD=>NEW ...
    python3 installer/conformance/golden_diff.py /tmp/before-ref installer/conformance/baselines --replace OLD=>NEW ...
    python3 installer/conformance/run.py ...                 # the Go engine now matches layer 1 again

Each --replace is literal text, a hash or a JSON fragment holding one (no regular expression), as the
change's evidence gives it. Every line of every file under DIR gets every substitution, in order. A
substitution that matches nothing fails the run: it names a hash that is not where the change says it is.
Layer 2 is re-recorded by run.py --record-go and checked with the same substitutions (golden_diff.py).
"""
import argparse
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('--replace', action='append', required=True, metavar='OLD=>NEW')
    parser.add_argument('--dir', type=Path, default=HERE / 'baselines')
    args = parser.parse_args(argv)
    pairs = []
    for spec in args.replace:
        old, sep, new = spec.partition('=>')
        if not sep or not old or old == new:
            parser.error(f'--replace needs OLD=>NEW with two different texts, not {spec!r}')
        pairs.append((old, new))
    counts = [0] * len(pairs)
    changed = 0
    for path in sorted(args.dir.glob('*.ndjson')):
        text = path.read_text(encoding='utf-8')
        new_text = text
        for i, (old, new) in enumerate(pairs):
            counts[i] += new_text.count(old)
            new_text = new_text.replace(old, new)
        if new_text != text:
            path.write_text(new_text, encoding='utf-8', newline='\n')
            changed += 1
    for (old, new), count in zip(pairs, counts):
        print(f'{count:6} x {old[:40]} => {new[:40]}')
    print(f'{changed} baselines rewritten')
    unused = [old for (old, _), count in zip(pairs, counts) if count == 0]
    if unused:
        print('these substitutions matched nothing: ' + ', '.join(unused), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
