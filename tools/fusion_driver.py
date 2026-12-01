"""Console front end of the installer backend for the portable Fusion bundle.

The backend (installer/backend, protocol 1 in installer/PROTOCOL.md) probes, plans and
executes an internal installation or an OpenWrt removal while keeping Android's data:
an installation shrinks the encrypted F2FS userdata online, a removal grows it back.
This driver shows the reviewed plan, starts it only after a typed "yes", and follows the
transaction, reconnecting wireless ADB while the device restarts. It never accepts a plan
that formats Android data: the backend's format_android offer stops the run here.

Fusion-Install.py loads it from the bundle root; in the source tree it sits beside
tools/fusion-install.py and drives installer/backend_entry.py.
"""
import getpass
import json
import os
from pathlib import Path
import queue
import subprocess
import sys
import threading
import time

TERMINAL = ('completed', 'failed', 'cancelled')
FINISHED = TERMINAL + ('ready',)
RECONNECT_SECONDS = 20
WAITING = ('waiting_device', 'waiting_user')
GIB = 1 << 30
STAGES = {
    'backup': 'Backing up partitions / 备份分区',
    'online_shrink': 'Shrinking Android data while Android runs / Android 运行中在线缩小数据分区',
    'root_ready': 'Checking the reclaimed space / 检查腾出的空间',
    'prepare': 'Preparing the installation / 准备安装',
    'transfer_install': 'Writing and verifying OpenWrt / 写入并校验 OpenWrt',
    'openwrt_boot': 'Waiting for OpenWrt to start / 等待 OpenWrt 启动',
    'verify_capacity': 'Verifying OpenWrt / 校验 OpenWrt',
    'uninstall_prepare': 'Preparing the removal / 准备卸载',
    'uninstall_offline': 'Device restarts for the offline removal / 设备重启进行离线卸载',
    'android_boot': 'Waiting for Android to start / 等待 Android 启动',
    'verify_android': 'Verifying Android / 校验 Android',
    'complete': 'Done / 完成',
}


class DriverError(Exception):
    pass


def backend_root(here):
    """The installer backend shipped in the bundle, or installer/ beside tools/ in the source tree."""
    here = Path(here)
    for root in (here / 'installer', here.parent / 'installer'):
        if (root / 'backend_entry.py').is_file() and (root / 'backend/service.py').is_file():
            return root
    raise DriverError('The installer backend is missing; extract the whole Fusion ZIP again / '
                      '缺少安装器后端，请重新完整解压 Fusion ZIP')


def missing_modules():
    """Python modules the backend needs on this computer: SSH verification and the boot image codec."""
    import importlib.util
    return [name for name in ('paramiko', 'cryptography', 'lz4') if importlib.util.find_spec(name) is None]


def size(value):
    return f'{value / GIB:.2f} GiB' if isinstance(value, int) else '?'


class Backend:
    """One backend process; requests and their responses, events in a queue."""

    def __init__(self, command, *, cwd=None, env=None, log=None):
        self.proc = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=log if log is not None else subprocess.DEVNULL, text=True,
                                     encoding='utf-8', errors='replace', bufsize=1)
        self.log = log
        self.responses, self.events, self.next_id = {}, queue.Queue(), 0
        self.ready = threading.Condition()
        self.exited = False
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        for line in self.proc.stdout:
            try:
                message = json.loads(line)
            except ValueError:
                continue
            if message.get('type') == 'response':
                with self.ready:
                    self.responses[message.get('id')] = message.get('data') or {}
                    self.ready.notify_all()
            else:
                self.events.put(message)
        with self.ready:
            self.exited = True
            self.ready.notify_all()

    def request(self, command, **params):
        self.next_id += 1
        ident = self.next_id
        self.proc.stdin.write(json.dumps({'protocol': 1, 'id': ident, 'command': command, 'params': params}) + '\n')
        self.proc.stdin.flush()
        with self.ready:
            while ident not in self.responses:
                if self.exited:
                    raise DriverError(f'The installer backend stopped during {command} / 安装器后端意外退出')
                self.ready.wait(1)
            data = self.responses.pop(ident)
        if not data.get('ok'):
            raise DriverError(str(data.get('error') or f'{command} failed'))
        return data.get('result')

    def event(self, timeout):
        try:
            return self.events.get(timeout=timeout)
        except queue.Empty:
            return None

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=60)
        except subprocess.TimeoutExpired:
            self.proc.kill()
            self.proc.wait()
        self.reader.join(timeout=10)
        self.proc.stdout.close()
        if self.log is not None:
            self.log.close()


def start_backend(root, bundle, state, adb):
    """The backend for BUNDLE (an extracted Fusion bundle directory), its records and backups in STATE."""
    state = Path(state)
    state.mkdir(parents=True, exist_ok=True)
    env = dict(os.environ)
    # The backend runs the same ADB executable as this entry.
    env['PATH'] = str(Path(adb).resolve().parent) + os.pathsep + env.get('PATH', '')
    log = (state / 'backend-stderr.log').open('a', encoding='utf-8')
    return Backend([sys.executable, '-X', 'utf8', str(Path(root) / 'backend_entry.py'),
                    '--package-root', str(bundle), '--data-dir', str(state)], cwd=root, env=env, log=log)


