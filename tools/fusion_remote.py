"""Update or roll back an installed MU300 Fusion device over SSH, from the portable bundle.

Fusion-Install.py --update checks this extracted bundle's signature on the computer, puts only the
device model's files in a small ZIP, uploads it with the bundle's own fusion-update to the device's
Linux partition, and runs `fusion-update apply --bundle ZIP --reboot` there in the background. The
installed extensions are installed again on the new system: from the device's kept packages, the
extension catalog, or packages given here (--extension FILE, uploaded too). It follows the device's
state until the device restarts, then reads the new version. --rollback runs
`fusion-update rollback --reboot` the same way. Nothing on the device changes before the user types
yes, and the device verifies everything again itself.

The SSH side is a small object with run(command) -> (status, stdout, stderr), put(local, remote) and
close(); paramiko provides it here, tests provide a scripted one. Files go up through `cat` on the device:
OpenWrt's dropbear has no SFTP server, and every uploaded file is checked by its SHA-256 there.
"""
import hashlib
import json
from pathlib import Path
import shlex
import tempfile
import time
from zipfile import ZipFile, ZIP_STORED

DISK = '/mnt/mu300-disk'
STATE = DISK + '/.fusion-update'
UPLOAD = STATE + '/upload'
UPDATER = UPLOAD + '/updater'
LOG = UPLOAD + '/remote.log'
DEFAULT_HOST = '192.168.77.1'
# the bundle's updater: name in the bundle's fusion-update/ folder -> source in this repository
UPDATER_FILES = {
    'fusion-update': 'rootfs/overlay/opt/mu300/bin/fusion-update',
    'mu300-update': 'rootfs/overlay/opt/mu300/bin/mu300-update',
    'fusion_update.py': 'rootfs/overlay/opt/mu300/lib/fusion-update/fusion_update.py',
    'fusion_signature.py': 'installer/backend/fusion_signature.py',
    'fusion_index.py': 'installer/backend/fusion_index.py',
    'fusion_components.py': 'installer/backend/fusion_components.py',
    'fusion_extensions.py': 'installer/backend/fusion_extensions.py',
    'extension.py': 'installer/backend/extension.py',
    'fusion-signers': 'installer/backend/fusion-signers',
}
EXTENSIONS = UPLOAD + '/extensions'


class RemoteError(Exception):
    pass


class ParamikoRemote:
    def __init__(self, host, password, port=22):
        import paramiko
        self.client = paramiko.SSHClient()
        # The device is reinstalled from time to time and its host key changes with it.
        self.client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
        self.client.connect(host, port=port, username='root', password=password, look_for_keys=False,
                            allow_agent=False, timeout=15, banner_timeout=30, auth_timeout=30)
        self.client.get_transport().set_keepalive(15)

    def run(self, command, timeout=120):
        _, out, err = self.client.exec_command(command, timeout=timeout)
        data, error = out.read(), err.read()
        return out.channel.recv_exit_status(), data.decode('utf-8', 'replace'), error.decode('utf-8', 'replace')

    def put(self, local, remote):
        """Stream LOCAL into the device's REMOTE file through `cat` (no SFTP server on OpenWrt's dropbear)."""
        channel = self.client.get_transport().open_session()
        try:
            channel.exec_command('cat > ' + shlex.quote(remote))
            with open(local, 'rb') as source:
                for block in iter(lambda: source.read(1 << 16), b''):
                    channel.sendall(block)
            channel.shutdown_write()
            status = channel.recv_exit_status()
            error = channel.recv_stderr(4096) if channel.recv_stderr_ready() else b''
        finally:
            channel.close()
        if status:
            raise RemoteError(f'cannot write {remote} on the device: '
                              f'{error.decode("utf-8", "replace").strip()[:400] or "exit status " + str(status)}')

    def close(self):
        self.client.close()


def auth_failure(error):
    try:
        import paramiko
        return isinstance(error, paramiko.AuthenticationException)
    except ImportError:
        return False


