#!/usr/bin/env python3
"""Upstream change ledger: what each upstream has been reviewed up to, and what was decided.

docs/upstream/ledger.json holds, per upstream repository, a watermark (the commit, date, release, PR and
issue numbers a review reached), a map from upstream paths to ours, and one item per upstream commit, PR,
issue or release that was decided on. docs/UPSTREAM-LEDGER.zh-CN.md is rendered from it.

  upstream-triage.py check  [--ledger FILE]
      validate the ledger: shape, allowed values, unique (repo, kind, ref), a watermark for every source
  upstream-triage.py render [--ledger FILE] [--out FILE]
      write the Chinese overview (watermarks, path map, items by decision, pending and watch first)
  upstream-triage.py scan --repo OWNER/NAME [--ledger FILE] [--json]
      from the watermark to the default branch's head: the changed upstream files grouped by their path
      relation with our matching paths, and the releases, PRs and issues newer than the watermark that the
      ledger has no item for (plus older ones updated since the watermark date)

scan reads GitHub only through `gh api` GET requests (never -f/-F/--method, which would write). check and
render use no network. Python standard library only.
"""
import argparse
import fnmatch
import json
from pathlib import Path
import re
import subprocess
import sys

TOP = Path(__file__).resolve().parents[1]
LEDGER = TOP / 'docs/upstream/ledger.json'
OVERVIEW = TOP / 'docs/UPSTREAM-LEDGER.zh-CN.md'

RELATIONS = ('same', 'ported', 'diverged', 'unused')
DECISIONS = ('pending', 'watch', 'adapted', 'adopted', 'ignored')   # also the overview's order
KINDS = ('commit', 'pr', 'issue', 'release')
RELATION_NAMES = {'same': '同源跟踪', 'ported': '已改写', 'diverged': '各自设计', 'unused': '不适用'}
RELATION_HINTS = {
    'same': '文件从上游复制而来，上游改动要逐个跟进',
    'ported': '我们改写过（例如 Go 引擎），上游改动要人工对照后移植',
    'diverged': '我们自己的设计，上游只作参考',
    'unused': '本项目不用，例如上游的网页安装器',
}
DECISION_NAMES = {'pending': '待决定', 'watch': '观察', 'adapted': '改写后采用', 'adopted': '直接采用',
                  'ignored': '不采用'}
KIND_NAMES = {'commit': '提交', 'pr': 'PR', 'issue': 'Issue', 'release': 'Release'}
URL_PART = {'commit': 'commit', 'pr': 'pull', 'issue': 'issues', 'release': 'releases/tag'}

REPO_RE = re.compile(r'^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$')
SHA_RE = re.compile(r'^[0-9a-f]{7,40}$')
DATE_RE = re.compile(r'^\d{4}-\d{2}-\d{2}$')
NUMBER_RE = re.compile(r'^[1-9]\d*$')
EMAIL_RE = re.compile(r'[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}')

TOP_KEYS = {'version', 'sources', 'paths', 'items'}
SOURCE_KEYS = {'repo', 'watermark', 'report'}
WATERMARK_KEYS = {'commit', 'date', 'release', 'prs_through', 'issues_through'}
PATH_KEYS = {'repo', 'upstream', 'ours', 'relation', 'note'}
ITEM_KEYS = {'repo', 'kind', 'ref', 'url', 'title', 'decision', 'ours', 'phase', 'reason', 'report'}


def load(path):
    with open(path, encoding='utf-8') as f:
        return json.load(f)


def _keys(where, value, expected, errors):
    if not isinstance(value, dict):
        errors.append(f'{where}: not an object')
        return False
    missing, extra = expected - value.keys(), value.keys() - expected
    if missing:
        errors.append(f'{where}: missing {", ".join(sorted(missing))}')
    if extra:
        errors.append(f'{where}: unknown {", ".join(sorted(extra))}')
    return not missing


def _text(where, value, errors, optional=False):
    if value is None and optional:
        return
    if not isinstance(value, str) or not value.strip():
        errors.append(f'{where}: must be a non-empty string' + (' or null' if optional else ''))


def _list_of_text(where, value, errors, allow_empty):
    if not isinstance(value, list) or not all(isinstance(v, str) and v.strip() for v in value):
        errors.append(f'{where}: must be a list of non-empty strings')
    elif not value and not allow_empty:
        errors.append(f'{where}: must not be empty')


