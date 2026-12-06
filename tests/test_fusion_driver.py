"""The portable bundle's data-keeping installation and removal (tools/fusion_driver.py).

The driver talks protocol 1 to the installer backend. These cases use a scripted backend
for the console flow, one real subprocess for the line protocol, and the real backend
entry for the files the portable bundle ships (installer/conformance/make_bundle.py backend_files()).
"""
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
DRIVER = runpy.run_path(str(ROOT / 'tools/fusion_driver.py'))
DriverError = DRIVER['DriverError']
GIB = 1 << 30


def transaction(status, stage, **extra):
    return {'type': 'transaction', 'data': {'id': 'T1', 'status': status, 'stage': stage, **extra}}


class FakeBackend:
    """Scripted backend: RESPONSES maps a command to a result, an exception or a function of the params."""

    def __init__(self, responses, events=()):
        self.responses, self.events, self.calls, self.exited = dict(responses), list(events), [], False

    def request(self, command, **params):
        self.calls.append((command, params))
        result = self.responses.get(command, {})
        if callable(result):
            result = result(params)
        if isinstance(result, Exception):
            raise result
        return result

    def event(self, timeout):
        if self.events:
            return self.events.pop(0)
        self.exited = True
        return None

    def commands(self):
        return [command for command, _ in self.calls]


class FakeConsole:
    def __init__(self, answers=(), secrets=()):
        self.answers, self.secrets, self.lines, self.prompts = list(answers), list(secrets), [], []

    def say(self, text):
        self.lines.append(text)

    def ask(self, prompt):
        self.prompts.append(prompt)
        return self.answers.pop(0)

    def secret(self, prompt):
        self.prompts.append(prompt)
        return self.secrets.pop(0)

    def text(self):
        return '\n'.join(self.lines)


def install_responses(**overrides):
    responses = {
        'hello': {'transactions': []},
        'devices': [{'serial': 'S1', 'state': 'device'}],
        'package': {'signer': 'mu300-fusion', 'profile': 'mu300-family'},
        'probe': {'readiness': 'ready', 'model': 'U30 Air', 'profile': 'u30air', 'slot': '_a',
                  'userdata_bytes': 24645730304},
        'plan': {'id': 'T1', 'plan': {'method': 'part', 'wipe': False, 'openwrt_bytes': 4 * GIB,
                                      'android_bytes': 20350763008, 'shrink_strategy': 'online-f2fs'}},
        'start': {'id': 'T1', 'status': 'ready'},
    }
    responses.update(overrides)
    return responses