def connect(host, ask_password, opener=ParamikoRemote, attempts=3, say=print):
    """(remote, password); a wrong password is asked again (three tries), anything else stops."""
    for attempt in range(attempts):
        password = ask_password(f'SSH password of root@{host} / {host} 的 root 密码: ')
        try:
            return opener(host, password), password
        except Exception as error:  # noqa: BLE001 - paramiko raises several unrelated types
            if not (auth_failure(error) or isinstance(error, PermissionError)) or attempt == attempts - 1:
                raise RemoteError(f'cannot log in to {host}: {error} / 无法登录 {host}') from None
            say('Wrong password, try again / 密码错误，请重试', flush=True)
    raise RemoteError(f'cannot log in to {host}')


def checked(remote, command, what):
    status, out, err = remote.run(command)
    if status:
        raise RemoteError(f'{what} failed on the device: {(err or out).strip()[:400]}')
    return out


def device(remote):
    """(profile, private version, free KiB on the Linux partition) of the running Fusion system."""
    record = json.loads(checked(remote, 'cat /etc/mu300/release.json', 'reading the installed release'))
    checked(remote, f'test -d {DISK}/openwrt', 'finding the Linux partition')
    free = int(checked(remote, f"df -k {DISK} | awk 'NR==2 {{print $4}}'", 'reading free space').split()[0])
    private = record.get('private_version') or str(record.get('image_version', '')).partition('-')[2]
    return record.get('profile'), private, free


def model_zip(read, catalog, raw, armored, signers, profile, target):
    """A bundle ZIP with the catalog, its signature, the signers and only PROFILE's components."""
    row = catalog['payloads'][profile]
    wanted = sorted({entry['sha256'] for entry in row['files']} | set(row['rootfs']['parts']))
    with ZipFile(target, 'x', ZIP_STORED) as archive:
        archive.writestr('fusion-bundle.json', raw)
        archive.writestr('fusion-bundle.json.sig', armored)
        archive.writestr('fusion-signers', signers)
        for sha in wanted:
            size = catalog['components'][sha]['bytes']
            digest = hashlib.sha256()
            with read('components/' + sha, size) as source, archive.open('components/' + sha, 'w', force_zip64=True) as out:
                for block in iter(lambda: source.read(1 << 20), b''):
                    digest.update(block)
                    out.write(block)
            if digest.hexdigest() != sha:
                raise RemoteError(f'bundle component {sha} is damaged; extract the ZIP again')
    return target