def _count(where, value, errors):
    if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 0):
        errors.append(f'{where}: must be a non-negative integer or null')


def _strings(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, list):
        for v in value:
            yield from _strings(v)
    elif isinstance(value, dict):
        for k, v in value.items():
            yield k
            yield from _strings(v)


def check(data):
    """The ledger's problems as a list of messages; empty when it is valid."""
    errors = []
    if not _keys('ledger', data, TOP_KEYS, errors):
        return errors
    if data['version'] != 1:
        errors.append('ledger: version must be 1')
    for name in ('sources', 'paths', 'items'):
        if not isinstance(data[name], list):
            errors.append(f'ledger: {name} must be a list')
    if errors:
        return errors

    repos = set()
    for i, source in enumerate(data['sources']):
        where = f'sources[{i}]'
        if not _keys(where, source, SOURCE_KEYS, errors):
            continue
        repo = source['repo']
        if not isinstance(repo, str) or not REPO_RE.match(repo):
            errors.append(f'{where}.repo: must be OWNER/NAME')
            continue
        if repo in repos:
            errors.append(f'{where}.repo: {repo} is listed twice')
        repos.add(repo)
        where = f'sources[{i}] ({repo})'
        _text(f'{where}.report', source['report'], errors, optional=True)
        mark = source['watermark']
        if not _keys(f'{where}.watermark', mark, WATERMARK_KEYS, errors):
            continue
        if not isinstance(mark['commit'], str) or not SHA_RE.match(mark['commit']):
            errors.append(f'{where}.watermark.commit: must be a lowercase hex commit id')
        if not isinstance(mark['date'], str) or not DATE_RE.match(mark['date']):
            errors.append(f'{where}.watermark.date: must be YYYY-MM-DD')
        _text(f'{where}.watermark.release', mark['release'], errors, optional=True)
        _count(f'{where}.watermark.prs_through', mark['prs_through'], errors)
        _count(f'{where}.watermark.issues_through', mark['issues_through'], errors)

    for i, entry in enumerate(data['paths']):
        where = f'paths[{i}]'
        if not _keys(where, entry, PATH_KEYS, errors):
            continue
        if entry['repo'] not in repos:
            errors.append(f'{where}.repo: {entry["repo"]} has no source (and so no watermark)')
        _text(f'{where}.upstream', entry['upstream'], errors)
        if entry['relation'] not in RELATIONS:
            errors.append(f'{where}.relation: must be one of {", ".join(RELATIONS)}')
        _list_of_text(f'{where}.ours', entry['ours'], errors, allow_empty=entry['relation'] == 'unused')
        if not isinstance(entry['note'], str):
            errors.append(f'{where}.note: must be a string')

    seen = set()
    for i, item in enumerate(data['items']):
        where = f'items[{i}]'
        if not _keys(where, item, ITEM_KEYS, errors):
            continue
        repo, kind, ref = item['repo'], item['kind'], item['ref']
        where = f'items[{i}] ({repo} {kind} {ref})'
        if repo not in repos:
            errors.append(f'{where}.repo: has no source (and so no watermark)')
        if kind not in KINDS:
            errors.append(f'{where}.kind: must be one of {", ".join(KINDS)}')
        elif not isinstance(ref, str) or not ref:
            errors.append(f'{where}.ref: must be a non-empty string')
        else:
            if kind == 'commit' and not SHA_RE.match(ref):
                errors.append(f'{where}.ref: a commit is a lowercase hex id')
            if kind in ('pr', 'issue') and not NUMBER_RE.match(ref):
                errors.append(f'{where}.ref: a {kind} is its number, as a string')
            expected = f'https://github.com/{repo}/{URL_PART[kind]}/{ref}'
            if item['url'] != expected:
                errors.append(f'{where}.url: must be {expected}')
        key = (repo, kind, ref)
        if key in seen:
            errors.append(f'{where}: listed twice')
        seen.add(key)
        if item['decision'] not in DECISIONS:
            errors.append(f'{where}.decision: must be one of {", ".join(DECISIONS)}')
        _text(f'{where}.title', item['title'], errors)
        _text(f'{where}.reason', item['reason'], errors)
        _text(f'{where}.phase', item['phase'], errors, optional=True)
        _text(f'{where}.report', item['report'], errors, optional=True)
        _list_of_text(f'{where}.ours', item['ours'], errors, allow_empty=True)

    # personal data stays out of the ledger (and so out of the rendered page)
    for text in _strings(data):
        if EMAIL_RE.search(text):
            errors.append(f'ledger: an e-mail address appears in "{text[:60]}"')
    return errors


