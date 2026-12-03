#!/usr/bin/env python3
"""The Python reference implementation of one scenario, run by run.py in the scenario's environment
(PATH begins with the fake adb; HOME and LOCALAPPDATA are inside the work directory).

    python3 reference.py SCENARIO.json BUNDLE STATE OBSERVATIONS

The scenario's "reference" names what runs:

  {"kind": "protocol", "requests": [...]}   the bundle's backend (installer/backend_entry.py) over
                                            protocol 1, one request at a time, as fusion_driver.py starts it
  {"kind": "backup"}                        what --backup does: select and compose the product for the
                                            device (package), probe it, and make the backup that precedes
                                            every installation (Adapter.backup), with the bundle's backend
  {"kind": "remote", "mode": "update",      what the bundle's Fusion-Install.py --update (--rollback) does
   "answers": [...], "extensions": [...]}   over SSH (fusion_remote with paramiko), answering its password
                                            and confirmation questions in turn; its output and the error
                                            the entry reports are text observations

In request parameters "<BUNDLE>" and "<SERIAL>" stand for the bundle and the scenario's device,
"<EXTENSIONS>" for the scenario's extension files.
OBSERVATIONS receives one JSON line per response and per transaction or notice event.
"""
import json
import os
from pathlib import Path
import subprocess
import sys

TERMINAL = ('completed', 'failed', 'cancelled')


def substitute(value, names):
    if isinstance(value, str):
        for key, replacement in names.items():
            value = value.replace(key, replacement)
        return value
    if isinstance(value, list):
        return [substitute(item, names) for item in value]
    if isinstance(value, dict):
        return {key: substitute(item, names) for key, item in value.items()}
    return value


def observe(message):
    """What of a backend message the comparison keeps: no logs, no transfer rates."""
    kind = message.get('type')
    if kind in ('transaction', 'notice'):
        return {'kind': 'event', 'type': kind, 'data': message.get('data')}
    return None


def protocol(requests, bundle, state, out):
    log = (state.parent / 'backend-stderr.log').open('w', encoding='utf-8')
    # run.py sets FUSION_PROTOCOL_SERVER to the Go engine to run the same requests against it.
    server = os.environ.get('FUSION_PROTOCOL_SERVER')
    command = ([server, '--protocol'] if server else
               [sys.executable, '-X', 'utf8', str(bundle / 'installer/backend_entry.py')])
    proc = subprocess.Popen(command + ['--package-root', str(bundle), '--data-dir', str(state)],
                            cwd=bundle / 'installer', stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=log,
                            text=True, encoding='utf-8', errors='replace', bufsize=1)
    try:
        transaction = reset_token = None
        for ident, request in enumerate(requests, 1):
            if request.get('harness') == 'idle':
                # wait until the worker has ended (can_close), unobserved: a request right after a decision
                # stage would otherwise race the worker's last moments in either implementation
                import time
                for poll in range(600):
                    proc.stdin.write(json.dumps({'protocol': 1, 'id': f'idle-{ident}-{poll}', 'command': 'can_close',
                                                 'params': {}}) + chr(10))
                    proc.stdin.flush()
                    while True:
                        message = json.loads(proc.stdout.readline())
                        if message.get('type') == 'response' and message.get('id') == f'idle-{ident}-{poll}':
                            break
                        seen = observe(message)
                        if seen:
                            out.append(seen)
                    if (message.get('data') or {}).get('result') is True:
                        break
                    time.sleep(0.1)
                else:
                    raise RuntimeError('the worker did not end')
                continue
            if request.get('harness') == 'archive':
                # what an exported ZIP holds, the same way for both implementations: its members by name (their
                # order and compression are not compared, D24), each JSON member parsed, the debug logs by name
                # only (each implementation writes its own), any other member by its SHA-256; then extracted
                # for an import
                import hashlib
                import zipfile
                archive = Path(substitute(request['path'], {'<WORK>': str(state.parent)}))
                members = []
                with zipfile.ZipFile(archive) as opened:
                    for name in sorted(opened.namelist()):
                        data = opened.read(name)
                        if name.split('/')[-1].startswith('debug'):
                            members.append({'name': name})
                        elif name.endswith('.json'):
                            members.append({'name': name, 'json': json.loads(data)})
                        else:
                            members.append({'name': name, 'sha256': hashlib.sha256(data).hexdigest()})
                    into = request.get('into')
                    if into:
                        into = Path(substitute(into, {'<WORK>': str(state.parent)}))
                        for name in opened.namelist():
                            if name.startswith('/') or '..' in name.split('/'):
                                raise ValueError('unsafe archive member: ' + name)
                        opened.extractall(into)
                out.append({'kind': 'archive', 'members': members})
                continue
            if 'harness' in request:
                # Between two requests the harness edits the saved record, the same way for both
                # implementations: a state a real run reaches after device writes this harness does not run.
                if request['harness'] != 'set-record' or transaction is None:
                    raise ValueError('unknown harness step or no record yet: ' + json.dumps(request))
                path = state / 'transactions' / transaction / 'transaction.json'
                saved = json.loads(path.read_text(encoding='utf-8'))
                saved.update(request['values'])
                path.write_text(json.dumps(saved, ensure_ascii=False, indent=2), encoding='utf-8')
                continue
            names = {'<TXN>': transaction or '<TXN>', '<WORK>': str(state.parent), '<RESET_TOKEN>': reset_token or ''}
            if transaction and '<NONCE>' in json.dumps(request.get('params', {})):
                # the decision's random nonce, as the frontend reads it from the record it shows
                saved = json.loads((state / 'transactions' / transaction / 'transaction.json').read_text(encoding='utf-8'))
                names['<NONCE>'] = (saved.get('online_fallback', {}).get('nonce') or
                                    saved.get('expand_reset_offer', {}).get('nonce', ''))
            params = substitute(request.get('params', {}), names)
            proc.stdin.write(json.dumps({'protocol': 1, 'id': ident, 'command': request['command'],
                                         'params': params}) + '\n')
            proc.stdin.flush()
            waiting_response, waiting_terminal = True, request.get('wait') == 'terminal'
            # "until": a stage and status that also end the wait, where the worker stops for a user decision
            # (waiting_user is not terminal: other runs pass through it and continue)
            until = request.get('until')
            while waiting_response or waiting_terminal:
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError(f'the backend stopped during {request["command"]}')
                message = json.loads(line)
                if message.get('type') == 'response' and message.get('id') == ident:
                    out.append({'kind': 'response', 'command': request['command'], 'data': message.get('data')})
                    waiting_response = False
                    if not (message.get('data') or {}).get('ok'):
                        waiting_terminal = False  # a refused request starts no operation to wait for
                    result = (message.get('data') or {}).get('result')
                    if request['command'] == 'plan' and isinstance(result, dict) and 'id' in result:
                        transaction = result['id']
                    if isinstance(result, dict) and isinstance(result.get('reset_token'), str):
                        # an erase-data confirmation the next plan request answers (<RESET_TOKEN>)
                        reset_token = result['reset_token']
                    continue
                seen = observe(message)
                if seen:
                    out.append(seen)
                    data = seen['data'] or {}
                    if seen['type'] == 'transaction' and (data.get('status') in TERMINAL or until and
                                                          [data.get('stage'), data.get('status')] == until):
                        waiting_terminal = False
    finally:
        proc.stdin.close()
        proc.wait(timeout=120)
        log.close()