class Operate(unittest.TestCase):
    def run_operate(self, backend, ui, method='part', **options):
        return DRIVER['operate'](backend, Path('/bundle'), method, ui=ui, **options)

    def test_installation_keeps_data_runs_after_yes_and_restarts_into_openwrt(self):
        backend = FakeBackend(install_responses(), [
            transaction('running', 'backup'),
            transaction('running', 'online_shrink'),
            transaction('waiting_user', 'openwrt_boot', details={'reboot_manually': True}),
            transaction('completed', 'complete', result={'url': 'http://192.168.77.1',
                                                         'hotspot': {'ssid': 'ZTE_1', 'source': 'android'}}),
        ])
        ui = FakeConsole(answers=['yes', 'yes'])
        self.assertEqual(self.run_operate(backend, ui), 0)
        self.assertEqual(backend.commands(), ['hello', 'devices', 'package', 'probe', 'plan', 'start', 'reboot_device'])
        self.assertEqual(backend.calls[4][1]['choices'], {'method': 'part', 'size_gib': 4})
        self.assertEqual(backend.calls[5][1], {'transaction': 'T1', 'confirmed': True})
        self.assertIn('22.95 GiB -> 18.95 GiB', ui.text())
        self.assertIn('Signed by mu300-fusion', ui.text())
        self.assertIn('http://192.168.77.1', ui.text())
        self.assertIn('ZTE_1', ui.text())

    def test_removal_plans_only_the_method_and_reports_the_growth(self):
        plan = {'id': 'T1', 'plan': {'method': 'uninstall', 'wipe': False, 'target': 'mmcblk0p76',
                                     'openwrt_bytes': 4 * GIB, 'previous_android_bytes': 20350763008,
                                     'android_bytes': 24645730304}}
        backend = FakeBackend(install_responses(plan=plan), [transaction('completed', 'complete', result={})])
        ui = FakeConsole(answers=['yes'])
        self.assertEqual(self.run_operate(backend, ui, 'uninstall'), 0)
        self.assertEqual(backend.calls[3][1], {'serial': 'S1', 'method': 'uninstall'})
        self.assertEqual(backend.calls[4][1]['choices'], {'method': 'uninstall'})
        self.assertIn('mmcblk0p76', ui.text())
        self.assertIn('18.95 GiB -> 22.95 GiB', ui.text())

    def test_a_format_android_offer_stops_before_start(self):
        offer = {'confirmation_required': 'format_android', 'reason': 'preservation unavailable', 'reset_token': 'x'}
        backend = FakeBackend(install_responses(plan=offer))
        with self.assertRaisesRegex(DriverError, 'never formats it.*preservation unavailable'):
            self.run_operate(backend, FakeConsole())
        self.assertNotIn('start', backend.commands())

    def test_a_plan_that_wipes_is_refused_even_without_an_offer(self):
        plan = {'id': 'T1', 'plan': {'method': 'part', 'wipe': True}}
        backend = FakeBackend(install_responses(plan=plan))
        with self.assertRaisesRegex(DriverError, 'format Android data'):
            self.run_operate(backend, FakeConsole())
        self.assertNotIn('start', backend.commands())

    def test_anything_but_yes_cancels_before_start(self):
        backend = FakeBackend(install_responses())
        ui = FakeConsole(answers=['y'])
        self.assertEqual(self.run_operate(backend, ui), 130)
        self.assertNotIn('start', backend.commands())
        self.assertIn('nothing was written', ui.text())

    def test_android_not_ready_stops_after_the_probe(self):
        backend = FakeBackend(install_responses(probe={'readiness': 'root_permission'}))
        with self.assertRaisesRegex(DriverError, 'root_permission'):
            self.run_operate(backend, FakeConsole())
        self.assertNotIn('plan', backend.commands())

    def test_an_unfinished_operation_must_be_resumed_first(self):
        pending = {'id': 'T0', 'status': 'waiting_user', 'stage': 'openwrt_boot', 'choices': {'method': 'part'}}
        backend = FakeBackend(install_responses(hello={'transactions': [pending, {'id': 'T9', 'status': 'ready'}]}))
        with self.assertRaisesRegex(DriverError, r'T0 .*--resume'):
            self.run_operate(backend, FakeConsole())
        self.assertEqual(backend.commands(), ['hello'])

    def test_several_devices_need_a_serial(self):
        devices = [{'serial': 'S1', 'state': 'device'}, {'serial': 'S2', 'state': 'device'}]
        backend = FakeBackend(install_responses(devices=devices))
        with self.assertRaisesRegex(DriverError, '--serial'):
            self.run_operate(backend, FakeConsole())
        backend = FakeBackend(install_responses(devices=devices), [transaction('completed', 'complete')])
        self.assertEqual(self.run_operate(backend, FakeConsole(answers=['yes']), serial='S2'), 0)
        self.assertEqual(backend.calls[2][1]['serial'], 'S2')

    def test_a_wireless_address_is_connected_and_reconnected_while_the_device_restarts(self):
        connected = {'devices': [{'serial': '192.168.0.1:5555', 'state': 'device'}]}
        backend = FakeBackend(install_responses(adb_connect=connected), [
            transaction('waiting_device', 'android_boot'),
            transaction('completed', 'complete'),
        ])
        self.assertEqual(self.run_operate(backend, FakeConsole(answers=['yes']), address='192.168.0.1'), 0)
        connects = [params for command, params in backend.calls if command == 'adb_connect']
        self.assertEqual(connects, [{'address': '192.168.0.1'}, {'address': '192.168.0.1:5555'}])

    def test_a_failed_ssh_verification_asks_for_the_password(self):
        backend = FakeBackend(install_responses(), [
            transaction('waiting_user', 'openwrt_boot',
                        details={'reboot_manually': False, 'verification_error': 'Authentication failed', 'host': '10.0.0.1'}),
            transaction('completed', 'complete'),
        ])
        ui = FakeConsole(answers=['yes'], secrets=['secret'])
        self.assertEqual(self.run_operate(backend, ui), 0)
        self.assertIn(('verify_openwrt', {'transaction': 'T1', 'host': '10.0.0.1', 'password': 'secret'}), backend.calls)
        self.assertNotIn('secret', ui.text())

    def test_a_failure_keeps_the_record_and_names_resume(self):
        backend = FakeBackend(install_responses(), [
            transaction('failed', 'prepare', error={'code': 'operation_failed', 'message': 'ValueError: boom'})])
        ui = FakeConsole(answers=['yes'])
        self.assertEqual(self.run_operate(backend, ui), 1)
        self.assertIn('boom', ui.text())
        self.assertIn('--resume T1', ui.text())

    def test_a_backend_that_stops_mid_way_is_an_error(self):
        backend = FakeBackend(install_responses(), [transaction('running', 'backup')])
        with self.assertRaisesRegex(DriverError, '--resume T1'):
            self.run_operate(backend, FakeConsole(answers=['yes']))