# ---------------------------------------------------------------------------------------------- render

def _cell(value):
    if value is None or value == '' or value == []:
        return '—'
    if isinstance(value, list):
        value = '、'.join(f'`{v}`' for v in value)
    return str(value).replace('|', '\\|').replace('\n', ' ')


def _ref_key(item):
    ref = item['ref']
    return (item['repo'], KINDS.index(item['kind']) if item['kind'] in KINDS else 9,
            int(ref) if ref.isdigit() else 0, ref)


def _short(item):
    ref = item['ref']
    if item['kind'] == 'commit':
        return ref[:10]
    if item['kind'] in ('pr', 'issue'):
        return '#' + ref
    return ref


def render(data):
    """The overview page for DATA, as text."""
    out = ['# 上游变更对照（台账）', '',
           '本页由 `tools/upstream-triage.py render` 从 [`docs/upstream/ledger.json`](upstream/ledger.json) 生成，'
           '请改 JSON，不要直接改本页。',
           '收纳上游更新的做法：先运行 `python3 tools/upstream-triage.py scan --repo <仓库>`，'
           '按路径关系逐项判断，再把结论写进 JSON 的 `items`，更新该仓库的水位，最后运行 `check` 和 `render`。',
           '', '## 水位', '',
           '每个上游已经复查到哪里。之后的提交、Release、PR 和 Issue 都还没有看过。', '',
           '| 仓库 | 提交 | 复查日期 | Release | PR 到 | Issue 到 | 报告 |',
           '| --- | --- | --- | --- | --- | --- | --- |']
    for source in data['sources']:
        mark, repo = source['watermark'], source['repo']
        commit = f'[{mark["commit"][:10]}](https://github.com/{repo}/commit/{mark["commit"]})'
        prs = '—' if mark['prs_through'] is None else f'#{mark["prs_through"]}'
        issues = '—' if mark['issues_through'] is None else f'#{mark["issues_through"]}'
        out.append(f'| [{repo}](https://github.com/{repo}) | {commit} | {mark["date"]} | {_cell(mark["release"])} '
                   f'| {prs} | {issues} | {_cell([source["report"]] if source["report"] else None)} |')

    out += ['', '## 路径对照', '', '关系的含义：', '']
    for relation in RELATIONS:
        out.append(f'- **{RELATION_NAMES[relation]}**（`{relation}`）：{RELATION_HINTS[relation]}。')
    out.append('')
    out.append('同一仓库内按顺序匹配，取第一条匹配的规则。')
    for source in data['sources']:
        entries = [p for p in data['paths'] if p['repo'] == source['repo']]
        if not entries:
            continue
        out += ['', f'### {source["repo"]}', '', '| 上游路径 | 本仓库 | 关系 | 说明 |', '| --- | --- | --- | --- |']
        for p in entries:
            out.append(f'| `{_cell(p["upstream"])}` | {_cell(p["ours"])} | {RELATION_NAMES.get(p["relation"], p["relation"])} '
                       f'| {_cell(p["note"])} |')

    out += ['', '## 条目', '', '按结论分组，待决定和观察排在前面。', '']
    counts = ', '.join(f'{DECISION_NAMES[d]} {sum(1 for i in data["items"] if i["decision"] == d)}'
                       for d in DECISIONS)
    out.append(f'共 {len(data["items"])} 条：{counts}。')
    for decision in DECISIONS:
        items = sorted((i for i in data['items'] if i['decision'] == decision), key=_ref_key)
        if not items:
            continue
        out += ['', f'### {DECISION_NAMES[decision]}（`{decision}`）', '',
                '| 仓库 | 类型 | 引用 | 标题 | 本仓库 | 阶段 | 理由 |', '| --- | --- | --- | --- | --- | --- | --- |']
        for i in items:
            out.append(f'| {i["repo"]} | {KIND_NAMES.get(i["kind"], i["kind"])} | [{_short(i)}]({i["url"]}) '
                       f'| {_cell(i["title"])} | {_cell(i["ours"])} | {_cell(i["phase"])} | {_cell(i["reason"])} |')
    return '\n'.join(out) + '\n'


