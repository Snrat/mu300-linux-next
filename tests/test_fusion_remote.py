"""Fusion-Install.py --update / --rollback against a scripted device over a fake SSH connection.

No network: the remote object answers the few commands fusion_remote.py sends, and the device's state
file changes the way fusion-update changes it. The bundle is signed with a test key by ssh-keygen.
"""
import contextlib
import hashlib
import io
import json
from pathlib import Path
import runpy
import shlex
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch
from zipfile import ZipFile

from helpers import TOP

sys.path.insert(0, str(Path(__file__).resolve().parent))
REMOTE = runpy.run_path(str(TOP / 'tools/fusion_remote.py'))
INSTALL = runpy.run_path(str(TOP / 'tools/fusion-install.py'), run_name='fusion_install')
UPLOAD = REMOTE['UPLOAD']
STATE = REMOTE['STATE']
DISK = REMOTE['DISK']


def release(version):
    private = version + '-r20261210.120000-gabcdef12-s12345678'
    return {'profile': 'mu300', 'private_version': private, 'image_version': 'mu300-' + private}


class Device:
    """One SSH session to a device whose state lives in WORLD (shared by reconnections)."""

    def __init__(self, world):
        self.world = world

    def run(self, command, timeout=120):
        w = self.world
        w['commands'].append(command)
        if w.get('down'):
            raise ConnectionError('device restarting')
        if command == 'cat /etc/mu300/release.json':
            return 0, json.dumps(release(w['version'])), ''
        if command.startswith('test -d '):
            return 0, '', ''
        if command.startswith('df -k '):
            return 0, f"{w.get('free', 4000000)}\n", ''
        if command == 'date +%s':
            return 0, '1000\n', ''
        if command.startswith(('rm -rf ', 'chmod ', 'mkdir -p ')):
            if command.startswith('rm -rf ' + UPLOAD) and 'mkdir' not in command:
                w['uploads'].clear()
            return 0, '', ''
        if command.startswith('sha256sum '):
            return 0, ''.join(hashlib.sha256(w['damaged'].get(path, w['uploads'][path])).hexdigest() + '  ' + path
                              + '\n' for path in shlex.split(command)[1:]), ''
        if command.startswith('setsid sh -c '):
            w['started'].append(command)
            return 0, '', ''
        if command.startswith('cat ' + STATE + '/status.json'):
            if not w['statuses']:
                w['down'] = True
                raise ConnectionError('device restarting')
            state = w['statuses'].pop(0)
            if state.get('result') == 'done' and state.get('reboot'):
                w['version'] = state['reboot']
                w['down'] = True
            return 0, json.dumps(state), ''
        if command.startswith('tail -n 20 '):
            return 0, 'ERROR: the new Linux boot could not be built; nothing was changed\n', ''
        if command.startswith(f'{{ test -s {STATE}/rollback/plan.json || test -s {STATE}/boot/plan.json; }} && '
                              f'test -d {DISK}/openwrt.old && '):
            # previous: openwrt.old's version; kept: which boot plans the device has (the last update's by default)
            if w.get('previous') and w.get('kept', {'rollback'}) & {'rollback', 'boot'}:
                return 0, w['previous'] + '\n', ''
            return 1, '', ''
        raise AssertionError('unexpected command: ' + command)

    def put(self, local, remote):
        self.world['uploads'][remote] = Path(local).read_bytes()

    def close(self):
        pass


def opener(world, password='root'):
    def open_device(host, given):
        if world.get('down'):
            if world['commands'] and world.get('down_polls', 0) < 2:
                world['down_polls'] = world.get('down_polls', 0) + 1
                raise ConnectionError('refused')
            world['down'] = False
        if given != password:
            raise PermissionError('Authentication failed.')
        world['logins'].append(host)
        return Device(world)
    return open_device