class Resume(unittest.TestCase):
    def test_resume_uses_the_planned_package_and_follows_to_the_end(self):
        record = {'id': 'T1', 'status': 'waiting_user', 'stage': 'openwrt_boot', 'package': {'path': '/cache/p1'}}
        backend = FakeBackend({'list': [record]}, [transaction('completed', 'complete')])
        self.assertEqual(DRIVER['resume'](backend, 'T1', serial='192.168.0.1:5555', ui=FakeConsole()), 0)
        self.assertEqual(backend.calls[1], ('resume', {'transaction': 'T1', 'path': '/cache/p1',
                                                       'serial': '192.168.0.1:5555'}))

    def test_a_finished_or_unknown_record_is_not_resumed(self):
        backend = FakeBackend({'list': [{'id': 'T1', 'status': 'completed'}]})
        with self.assertRaisesRegex(DriverError, 'completed'):
            DRIVER['resume'](backend, 'T1', ui=FakeConsole())
        with self.assertRaisesRegex(DriverError, 'No record'):
            DRIVER['resume'](backend, 'T2', ui=FakeConsole())
        self.assertNotIn('resume', backend.commands())


class HostModules(unittest.TestCase):
    def test_missing_modules_are_named(self):
        with mock.patch('importlib.util.find_spec', return_value=None):
            self.assertEqual(DRIVER['missing_modules'](), ['paramiko', 'cryptography', 'lz4'])
        with mock.patch('importlib.util.find_spec', return_value=object()):
            self.assertEqual(DRIVER['missing_modules'](), [])

    def test_the_entry_stops_with_the_pip_command_before_any_device_step(self):
        install = runpy.run_path(str(ROOT / 'tools/fusion-install.py'))
        options = mock.Mock(state=None)
        with mock.patch('importlib.util.find_spec', return_value=None):
            with self.assertRaisesRegex(ValueError, r'paramiko, cryptography, lz4.*pip install --user paramiko lz4'):
                install['backend_mode'](options, 'install', 'adb')


class LineProtocol(unittest.TestCase):
    def test_requests_responses_errors_and_events_over_a_real_process(self):
        script = textwrap.dedent('''
            import json, sys
            for line in sys.stdin:
                request = json.loads(line)
                if request['command'] == 'boom':
                    print(json.dumps({'protocol': 1, 'type': 'response', 'id': request['id'],
                                      'data': {'ok': False, 'error': 'ValueError: no'}}), flush=True)
                    continue
                print(json.dumps({'protocol': 1, 'type': 'log', 'data': {'message': 'x'}}), flush=True)
                print(json.dumps({'protocol': 1, 'type': 'response', 'id': request['id'],
                                  'data': {'ok': True, 'result': request['params']}}), flush=True)
        ''')
        backend = DRIVER['Backend']([sys.executable, '-c', script])
        try:
            self.assertEqual(backend.request('echo', value=1), {'value': 1})
            with self.assertRaisesRegex(DriverError, 'ValueError: no'):
                backend.request('boom')
            self.assertEqual(backend.event(5)['type'], 'log')
        finally:
            backend.close()
        self.assertTrue(backend.exited)


class ShippedBackend(unittest.TestCase):
    """The files the portable bundle ships are enough to run the backend outside the source tree."""

    def test_the_shipped_files_start_the_backend_and_load_its_install_resources(self):
        names = runpy.run_path(str(ROOT / 'installer/conformance/make_bundle.py'))['backend_files']()
        self.assertIn('backend/fusion-signers', names)
        self.assertFalse([n for n in names if n.endswith('.pyc') or '__pycache__' in n])
        with tempfile.TemporaryDirectory() as directory:
            here = Path(directory)
            for name in names:
                target = here / 'installer' / name
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(ROOT / 'installer' / name, target)
            shutil.copyfile(ROOT / 'tools/fusion_driver.py', here / 'fusion_driver.py')
            root = DRIVER['backend_root'](here)
            self.assertEqual(root, here / 'installer')
            check = textwrap.dedent('''
                from backend.online_shrink import helper_files
                from backend.storage import library
                from backend.resources import resource
                helper_files()
                assert 'mu300_storage_part()' in library(family='mu300')
                assert resource('boot.py').is_file()
                print('resources ok')
            ''')
            env = {k: v for k, v in os.environ.items() if k != 'PYTHONPATH'}
            out = subprocess.run([sys.executable, '-X', 'utf8', '-c', check], cwd=root, env=env,
                                 capture_output=True, text=True, timeout=120)
            self.assertIn('resources ok', out.stdout, out.stderr)
            state = here / 'state'
            backend = DRIVER['start_backend'](root, here, state, sys.executable)
            try:
                hello = backend.request('hello')
            finally:
                backend.close()
            self.assertEqual(hello['protocol'], 1)
            self.assertEqual(hello['transactions'], [])


if __name__ == '__main__':
    unittest.main()