# ------------------------------------------------------------------------------------------------ scan

def gh(path, runner=subprocess.run):
    """GET api.github.com/PATH through the gh CLI; the parsed JSON."""
    if path.startswith('-') or any(c in path for c in ' \n'):
        raise ValueError('not an API path: ' + path)
    done = runner(['gh', 'api', '-H', 'Accept: application/vnd.github+json', path],
                  capture_output=True, text=True, encoding='utf-8', timeout=120)
    if done.returncode != 0:
        raise RuntimeError(f'gh api {path}: {done.stderr.strip() or done.returncode}')
    return json.loads(done.stdout)


def gh_pages(path, limit=10, runner=subprocess.run):
    """Every element of a paged list endpoint (100 per page, at most LIMIT pages)."""
    found = []
    joiner = '&' if '?' in path else '?'
    for page in range(1, limit + 1):
        chunk = gh(f'{path}{joiner}per_page=100&page={page}', runner)
        found.extend(chunk)
        if len(chunk) < 100:
            break
    return found


def classify(files, paths, repo):
    """Group upstream FILES (dicts with filename, status) by the first matching path rule of REPO."""
    rules = [p for p in paths if p['repo'] == repo]
    groups = {}
    for f in files:
        name = f['filename']
        rule = next((r for r in rules if fnmatch.fnmatchcase(name, r['upstream'])), None)
        key = (rule['relation'], rule['upstream']) if rule else ('unmapped', '')
        group = groups.setdefault(key, {'relation': key[0], 'upstream': key[1],
                                        'ours': rule['ours'] if rule else [], 'files': []})
        group['files'].append({'file': name, 'status': f.get('status', '')})
    order = {r: n for n, r in enumerate(RELATIONS + ('unmapped',))}
    return sorted(groups.values(), key=lambda g: (order.get(g['relation'], 9), g['upstream']))


def scan(data, repo, runner=subprocess.run):
    source = next((s for s in data['sources'] if s['repo'] == repo), None)
    if source is None:
        raise SystemExit(f'{repo}: not a source in the ledger')
    mark = source['watermark']
    known = {(i['kind'], i['ref']) for i in data['items'] if i['repo'] == repo}
    info = gh(f'repos/{repo}', runner)
    branch = info['default_branch']
    compare = gh(f'repos/{repo}/compare/{mark["commit"]}...{branch}', runner)
    result = {'repo': repo, 'branch': branch, 'watermark': mark,
              'head': compare['commits'][-1]['sha'] if compare.get('commits') else mark['commit'],
              'ahead_by': compare.get('ahead_by', 0), 'behind_by': compare.get('behind_by', 0),
              'commits': [{'sha': c['sha'], 'date': c['commit']['committer']['date'][:10],
                           'title': c['commit']['message'].split('\n', 1)[0],
                           'decided': ('commit', c['sha']) in known}
                          for c in compare.get('commits', [])],
              'files_truncated': len(compare.get('files', [])) >= 300 or compare.get('total_commits', 0) > 250,
              'groups': classify(compare.get('files', []), data['paths'], repo)}

    releases = gh_pages(f'repos/{repo}/releases', 2, runner)
    since = None
    if mark['release']:
        since = next((r['published_at'] for r in releases if r['tag_name'] == mark['release']), None)
    since = since or mark['date']
    result['releases'] = [{'tag': r['tag_name'], 'date': (r['published_at'] or '')[:10], 'name': r['name'],
                           'assets': [{'name': a['name'], 'size': a['size'], 'url': a['browser_download_url']}
                                      for a in r.get('assets', [])]}
                          for r in releases
                          if (r['published_at'] or '') > since and r['tag_name'] != mark['release']
                          and ('release', r['tag_name']) not in known]

    def numbered(kind, entries, through):
        new, updated = [], []
        for e in entries:
            row = {'number': e['number'], 'state': e['state'], 'title': e['title'],
                   'updated': e['updated_at'][:10], 'decided': (kind, str(e['number'])) in known}
            if through is None or e['number'] > through:
                if not row['decided']:
                    new.append(row)
            # the watermark is a date: what changed later that same day has not been reviewed either
            elif e['updated_at'][:10] >= mark['date']:
                updated.append(row)
        return sorted(new, key=lambda r: r['number']), sorted(updated, key=lambda r: r['number'])

    pulls = gh_pages(f'repos/{repo}/pulls?state=all&sort=updated&direction=desc', 3, runner)
    result['prs'], result['prs_updated'] = numbered('pr', pulls, mark['prs_through'])
    if info.get('has_issues', True):
        issues = [i for i in gh_pages(f'repos/{repo}/issues?state=all&since={mark["date"]}T00:00:00Z', 3, runner)
                  if 'pull_request' not in i]
        result['issues'], result['issues_updated'] = numbered('issue', issues, mark['issues_through'])
    else:
        result['issues'] = result['issues_updated'] = None
    return result