class Remote(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not shutil.which('ssh-keygen'):
            raise unittest.SkipTest('needs OpenSSH ssh-keygen')
        cls.fixtures = runpy.run_path(str(TOP / 'tests/test_fusion_update.py'))

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='fusion-remote-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        key = self.root / 'key'
        public = self.fixtures['keygen'](key)
        self.signers = 'fusion-test namespaces="mu300-fusion-bundle,mu300-fusion-index" ' + public + '\n'
        new = self.fixtures['release_dir'](self.root / 'release', 'fusion-1.1.0', b'NEW KERNEL')
        path, _ = self.fixtures['bundle'](self.root / 'bundle.zip', new, 'fusion-1.1.0', key)
        self.extracted = self.root / 'extracted'
        with ZipFile(path) as archive:
            archive.extractall(self.extracted)
        (self.extracted / 'fusion-signers').write_text(self.signers)
        self.world = {'version': 'fusion-1.0.0', 'commands': [], 'started': [], 'uploads': {}, 'logins': [],
                      'statuses': [], 'damaged': {}}
        self.out = io.StringIO()

    def say(self, *args, **kwargs):
        print(*args, file=self.out)

    def run_update(self, answer='yes', passwords=('root',), extensions=()):
        bundle = INSTALL['signed_bundle'](self.extracted)
        updater = INSTALL['updater_files'](REMOTE)
        asked = iter(passwords)
        return REMOTE['update'](bundle, '192.168.77.1', lambda prompt: answer, lambda prompt: next(asked), updater,
                                extensions=extensions, opener=opener(self.world), say=self.say,
                                sleep=lambda seconds: None)

    def test_given_extension_packages_go_up_with_the_bundle_and_to_apply(self):
        packages = []
        for name in ('alpha-1.0-2.fusion-ext.zip', 'beta-2.0-1.fusion-ext.zip'):
            packages.append(self.root / name)
            packages[-1].write_bytes(b'package ' + name.encode())
        self.world['statuses'] = [{'operation': 'apply', 'stage': 'extensions', 'result': 'failed', 'time': 1001,
                                   'message': 'no package of these installed extensions fits the new system: gamma'}]
        with self.assertRaisesRegex(REMOTE['RemoteError'], 'fits the new system: gamma'):
            self.run_update(extensions=packages)
        for path in packages:
            self.assertEqual(self.world['uploads'][f'{UPLOAD}/extensions/{path.name}'], path.read_bytes())
        self.assertIn(f'apply --bundle {UPLOAD}/MU300-fusion-1.1.0-mu300.zip --extension {UPLOAD}/extensions/'
                      f'alpha-1.0-2.fusion-ext.zip --extension {UPLOAD}/extensions/beta-2.0-1.fusion-ext.zip --reboot',
                      self.world['started'][0])
        self.assertIn('Extension packages for the new system / 给新系统的扩展包: alpha-1.0-2.fusion-ext.zip, '
                      'beta-2.0-1.fusion-ext.zip', self.out.getvalue())
        self.assertIn('installed extensions are installed again', self.out.getvalue())
        twice = self.root / 'other'
        twice.mkdir()
        (twice / packages[0].name).write_bytes(b'x')
        with self.assertRaisesRegex(REMOTE['RemoteError'], 'same file name'):
            self.run_update(extensions=[packages[0], twice / packages[0].name])

    def test_update_uploads_model_files_and_updater_then_confirms_the_new_version(self):
        self.world['statuses'] = [
            {'operation': 'apply', 'stage': 'checked', 'result': 'done', 'time': 900},   # an older run: ignored
            {'operation': 'apply', 'stage': 'migrating', 'result': 'running', 'time': 1001},
            {'operation': 'apply', 'stage': 'installed', 'result': 'done', 'time': 1002, 'reboot': 'fusion-1.1.0'}]
        self.assertEqual(self.run_update(), 0)
        uploads = self.world['uploads']
        self.assertEqual(uploads, {}, 'the upload is removed once the new version runs')
        started = self.world['started']
        self.assertEqual(len(started), 1)
        self.assertIn(f'FUSION_UPDATE_LIB={UPLOAD}/updater MU300_UPDATE_LIB={UPLOAD}/updater/mu300-update', started[0])
        self.assertIn(f'apply --bundle {UPLOAD}/MU300-fusion-1.1.0-mu300.zip --reboot', started[0])
        self.assertIn('Updated to fusion-1.1.0', self.out.getvalue())
        self.assertIn('migrating', self.out.getvalue())
        self.assertNotIn('checked', self.out.getvalue())
        self.assertEqual(self.world['logins'], ['192.168.77.1', '192.168.77.1'])

    def test_upload_holds_the_updater_and_a_signed_model_zip(self):
        self.world['statuses'] = [{'operation': 'apply', 'stage': 'boot', 'result': 'failed', 'time': 1001,
                                   'message': 'the new Linux boot could not be built'}]
        with self.assertRaisesRegex(REMOTE['RemoteError'], 'the new Linux boot could not be built'):
            self.run_update()
        uploads = self.world['uploads']
        names = {name.rsplit('/', 1)[1] for name in uploads}
        self.assertTrue(set(REMOTE['UPDATER_FILES']) <= names)
        self.assertEqual(uploads[f'{UPLOAD}/updater/fusion-update'],
                         (TOP / 'rootfs/overlay/opt/mu300/bin/fusion-update').read_bytes())
        model = uploads[f'{UPLOAD}/MU300-fusion-1.1.0-mu300.zip']
        with ZipFile(io.BytesIO(model)) as archive:
            names = archive.namelist()
            self.assertEqual(archive.read('fusion-bundle.json'), (self.extracted / 'fusion-bundle.json').read_bytes())
            self.assertIn('fusion-bundle.json.sig', names)
            self.assertEqual(archive.read('fusion-signers').decode(), self.signers)
        # a failure on the device keeps its record and does not wait for a restart
        self.assertEqual(self.world['logins'], ['192.168.77.1'])

    def test_a_damaged_updater_upload_starts_nothing(self):
        self.world['damaged'][f'{UPLOAD}/updater/mu300-update'] = b'#!/bin/sh\n'
        with self.assertRaisesRegex(REMOTE['RemoteError'], 'updater file mu300-update arrived damaged'):
            self.run_update()
        self.assertEqual(self.world['started'], [])
        self.assertFalse(any(c.startswith('chmod ') for c in self.world['commands']))

    def test_cancel_or_wrong_password_or_older_bundle_changes_nothing(self):
        self.assertEqual(self.run_update(answer='no'), 1)
        self.assertEqual((self.world['uploads'], self.world['started']), ({}, []))
        self.assertIn('nothing was changed', self.out.getvalue())
        with self.assertRaisesRegex(REMOTE['RemoteError'], 'cannot log in'):
            self.run_update(passwords=('a', 'b', 'c'))
        self.assertIn('Wrong password', self.out.getvalue())
        self.world['version'] = 'fusion-1.1.0'
        with self.assertRaisesRegex(REMOTE['RemoteError'], 'not newer'):
            self.run_update(passwords=('bad', 'root'))
        self.assertEqual((self.world['uploads'], self.world['started']), ({}, []))
        self.world['version'] = 'fusion-1.0.0'
        self.world['free'] = 100
        with self.assertRaisesRegex(REMOTE['RemoteError'], 'not enough free space'):
            self.run_update()

    def test_unsigned_bundle_is_not_offered(self):
        (self.extracted / 'fusion-bundle.json.sig').unlink()
        with self.assertRaisesRegex(ValueError, 'not signed'):
            INSTALL['signed_bundle'](self.extracted)

    def test_rollback_needs_a_kept_version_and_runs_the_device_rollback(self):
        updater = INSTALL['updater_files'](REMOTE)
        with self.assertRaisesRegex(REMOTE['RemoteError'], 'no previous version'):
            REMOTE['rollback']('192.168.77.1', lambda p: 'yes', lambda p: 'root', updater, opener=opener(self.world),
                               say=self.say, sleep=lambda s: None)
        self.world['previous'] = 'mu300-fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7'
        self.world['version'] = 'fusion-1.1.0'
        self.world['statuses'] = [{'operation': 'rollback', 'stage': 'rolled-back', 'result': 'done', 'time': 1003,
                                   'reboot': 'fusion-1.0.0'}]
        result = REMOTE['rollback']('192.168.77.1', lambda p: 'yes', lambda p: 'root', updater,
                                    opener=opener(self.world), say=self.say, sleep=lambda s: None)
        self.assertEqual(result, 0)
        self.assertIn('rollback --reboot', self.world['started'][0])
        self.assertIn('Rolled back; the device runs fusion-1.0.0', self.out.getvalue())

    def test_rollback_also_finishes_an_update_that_stopped_after_the_swap(self):
        # power cut between swapping the systems and keeping the old boot: only the staged boot/ plan is there
        updater = INSTALL['updater_files'](REMOTE)
        self.world.update(previous='mu300-fusion-1.0.0-r20261201.153726-g97a7d641-sd28a11b7', version='fusion-1.1.0',
                          kept=set())
        with self.assertRaisesRegex(REMOTE['RemoteError'], 'no previous version'):
            REMOTE['rollback']('192.168.77.1', lambda p: 'yes', lambda p: 'root', updater, opener=opener(self.world),
                               say=self.say, sleep=lambda s: None)
        self.world['kept'] = {'boot'}
        self.world['statuses'] = [{'operation': 'rollback', 'stage': 'rolled-back', 'result': 'done', 'time': 1003,
                                   'reboot': 'fusion-1.0.0'}]
        result = REMOTE['rollback']('192.168.77.1', lambda p: 'yes', lambda p: 'root', updater,
                                    opener=opener(self.world), say=self.say, sleep=lambda s: None)
        self.assertEqual(result, 0)
        self.assertIn('rollback --reboot', self.world['started'][0])


class Channel:
    """A paramiko session channel: records the command and what was sent, exits with STATUS."""

    def __init__(self, status=0, error=b''):
        self.status, self.error, self.sent, self.command = status, error, [], None
        self.shut = self.closed = False

    def exec_command(self, command):
        self.command = command

    def sendall(self, data):
        assert not self.shut
        self.sent.append(bytes(data))

    def shutdown_write(self):
        self.shut = True

    def recv_exit_status(self):
        assert self.shut, 'the exit status is read only after the end of the data'
        return self.status

    def recv_stderr_ready(self):
        return bool(self.error)

    def recv_stderr(self, size):
        return self.error[:size]

    def close(self):
        self.closed = True


class Upload(unittest.TestCase):
    """ParamikoRemote.put streams through `cat`: OpenWrt's dropbear has no SFTP server (found on the U30 Air)."""

    def remote(self, channel):
        transport = type('Transport', (), {'open_session': lambda self: channel})()
        client = type('Client', (), {'get_transport': lambda self: transport})()
        remote = object.__new__(REMOTE['ParamikoRemote'])
        remote.client = client
        return remote

    def test_put_streams_the_file_through_cat_without_sftp(self):
        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp) / 'big.zip'
            data = bytes(range(256)) * 700   # several blocks
            local.write_bytes(data)
            channel = Channel()
            self.remote(channel).put(local, "/mnt/mu300-disk/.fusion-update/upload/a b's.zip")
        self.assertEqual(channel.command, 'cat > ' + shlex.quote("/mnt/mu300-disk/.fusion-update/upload/a b's.zip"))
        self.assertEqual(b''.join(channel.sent), data)
        self.assertGreater(len(channel.sent), 1)
        self.assertTrue(channel.shut and channel.closed)
        self.assertNotIn('open_sftp', (TOP / 'tools/fusion_remote.py').read_text(encoding='utf-8'))

    def test_put_reports_a_failed_write(self):
        with tempfile.TemporaryDirectory() as temp:
            local = Path(temp) / 'f'
            local.write_bytes(b'x')
            channel = Channel(1, b"sh: can't create /mnt/x/f: No space left on device\n")
            with self.assertRaisesRegex(REMOTE['RemoteError'], 'cannot write /mnt/x/f on the device: .*No space'):
                self.remote(channel).put(local, '/mnt/x/f')
        self.assertTrue(channel.closed)


