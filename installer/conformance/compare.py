"""How run.py compares a Go run (README.md, "Two layers").

Layer 1 compares the Go engine with the Python reference's baselines (baselines/). Every device
observation is compared exactly: the adb and SSH calls with their full text, order and count, what was
pushed and pulled, the files a run leaves in its records, and partition and boot contents. The host side
is compared by its conclusions: which requests succeeded, each record's sequence of status and stage with
its error code and whether it may be retried, the notices, and an implementation's restarts. The
differences the contract registers (differences.json, section 9) are applied first.

Layer 2 compares the Go engine with its own baselines (baselines-go/). They were recorded before the
Go-native refactor and are only re-recorded together with a scoped check (golden_diff.py). Every
observation is compared exactly, the host side included, with the records' logs and the command line's
output and exit code.
"""
import json
import re

# Observations of the host side (the protocol's answers and events, an entry's text, an implementation's
# restart, a check's result, an export's members): layer 1 compares only their conclusions.
HOST_KINDS = frozenset({'response', 'event', 'text', 'exit', 'result', 'archive'})
# Observations only the Go side records, for layer 2: the records' logs and the command line's output.
GO_ONLY_KINDS = frozenset({'log', 'stdout', 'stderr', 'exit-code'})
# What a command-line scenario's layer 1 leaves out unless its "compare" names it: the protocol answers the
# reference made (the Go command line makes none) and their conclusions.
CLI_HOST_KINDS = frozenset({'response', 'event', 'result', 'error', 'file', 'exit', 'transaction', 'notice', 'text'})


def dumps(item):
    return json.dumps(item, ensure_ascii=False, sort_keys=True)


def apply_rules(name, rules, expected, lines):
    """EXPECTED (baseline lines) and LINES (Go lines) with the registered differences of scenario NAME
    applied: the baseline text the Go engine replaces (in the lines that contain line_contains, when given),
    a pattern masked on both sides where the Go value is not fixed (the boot-content observation then
    compares what the masked bytes hold), baseline observations the Go engine does not make (absent: the
    lines a pattern finds, from a given line on), or Go observations the reference does not make (extra; checked on their own,
    e.g. image_extensions)."""
    for rule in rules.get(name, []):
        if not re.fullmatch(r'D\d+', rule.get('contract', '')):
            raise ValueError(f'{name}: a difference must name its contract entry')
        if 'continues' in rule:
            continue  # applied to the conclusions (continuations)
        if 'absent' in rule:
            # with from (and occurrence, 1 by default): only from that occurrence of the from line on, e.g.
            # the second device listing, where a request's own probe began
            pattern = re.compile(rule['absent'])
            start = 0
            if 'from' in rule:
                begin = re.compile(rule['from'])
                found = [i for i, line in enumerate(expected) if begin.search(line)]
                occurrence = rule.get('occurrence', 1)
                start = found[occurrence - 1] if len(found) >= occurrence else len(expected)
            expected = expected[:start] + [line for line in expected[start:] if not pattern.search(line)]
            continue
        if 'absent_run' in rule:
            # consecutive baseline observations the Go engine does not make: each run of lines matching the
            # patterns in order goes, the same lines elsewhere stay (a query repeated only at that point)
            patterns = [re.compile(p) for p in rule['absent_run']]
            kept, i = [], 0
            while i < len(expected):
                window = expected[i:i + len(patterns)]
                if len(window) == len(patterns) and all(p.search(line) for p, line in zip(patterns, window)):
                    i += len(patterns)
                    continue
                kept.append(expected[i])
                i += 1
            expected = kept
            continue
        if 'extra_run' in rule:
            # consecutive Go observations the reference does not make, matching the patterns in order right
            # before the line followed_by finds (the probe before a restart the Go engine asks for itself,
            # D55): that one run goes, the same lines elsewhere stay
            patterns = [re.compile(p) for p in rule['extra_run']]
            after = re.compile(rule['followed_by'])
            for i in range(len(lines) - len(patterns)):
                window = lines[i:i + len(patterns)]
                if all(p.search(line) for p, line in zip(patterns, window)) and after.search(lines[i + len(patterns)]):
                    lines = lines[:i] + lines[i + len(patterns):]
                    break
            continue
        if 'extra' in rule:
            # with preceding: also the line right before an extra one when it matches (an upload's mkdir of a
            # parent folder whose text does not name the extra file)
            pattern = re.compile(rule['extra'])
            before = re.compile(rule['preceding']) if 'preceding' in rule else None
            kept = []
            for line in lines:
                if not pattern.search(line):
                    kept.append(line)
                elif before is not None and kept and before.search(kept[-1]):
                    kept.pop()
            lines = kept
            continue
        if 'pattern' in rule:
            pattern = re.compile(rule['pattern'])
            expected = [pattern.sub(rule['replacement'], line) for line in expected]
            lines = [pattern.sub(rule['replacement'], line) for line in lines]
            continue
        only = rule.get('line_contains')
        expected = [line.replace(rule['baseline'], rule['go']) if only is None or only in line else line
                    for line in expected]
    return expected, lines