def print_scan(r):
    w = print
    mark = r['watermark']
    w(f'# {r["repo"]}（默认分支 {r["branch"]}）')
    w(f'水位 {mark["commit"][:10]}（{mark["date"]}）→ 头 {r["head"][:10]}：新增 {r["ahead_by"]} 个提交'
      + (f'；水位里有 {r["behind_by"]} 个提交不在默认分支上，请确认水位是否选对' if r['behind_by'] else ''))
    for c in r['commits']:
        w(f'  {c["sha"][:10]} {c["date"]} {"[已有条目] " if c["decided"] else ""}{c["title"]}')
    if r['files_truncated']:
        w('  注意：变化太多，GitHub 只返回了部分文件；请分段比较。')
    if r['groups']:
        w('\n## 改动的上游文件（按路径关系）')
    for g in r['groups']:
        name = RELATION_NAMES.get(g['relation'], '没有对照规则')
        w(f'\n[{name}] {g["upstream"] or "（请在 paths 里补规则）"} → {", ".join(g["ours"]) or "—"}')
        for f in g['files']:
            w(f'  {f["status"]:9s} {f["file"]}')
    w('\n## 水位之后的 Release（台账里还没有）')
    for rel in r['releases'] or [{'tag': '无'}]:
        w(f'  {rel["tag"]} {rel.get("date", "")} {rel.get("name") or ""}')
        for a in rel.get('assets', []):
            w(f'    附件 {a["name"]} {a["size"]} 字节 {a["url"]}')
    for label, key in (('PR', 'prs'), ('Issue', 'issues')):
        rows = r[key]
        w(f'\n## 编号在水位之后的 {label}（台账里还没有）')
        if rows is None:
            w('  这个仓库关闭了 Issue。')
            continue
        for row in rows or [{'number': '', 'state': '', 'updated': '', 'title': '无'}]:
            w(f'  #{row["number"]} {row["state"]} {row["updated"]} {row["title"]}')
        w(f'\n## 水位之前的 {label}，但在 {r["watermark"]["date"]} 之后有更新')
        for row in r[key + '_updated'] or [{'number': '', 'state': '', 'updated': '', 'title': '无', 'decided': False}]:
            w(f'  #{row["number"]} {row["state"]} {row["updated"]} {"[已有条目] " if row["decided"] else ""}{row["title"]}')


# ------------------------------------------------------------------------------------------------ main

def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.split('\n', 1)[0])
    sub = parser.add_subparsers(dest='command', required=True)
    for name in ('check', 'render', 'scan'):
        p = sub.add_parser(name)
        p.add_argument('--ledger', type=Path, default=LEDGER)
        if name == 'render':
            p.add_argument('--out', type=Path, default=OVERVIEW)
        if name == 'scan':
            p.add_argument('--repo', required=True)
            p.add_argument('--json', action='store_true')
    args = parser.parse_args(argv)
    if hasattr(sys.stdout, 'reconfigure'):
        sys.stdout.reconfigure(encoding='utf-8')
    data = load(args.ledger)
    errors = check(data)
    if args.command == 'check' or errors:
        for e in errors:
            print(e, file=sys.stderr)
        if errors:
            return 1
        print(f'{args.ledger}: {len(data["sources"])} sources, {len(data["paths"])} path rules, '
              f'{len(data["items"])} items')
        return 0
    if args.command == 'render':
        text = render(data)
        args.out.parent.mkdir(parents=True, exist_ok=True)
        with open(args.out, 'w', encoding='utf-8', newline='\n') as f:
            f.write(text)
        print(f'wrote {args.out}')
        return 0
    result = scan(data, args.repo)
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=1))
    else:
        print_scan(result)
    return 0


if __name__ == '__main__':
    sys.exit(main())