class Entry(unittest.TestCase):
    def test_menu_offers_update_and_rollback_without_adb(self):
        self.assertEqual(INSTALL['MODES'], {'1': 'install', '2': 'uninstall', '3': 'update', '4': 'rollback', '5': 'other'})
        called = []
        with tempfile.TemporaryDirectory() as folder:
            Path(folder, 'fusion-bundle.json').write_text('{"installer_set": "portable"}')
            with patch.dict(INSTALL['main'].__globals__, {
                    'HERE': Path(folder), 'remote_mode': lambda opts, mode: called.append((mode, opts.host)) or 0,
                    'adb_program': lambda *a, **k: self.fail('ADB is not needed')}):
                self.assertEqual(INSTALL['main'](['--update', '--host', '10.0.0.1']), 0)
                self.assertEqual(INSTALL['main'](['--rollback']), 0)
                self.assertEqual(INSTALL['main'](['--update', '--extension', 'a.fusion-ext.zip']), 0)
                with contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit):
                    INSTALL['main'](['--rollback', '--extension', 'a.fusion-ext.zip'])
                self.assertIn('--extension gives packages to --update', err.getvalue())
        self.assertEqual(called, [('update', '10.0.0.1'), ('rollback', '192.168.77.1'), ('update', '192.168.77.1')])

    def test_bundle_ships_the_remote_side_and_the_updater(self):
        bundle = runpy.run_path(str(TOP / 'tools/fusion-bundle.py'))
        self.assertEqual(bundle['updater_files'](), REMOTE['UPDATER_FILES'])
        for source in REMOTE['UPDATER_FILES'].values():
            self.assertTrue((TOP / source).is_file(), source)
        text = (TOP / 'tools/fusion-bundle.py').read_text(encoding='utf-8')
        self.assertIn("add_bytes(archive, 'fusion_remote.py'", text)
        self.assertIn("'fusion-update/' + name", text)


if __name__ == '__main__':
    unittest.main()