def sha256_file(path):
    digest = hashlib.sha256()
    with open(path, 'rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def upload_updater(remote, updater):
    checked(remote, f'rm -rf {UPLOAD} && mkdir -p {UPDATER}', 'preparing the upload folder')
    for name, path in updater.items():
        remote.put(path, f'{UPDATER}/{name}')
    # a damaged script must never run: every file is compared before anything starts
    sums = checked(remote, 'sha256sum ' + ' '.join(shlex.quote(f'{UPDATER}/{name}') for name in updater),
                   'checking the updater upload')
    found = {line.split(None, 1)[1].strip(): line.split(None, 1)[0] for line in sums.splitlines() if line.strip()}
    for name, path in updater.items():
        if found.get(f'{UPDATER}/{name}') != sha256_file(path):
            raise RemoteError(f'the updater file {name} arrived damaged; run the command again')
    checked(remote, f'chmod 755 {UPDATER}/fusion-update {UPDATER}/fusion_update.py', 'preparing the updater')


def device_time(remote):
    """The device's own clock: its status times are compared with it, never with this computer's."""
    return int(checked(remote, 'date +%s', 'reading the device clock').split()[0])


def start(remote, arguments):
    environment = f'FUSION_UPDATE_LIB={UPDATER} MU300_UPDATE_LIB={UPDATER}/mu300-update'
    inner = f'exec </dev/null >>{LOG} 2>&1; {environment} sh {UPDATER}/fusion-update {arguments}'
    checked(remote, f'setsid sh -c {shlex.quote(inner)} >/dev/null 2>&1 &', 'starting fusion-update')


def follow(remote, operation, since, say=print, sleep=time.sleep, timeout=3600):
    """The final status of OPERATION started at SINCE; None when the device went away (restarting)."""
    last = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        sleep(2)
        try:
            status, out, _ = remote.run(f'cat {STATE}/status.json 2>/dev/null')
        except Exception:  # noqa: BLE001 - the connection drops when the device restarts
            return None
        try:
            state = json.loads(out) if status == 0 and out.strip() else {}
        except ValueError:
            state = {}
        if state.get('operation') != operation or int(state.get('time', 0)) < since:
            continue
        line = f'  {state.get("stage")}: {state.get("message", "")}'
        if line != last:
            say(line, flush=True)
            last = line
        if state.get('result') in ('done', 'failed'):
            return state
    raise RemoteError('the device did not finish in an hour; its record is in ' + STATE)


def reconnect(host, password, opener, say=print, sleep=time.sleep, attempts=60):
    """The same login once the device is back (a restarted update keeps the password)."""
    say('Waiting for the device to restart / 等待设备重启…', flush=True)
    sleep(20)
    for _ in range(attempts):
        try:
            return opener(host, password)
        except Exception:  # noqa: BLE001
            sleep(10)
    raise RemoteError('the device did not come back over SSH in ten minutes; check it with its web page')


def confirm(ask, lines, say=print):
    for line in lines:
        say(line, flush=True)
    return ask('Type yes to start / 输入 yes 开始: ').strip() == 'yes'


def update(bundle, host, ask, ask_password, updater, *, extensions=(), opener=ParamikoRemote, say=print,
           sleep=time.sleep):
    """BUNDLE: dict(read, catalog, raw, armored, signers, signer, version_key, release_version).
    EXTENSIONS: extension package files for the new system (the device checks them)."""
    extensions = [Path(path) for path in extensions]
    names = [path.name for path in extensions]
    if len(set(names)) != len(names):
        raise RemoteError('two extension packages have the same file name')
    remote, password = connect(host, ask_password, opener, say=say)
    try:
        profile, private, free = device(remote)
        catalog = bundle['catalog']
        if profile not in catalog['payloads']:
            raise RemoteError(f'this bundle has no image for the device model {profile}')
        installed = bundle['release_version'](private)
        version = catalog['version']
        if bundle['version_key'](version) <= bundle['version_key'](installed):
            raise RemoteError(f'{version} is not newer than the installed {installed}; use --rollback to go back')
        with tempfile.TemporaryDirectory(prefix='fusion-update-') as folder:
            target = Path(folder) / f'MU300-{version}-{profile}.zip'
            say(f'Preparing the {profile} files of {version} / 正在准备本机型文件…', flush=True)
            model_zip(bundle['read'], catalog, bundle['raw'], bundle['armored'], bundle['signers'], profile, target)
            size = target.stat().st_size
            size += sum(path.stat().st_size for path in extensions)
            if free * 1024 < size + (1600 << 20):
                raise RemoteError('not enough free space on the Linux partition (the upload plus about 1.5 GB)')
            given = [f'Extension packages for the new system / 给新系统的扩展包: {", ".join(names)}'] if names else []
            if not confirm(ask, [
                    f'Device / 设备: root@{host} · {profile}',
                    f'Installed / 当前版本: {installed}',
                    f'Update to / 升级到: {version} (signed by {bundle["signer"]}, upload {size >> 20} MiB)', *given,
                    'Settings, accounts, vendor files and your packages are kept, installed extensions are installed '
                    'again; the old system stays for --rollback. The device restarts when it is done. / '
                    '设置、账号、厂商文件和自装软件包会保留，已装扩展会重新安装；旧系统保留可回退；完成后设备会重启。'],
                    say=say):
                say('Cancelled; nothing was changed / 已取消，设备未改动', flush=True)
                return 1
            upload_updater(remote, updater)
            remote.put(target, f'{UPLOAD}/{target.name}')
            remote_sum = checked(remote, f'sha256sum {UPLOAD}/{target.name}', 'checking the upload').split()[0]
            if remote_sum != sha256_file(target):
                raise RemoteError('the upload arrived damaged; run --update again')
            arguments = ''
            if extensions:
                checked(remote, f'mkdir -p {EXTENSIONS}', 'preparing the upload folder')
            for path in extensions:
                remote.put(path, f'{EXTENSIONS}/{path.name}')
                uploaded = checked(remote, f'sha256sum {EXTENSIONS}/{shlex.quote(path.name)}', 'checking the upload')
                if uploaded.split()[0] != sha256_file(path):
                    raise RemoteError('the upload arrived damaged; run --update again')
                arguments += f' --extension {shlex.quote(EXTENSIONS + "/" + path.name)}'
        since = device_time(remote)
        start(remote, f'apply --bundle {UPLOAD}/{target.name}{arguments} --reboot')
        say('Installing on the device; keep it powered / 正在设备上安装，请保持供电', flush=True)
        state = follow(remote, 'apply', since, say=say, sleep=sleep)
        if state is not None and state.get('result') == 'failed':
            log = remote.run(f'tail -n 20 {LOG}')[1]
            raise RemoteError(f'the device stopped: {state.get("message")}; nothing was switched unless it says so. '
                              f'Its record: {STATE}/status.json and {LOG}\n{log}')
    finally:
        remote.close()
    remote = reconnect(host, password, opener, say=say, sleep=sleep)
    try:
        _, private, _ = device(remote)
        if not private.startswith(version + '-r'):
            raise RemoteError(f'the device runs {private} after the restart, not {version}; '
                              'it may have fallen back - check it before anything else')
        checked(remote, f'rm -rf {UPLOAD}', 'removing the upload')
    finally:
        remote.close()
    say(f'Updated to {version} / 已升级到 {version}', flush=True)
    return 0


def rollback(host, ask, ask_password, updater, *, opener=ParamikoRemote, say=print, sleep=time.sleep):
    remote, password = connect(host, ask_password, opener, say=say)
    try:
        _, private, _ = device(remote)
        # rollback/: the boot the last update kept; boot/: the one an update staged before it stopped (power cut,
        # crash) after swapping the systems. fusion-update checks which system either goes with.
        status, out, _ = remote.run(f'{{ test -s {STATE}/rollback/plan.json || test -s {STATE}/boot/plan.json; }} && '
                                    f'test -d {DISK}/openwrt.old && cat {DISK}/openwrt.old/etc/mu300/image-version')
        if status:
            raise RemoteError('this device keeps no previous version to go back to / 设备没有可回退的上一版本')
        previous = out.strip()
        if not confirm(ask, [f'Device / 设备: root@{host}', f'Installed / 当前版本: {private}',
                             f'Roll back to / 回退到: {previous}',
                             'The previous system and its boot are restored, then the device restarts. / '
                             '将恢复上一版本的系统和启动镜像，然后重启。'], say=say):
            say('Cancelled; nothing was changed / 已取消，设备未改动', flush=True)
            return 1
        upload_updater(remote, updater)
        since = device_time(remote)
        start(remote, 'rollback --reboot')
        state = follow(remote, 'rollback', since, say=say, sleep=sleep)
        if state is not None and state.get('result') == 'failed':
            raise RemoteError(f'the device stopped: {state.get("message")}; its record: {STATE}/status.json')
    finally:
        remote.close()
    remote = reconnect(host, password, opener, say=say, sleep=sleep)
    try:
        _, now, _ = device(remote)
        checked(remote, f'rm -rf {UPLOAD}', 'removing the upload')
    finally:
        remote.close()
    say(f'Rolled back; the device runs {now} / 已回退，设备当前版本 {now}', flush=True)
    return 0