class Console:
    def say(self, text):
        print(text, flush=True)

    def ask(self, prompt):
        return input(prompt)

    def secret(self, prompt):
        return getpass.getpass(prompt)


def unfinished(backend):
    records = backend.request('hello').get('transactions') or []
    return [r for r in records if r.get('status') not in FINISHED]


def choose_device(backend, serial, address):
    devices = backend.request('adb_connect', address=address)['devices'] if address else backend.request('devices')
    ready = [d['serial'] for d in devices if d.get('state') == 'device']
    if serial:
        if serial not in ready:
            raise DriverError(f'{serial} is not an authorized Android device / 该设备未连接或未授权 ADB')
        return serial
    if address:
        wireless = [s for s in ready if s.startswith(address.split(':')[0])]
        if len(wireless) == 1:
            return wireless[0]
    if len(ready) != 1:
        raise DriverError('Connect exactly one authorized Android device, or select it with --serial / '
                          '请只连接一台已授权的 Android 设备，或用 --serial 指定')
    return ready[0]


def summary(method, device, plan):
    before = device.get('userdata_bytes')
    if method == 'uninstall':
        return [f"Remove OpenWrt partition {plan.get('target')} ({size(plan.get('openwrt_bytes'))}) / 删除 OpenWrt 分区",
                f"Android data is kept; its partition grows {size(plan.get('previous_android_bytes', before))} -> "
                f"{size(plan.get('android_bytes'))} / 保留 Android 数据，数据分区扩回",
                'The device restarts several times; keep it powered / 设备会重启几次，请保持供电']
    lines = [f"Install OpenWrt into a new {size(plan.get('openwrt_bytes'))} partition / 新建 OpenWrt 独立分区"]
    if plan.get('shrink_strategy') == 'online-f2fs':
        lines.append(f"Android data is kept; Android shrinks its data partition {size(before)} -> "
                     f"{size(plan.get('android_bytes'))} while it runs / 保留 Android 数据，在线缩小数据分区")
    else:
        lines.append(f"Android data is kept; its partition stays {size(before)} / 保留 Android 数据")
    lines.append('Android restarts once, then you restart the device into OpenWrt / Android 会重启一次，之后重启进入 OpenWrt')
    return lines


def refusal(plan):
    """Why a plan that needs another confirmation is not carried out here."""
    kind = plan.get('confirmation_required')
    reason = plan.get('reason') or ''
    if kind == 'format_android':
        return ('Keeping Android data is not possible on this device, and this entry never formats it. '
                f'Nothing was written. Reason: {reason} / 此设备无法保留 Android 数据，本入口不会格式化，'
                '设备未做改动。如需格式化，请在“其他”菜单里使用命令行安装器的显式选项。')
    return f'The plan needs a confirmation this entry does not give ({kind}): {reason} / 计划需要额外确认，未执行'


def operate(backend, bundle, method, *, serial=None, address=None, size_gib=4, allow_unsigned=False, ui=None):
    """Plan METHOD ('part' or 'uninstall') with Android data kept, confirm it, run it. Returns an exit code."""
    ui = ui or Console()
    pending = unfinished(backend)
    if pending:
        ids = ', '.join(f"{r['id']} ({r.get('choices', {}).get('method')}, {r.get('status')}/{r.get('stage')})"
                        for r in pending)
        raise DriverError(f'An earlier operation is not finished: {ids}. Continue it with --resume ID / '
                          '有未完成的操作，请用 --resume 继续')
    serial = choose_device(backend, serial, address)
    package = backend.request('package', path=str(bundle), serial=serial, allow_unsigned=allow_unsigned)
    signer = package.get('signer')
    ui.say(f'Signed by {signer} / 签名者：{signer}' if signer else
           'WARNING: unsigned bundle, its origin is not verified / 警告：未签名的通用包，来源未经验证')
    device = backend.request('probe', serial=serial, method=method)
    if device.get('readiness') != 'ready':
        raise DriverError(f"Android is not ready ({device.get('readiness')}): finish setup, allow USB debugging and "
                          'grant root, then run again / Android 尚未就绪：请完成初始化、授权调试并授予 root 后重试')
    choices = {'method': method} if method == 'uninstall' else {'method': method, 'size_gib': size_gib}
    plan = backend.request('plan', serial=serial, choices=choices)
    if plan.get('confirmation_required'):
        raise DriverError(refusal(plan))
    steps = plan.get('plan') or {}
    if steps.get('wipe') is not False or steps.get('method') != method:
        raise DriverError('The backend planned to format Android data; not accepted, nothing was written / '
                          '计划会格式化 Android 数据，已拒绝，设备未做改动')
    ui.say(f"Device / 设备: {device.get('model')} ({device.get('profile')}), Android slot {device.get('slot')}")
    for line in summary(method, device, steps):
        ui.say('  ' + line)
    if ui.ask('Type yes to continue / 输入 yes 继续: ').strip().lower() != 'yes':
        ui.say('Cancelled; nothing was written / 已取消，设备未做改动')
        return 130
    backend.request('start', transaction=plan['id'], confirmed=True)
    return follow(backend, plan['id'], serial, ui)