def conclusions(lines):
    """LINES with the host side reduced to its conclusions; device observations unchanged.

    A response becomes its command and whether it succeeded. Transaction events become each record's
    changes of status, stage, error code and retryability (an event that changes none of them is left
    out). A notice becomes its code. An implementation's restart stays. Text, results, export members
    and the Go-only observations are left to layer 2."""
    out, last = [], {}
    for line in lines:
        item = json.loads(line)
        kind = item.get('kind')
        if kind in GO_ONLY_KINDS:
            continue
        if kind not in HOST_KINDS:
            out.append(line)
            continue
        data = item.get('data') if isinstance(item.get('data'), dict) else {}
        if kind == 'response':
            out.append(dumps({'kind': 'response', 'command': item.get('command'), 'ok': data.get('ok') is True}))
        elif kind == 'event' and item.get('type') == 'transaction':
            error = data.get('error') if isinstance(data.get('error'), dict) else {}
            state = {'kind': 'transaction', 'id': data.get('id'), 'status': data.get('status'),
                     'stage': data.get('stage'), 'error_code': error.get('code'), 'retryable': error.get('retryable')}
            if last.get(state['id']) != state:
                out.append(dumps(state))
                last[state['id']] = state
        elif kind == 'event' and item.get('type') == 'notice':
            out.append(dumps({'kind': 'notice', 'code': data.get('code')}))
        elif kind == 'exit':
            out.append(line)
    return out


def paths(a, b, at=''):
    """The JSON paths where values A and B differ."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(set(a) | set(b)):
            out += paths(a.get(key, '<absent>'), b.get(key, '<absent>'), f'{at}.{key}' if at else key)
        return out
    if isinstance(a, list) and isinstance(b, list) and len(a) == len(b):
        out = []
        for i, (x, y) in enumerate(zip(a, b)):
            out += paths(x, y, f'{at}[{i}]')
        return out
    return [] if a == b else [at or '<value>']


def clip(text, limit=600):
    return text if len(text) <= limit else text[:limit] + f'… ({len(text)} characters)'


def first_difference(expected, lines, side='go'):
    """None when LINES equal EXPECTED, else where they first differ (for JSON lines, also the paths of the
    values that differ)."""
    if lines == expected:
        return None
    for i, (a, b) in enumerate(zip(expected + [''] * len(lines), lines + [''] * len(expected))):
        if a != b:
            where = ''
            try:
                differ = paths(json.loads(a), json.loads(b))
                where = '\n  differs at ' + ', '.join(differ[:12]) + (' …' if len(differ) > 12 else '')
            except ValueError:
                pass
            return f'first difference at observation {i + 1}:{where}\n  baseline {clip(a)}\n  {side:8} {clip(b)}'
    return 'lengths differ'


def device_count(lines):
    """How many of LINES lead as device observations (the trace's lines carry its boot counter; they come
    before the host side, the files and the partition contents)."""
    count = 0
    for line in lines:
        if 'boot' not in json.loads(line):
            break
        count += 1
    return count


def continuations(name, rules, expected, lines):
    """EXPECTED and LINES (conclusions) with the registered continuations of scenario NAME applied: where
    the Go engine goes on after the point at which the reference stopped (an R2 behaviour corrected, e.g.
    D53), the reference's device observations must be the Go run's first ones, exactly, and the Go run's
    further device observations are left to layer 2; the conclusions the rule lists for the baseline are
    replaced by the ones it lists for the Go run (that run of lines must occur exactly once), and a
    partition's hash by the one it names. Everything else is still compared exactly."""
    for rule in rules.get(name, []):
        c = rule.get('continues')
        if c is None:
            continue
        if not re.fullmatch(r'D\d+', rule.get('contract', '')):
            raise ValueError(f'{name}: a difference must name its contract entry')
        n, m = device_count(expected), device_count(lines)
        if m > n and lines[:n] == expected[:n]:
            lines = lines[:n] + lines[m:]
        for before, after in c.get('conclusions', []):
            at = [i for i in range(len(expected) - len(before) + 1) if expected[i:i + len(before)] == before]
            if len(at) != 1:
                raise ValueError(f'{name}: the continuation\'s baseline conclusions occur {len(at)} times')
            expected = expected[:at[0]] + list(after) + expected[at[0] + len(before):]
        for partition, digest in c.get('partitions', {}).items():
            replaced = []
            for line in expected:
                item = json.loads(line)
                if item.get('kind') == 'partition' and item.get('partition') == partition:
                    line = dumps({**item, 'sha256': digest})
                replaced.append(line)
            expected = replaced
    return expected, lines


def layer_one(name, rules, expected, lines, compared=None):
    """Layer 1: (status, detail) of Go LINES against the Python baseline EXPECTED. A command-line scenario
    (COMPARED, its "compare" list) keeps the device traffic and the kinds it names."""
    expected, lines = apply_rules(name, rules, expected, lines)
    expected, lines = conclusions(expected), conclusions(lines)
    expected, lines = continuations(name, rules, expected, lines)
    if compared:
        def keep(line):
            kind = json.loads(line).get('kind')
            # device trace lines carry the adb command's kind (shell, push, pull, devices, ...)
            return kind in compared or 'adb' in compared and kind not in CLI_HOST_KINDS
        expected, lines = [line for line in expected if keep(line)], [line for line in lines if keep(line)]
    problem = first_difference(expected, lines)
    if problem is None:
        return 'same', f'{len(lines)} observations'
    return 'different', 'layer 1 (Python baseline): ' + problem


def layer_two(expected, lines):
    """Layer 2: (status, detail) of Go LINES against the Go baseline EXPECTED, exactly."""
    problem = first_difference(expected, lines)
    if problem is None:
        return 'same', f'{len(lines)} observations'
    return 'different', 'layer 2 (Go baseline): ' + problem
