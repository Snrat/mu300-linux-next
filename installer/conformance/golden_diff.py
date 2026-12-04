#!/usr/bin/env python3
"""Check that re-recorded Go baselines (layer 2) changed only where a step says they may.

    cp -r installer/conformance/baselines-go /tmp/before
    python3 installer/conformance/run.py --record-go ...
    python3 installer/conformance/golden_diff.py /tmp/before installer/conformance/baselines-go \\
        --allow 'path:record:record\\.version' --rename legacy_phase=phase ...

Every difference between the old and the new files must be allowed:

  --allow kind:K           observations of kind K may change, appear or disappear
  --allow added:K          observations of kind K may appear
  --allow removed:K        observations of kind K may disappear
  --allow added-match:RE   observations whose line RE finds may appear
  --allow removed-match:RE observations whose line RE finds may disappear
  --allow path:K:REGEX     in observations of kind K, the values at the JSON paths REGEX matches in full
                           (as compare.paths writes them, e.g. record.plan.target or data.result[0].id)
                           may change, appear or disappear
  --allow in:NAMES:SPEC    SPEC (any of the above) only in the scenarios NAMES (comma-separated), e.g.
                           in:plan-size-zero,plan-size-text:removed:shell
  --rename OLD=NEW         a key renamed at every depth: applied to the old observations first, so the value
                           must stay the same
  --replace REGEX=>TEXT    a substitution applied to the old lines first (a message reworded)

Anything else is printed and makes the check fail. A scenario that only the new folder has is reported
and allowed; one that disappeared fails unless --allow removed-scenario is given.
"""
import argparse
import difflib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import compare  # noqa: E402


class Rules:
    def __init__(self, allow=(), rename=(), replace=()):
        self.kinds, self.added, self.removed, self.paths = set(), set(), set(), []
        self.added_match, self.removed_match = [], []
        self.removed_scenario = False
        for spec in allow:
            if spec == 'removed-scenario':
                self.removed_scenario = True
            elif spec.startswith('kind:'):
                self.kinds.add(spec[5:])
            elif spec.startswith('added-match:'):
                self.added_match.append(re.compile(spec[len('added-match:'):]))
            elif spec.startswith('removed-match:'):
                self.removed_match.append(re.compile(spec[len('removed-match:'):]))
            elif spec.startswith('added:'):
                self.added.add(spec[6:])
            elif spec.startswith('removed:'):
                self.removed.add(spec[8:])
            elif spec.startswith('path:') and spec.count(':') >= 2:
                _, kind, pattern = spec.split(':', 2)
                self.paths.append((kind, re.compile(pattern)))
            else:
                raise ValueError(f'unknown --allow {spec!r}')
        self.renames = []
        for spec in rename:
            old, sep, new = spec.partition('=')
            if not sep or not old or not new:
                raise ValueError(f'--rename needs OLD=NEW, not {spec!r}')
            self.renames.append((old, new))
        self.replaces = []
        for spec in replace:
            pattern, sep, text = spec.partition('=>')
            if not sep:
                raise ValueError(f'--replace needs REGEX=>TEXT, not {spec!r}')
            self.replaces.append((re.compile(pattern), text))

    def renamed(self, value):
        if isinstance(value, dict):
            out = {}
            for key, item in value.items():
                for old, new in self.renames:
                    if key == old:
                        key = new
                out[key] = self.renamed(item)
            return out
        if isinstance(value, list):
            return [self.renamed(item) for item in value]
        return value

    def prepared(self, line):
        """An old line as the step expects it now: substitutions, then renames."""
        for pattern, text in self.replaces:
            line = pattern.sub(text, line)
        if self.renames:
            line = compare.dumps(self.renamed(json.loads(line)))
        return line

    def may_remove(self, line):
        return kind_of(line) in self.kinds | self.removed or any(p.search(line) for p in self.removed_match)

    def may_add(self, line):
        return kind_of(line) in self.kinds | self.added or any(p.search(line) for p in self.added_match)

    def change_allowed(self, kind, path):
        return kind in self.kinds or any(k == kind and p.fullmatch(path) for k, p in self.paths)


def kind_of(line):
    try:
        return json.loads(line).get('kind')
    except ValueError:
        return None


def check(name, old, new, rules):
    """The disallowed differences of scenario NAME: lists of lines OLD (before) and NEW (re-recorded)."""
    old = [rules.prepared(line) for line in old]
    problems = []
    matcher = difflib.SequenceMatcher(None, old, new, autojunk=False)
    for op, i1, i2, j1, j2 in matcher.get_opcodes():
        if op == 'equal':
            continue
        before, after = old[i1:i2], new[j1:j2]
        paired = min(len(before), len(after)) if op == 'replace' else 0
        for a, b in zip(before[:paired], after[:paired]):
            ka, kb = kind_of(a), kind_of(b)
            if ka != kb:
                # not one observation changed: one went, another came
                if not rules.may_remove(a):
                    problems.append(f'{name}: removed {compare.clip(a, 300)}')
                if not rules.may_add(b):
                    problems.append(f'{name}: added {compare.clip(b, 300)}')
                continue
            differ = compare.paths(json.loads(a), json.loads(b))
            bad = [p for p in differ if not rules.change_allowed(ka, p)]
            if bad:
                problems.append(f'{name}: {ka} observation {i1 + 1} differs at ' + ', '.join(bad[:8]) +
                                '\n  before ' + compare.clip(a, 300) + '\n  after  ' + compare.clip(b, 300))
        for a in before[paired:]:
            if not rules.may_remove(a):
                problems.append(f'{name}: removed {compare.clip(a, 300)}')
        for b in after[paired:]:
            if not rules.may_add(b):
                problems.append(f'{name}: added {compare.clip(b, 300)}')
    return problems


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n\n')[0])
    parser.add_argument('old', type=Path)
    parser.add_argument('new', type=Path, nargs='?', default=Path(__file__).resolve().parent / 'baselines-go')
    parser.add_argument('--allow', action='append', default=[])
    parser.add_argument('--rename', action='append', default=[])
    parser.add_argument('--replace', action='append', default=[])
    args = parser.parse_args(argv)
    names = sorted({p.stem for p in args.old.glob('*.ndjson')} | {p.stem for p in args.new.glob('*.ndjson')})
    common, scoped = [], {}
    for spec in args.allow:
        if spec.startswith('in:') and spec.count(':') >= 2:
            _, scenarios, inner = spec.split(':', 2)
            for scenario in scenarios.split(','):
                if scenario not in names:
                    raise ValueError(f'--allow {spec!r}: no scenario {scenario!r}')
                scoped.setdefault(scenario, []).append(inner)
        else:
            common.append(spec)
    problems, changed = [], 0
    for name in names:
        rules = Rules(common + scoped.get(name, []), args.rename, args.replace)
        old, new = args.old / (name + '.ndjson'), args.new / (name + '.ndjson')
        if not old.is_file():
            print(f'new scenario {name}')
            continue
        if not new.is_file():
            if not rules.removed_scenario:
                problems.append(f'{name}: the scenario has no baseline any more')
            continue
        a = old.read_text(encoding='utf-8').splitlines()
        b = new.read_text(encoding='utf-8').splitlines()
        if a != b:
            changed += 1
            problems += check(name, a, b, rules)
    for problem in problems[:60]:
        print(problem)
    if len(problems) > 60:
        print(f'… {len(problems) - 60} more')
    print(f'{changed} of {len(names)} baselines changed; {len(problems)} disallowed differences')
    return 1 if problems else 0


if __name__ == '__main__':
    sys.exit(main())