def backup(serial, bundle, state, out):
    sys.path.insert(0, str(bundle / 'installer'))
    from backend.service import Service
    from backend.state import Context, Store

    class Events:
        def write(self, text):
            for line in text.splitlines():
                seen = observe(json.loads(line))
                if seen:
                    out.append(seen)

        def flush(self):
            pass

    store = Store(state)
    service = Service(str(bundle), store, Events())
    package = service.dispatch({'protocol': 1, 'command': 'package',
                                'params': {'path': str(bundle), 'serial': serial, 'allow_unsigned': True}})
    out.append({'kind': 'result', 'step': 'package', 'data': package})
    # The probe of the protocol's probe command (no transaction yet, so no USB preparation: --backup
    # changes nothing on the device), then the backup into a record of its own.
    adapter = service.adapter(service.package)
    device = adapter.probe(serial, 'part')
    out.append({'kind': 'result', 'step': 'probe', 'data': device})
    record = store.create(service.package, device, {'method': 'backup'}, {})
    context = Context(store, record, service.emit)
    adapter.ctx = context
    adapter.adb.context = context
    adapter.backup(device)


def remote(reference, bundle, out):
    import runpy
    entry = runpy.run_path(str(bundle / 'Fusion-Install.py'), run_name='fusion_install_reference')
    api = entry['remote']()
    answers = list(reference.get('answers', []))

    def say(*parts, **_):
        # the lines print() writes (a message ending in a newline leaves an empty line, as on the terminal)
        for line in (' '.join(str(part) for part in parts) + chr(10)).split(chr(10))[:-1]:
            out.append({'kind': 'text', 'line': line.rstrip()})

    def ask(prompt):
        # the Go engine ends a prompt answered from a pipe with a newline: one text line either way
        say(prompt)
        if not answers:
            raise EOFError('the scenario gives no more answers')
        return answers.pop(0)

    try:
        updater = entry['updater_files'](api, bundle)
        if reference['mode'] == 'update':
            api['update'](entry['signed_bundle'](bundle), HOST, ask, ask, updater,
                          extensions=reference.get('extensions', []), say=say, sleep=lambda seconds: None)
        else:
            api['rollback'](HOST, ask, ask, updater, say=say, sleep=lambda seconds: None)
    except (api['RemoteError'], KeyError, ValueError, OSError) as error:
        # what Fusion-Install.py's main reports for these (parser.exit, status 1)
        say(f'Fusion installer: {error}')


HOST = '192.168.77.1'


def main():
    scenario_path, bundle, state, observations = sys.argv[1:]
    scenario = json.loads(Path(scenario_path).read_text(encoding='utf-8'))
    bundle, state = Path(bundle), Path(state)
    serial = scenario['device'].get('serial', 'FUSIONCONF01')
    reference = substitute(scenario['reference'], {'<BUNDLE>': str(bundle), '<SERIAL>': serial,
                                                   '<EXTENSIONS>': str(state.parent / 'extensions')})
    out = []
    try:
        if reference['kind'] == 'protocol':
            protocol(reference['requests'], bundle, state, out)
        elif reference['kind'] == 'backup':
            backup(serial, bundle, state, out)
        elif reference['kind'] == 'remote':
            remote(reference, bundle, out)
        else:
            raise ValueError('unknown reference kind ' + reference['kind'])
    except Exception as error:  # noqa: BLE001 - the error is an observation like any other
        out.append({'kind': 'error', 'type': type(error).__name__, 'message': str(error)})
    with open(observations, 'w', encoding='utf-8') as stream:
        for item in out:
            stream.write(json.dumps(item, ensure_ascii=False, sort_keys=True) + '\n')


if __name__ == '__main__':
    main()