def resume(backend, transaction, *, serial=None, ui=None):
    """Continue an unfinished operation from its record. The device may be in Android or OpenWrt,
    so the package is the verified installer the record was planned with, not a new selection."""
    ui = ui or Console()
    record = next((r for r in backend.request('list') if r.get('id') == transaction), None)
    if record is None:
        raise DriverError(f'No record {transaction} in this state folder / 状态目录中没有这条记录')
    if record.get('status') in FINISHED:
        raise DriverError(f"Record {transaction} is {record.get('status')}; nothing to continue / 该记录无需继续")
    params = {'transaction': transaction, 'path': (record.get('package') or {}).get('path')}
    if serial:
        params['serial'] = serial
    backend.request('resume', **params)
    return follow(backend, transaction, serial or '', ui)


def follow(backend, transaction, serial, ui):
    status = stage = None
    last_connect = 0.0
    reboot_offered = False
    verification_error = None
    cancelling = False
    while True:
        try:
            message = backend.event(timeout=5)
            if message and message.get('type') == 'transaction' and message.get('data', {}).get('id') == transaction:
                data = message['data']
                if (data.get('status'), data.get('stage')) != (status, stage):
                    status, stage = data.get('status'), data.get('stage')
                    ui.say(f"[{time.strftime('%H:%M:%S')}] {STAGES.get(stage, stage)} ({status})")
                if status in TERMINAL:
                    return finish(data, ui)
                details = data.get('details') or {}
                if status in WAITING and stage == 'openwrt_boot':
                    error = details.get('verification_error')
                    if error and error != verification_error:
                        verification_error = error
                        ui.say(f'OpenWrt verification: {error} / OpenWrt 校验未通过')
                        password = ui.secret('OpenWrt root password (empty if none) / OpenWrt root 密码（没有就直接回车）: ')
                        backend.request('verify_openwrt', transaction=transaction,
                                        host=details.get('host') or '192.168.77.1', password=password)
                    elif details.get('reboot_manually') and not reboot_offered:
                        reboot_offered = True
                        answer = ui.ask('OpenWrt is installed. Type yes to restart the device into it now, or '
                                        'restart it yourself / 已安装完成。输入 yes 立即重启进入 OpenWrt，'
                                        '或自行重启设备: ')
                        if answer.strip().lower() == 'yes':
                            backend.request('reboot_device', transaction=transaction)
            if backend.exited:
                raise DriverError('The installer backend stopped; run again with --resume ' + transaction +
                                  ' / 安装器后端已退出，请用 --resume 继续')
            if (status == 'waiting_device' and ':' in serial and
                    time.monotonic() - last_connect > RECONNECT_SECONDS):
                last_connect = time.monotonic()
                try:
                    backend.request('adb_connect', address=serial)
                except DriverError:
                    pass
        except KeyboardInterrupt:
            if not cancelling:
                cancelling = True
                answer = backend.request('cancel')
                ui.say('Cancellation requested; the operation stops at its next safe point. Keep the device '
                       'powered / 已请求取消，将在下一个安全点停止，请保持供电'
                       if answer.get('accepted') else 'Nothing to cancel right now / 当前没有可取消的步骤')
            else:
                ui.say('The operation is still running; closing now can leave the device half done / '
                       '操作仍在进行，现在退出可能让设备处于未完成状态')


def finish(data, ui):
    if data.get('status') == 'completed':
        result = data.get('result') or {}
        ui.say('Completed / 完成')
        if result.get('url'):
            ui.say(f"OpenWrt: {result['url']}")
        hotspot = result.get('hotspot') or {}
        if hotspot.get('ssid'):
            source = ('same password as Android / 密码与 Android 相同' if hotspot.get('source') == 'android'
                      else f"password / 密码: {hotspot.get('password', '')}")
            ui.say(f"Hotspot / 热点: {hotspot['ssid']} ({source})")
        if result.get('backup_directory'):
            ui.say(f"Backups / 备份: {result['backup_directory']}")
        return 0
    error = data.get('error') or {}
    message = error.get('message') if isinstance(error, dict) else error
    ui.say(f"{data.get('status')}: {message or ''}")
    if data.get('status') == 'failed':
        ui.say(f"Records and backups stay in the state folder; retry with --resume {data.get('id')} after "
               'fixing the cause / 记录和备份保留在状态目录中')
    return 1
