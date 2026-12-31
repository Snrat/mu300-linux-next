#!/usr/bin/python3
# SPDX-License-Identifier: MIT
"""Explicit board transport setup, called only when Bluetooth is requested."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import time

from core import Invalid, address, atomic_json
from hci import aic_address

PLATFORM = Path('/etc/unisoc-bluetooth/platform')
TTY = {'mu300-pcie': '/dev/ttyBT0', 'u30pro-aic-uart': '/dev/ttyS0'}

def unblock_adapter(name, sysfs=Path('/sys/class/bluetooth')):
    if not name or not name.startswith('hci') or not name[3:].isdigit():
        raise Invalid('invalid_adapter')
    for entry in (Path(sysfs)/name).glob('rfkill*'):
        if (entry/'type').read_text().strip() != 'bluetooth':
            continue
        if (entry/'hard').read_text().strip() != '0':
            raise Invalid('bluetooth_hard_blocked')
        if (entry/'soft').read_text().strip() != '0':
            (entry/'soft').write_text('0\n')

def run(*args):
    subprocess.run(args, check=True, timeout=15)

def board_rfkill(sysfs):
    # The adapters have switches of their own, named after them.
    return [p for p in Path(sysfs).glob('rfkill*')
            if (p/'type').read_text().strip() == 'bluetooth'
            and (p/'name').read_text().strip() == 'bluetooth']

def rfkill_set(entry, blocked):
    state = '1' if blocked else '0'
    (entry/'soft').write_text(state + '\n')
    # The kernel does not report a driver that refused; it takes the state back.
    if (entry/'soft').read_text().strip() != state:
        raise Invalid('bluetooth_power_off_refused' if blocked else 'bluetooth_power_on_failed')

def rfkill_unblock(sysfs='/sys/class/rfkill'):
    candidates = board_rfkill(sysfs)
    if len(candidates) != 1:
        raise Invalid('board_bluetooth_rfkill_missing_or_ambiguous')
    if (candidates[0]/'hard').read_text().strip() != '0':
        raise Invalid('bluetooth_hard_blocked')
    rfkill_set(candidates[0], False)

def attachers(tty, proc='/proc'):
    """btattach on the board's tty, also one that is just ending (it has no command line any more)."""
    found = []
    for entry in Path(proc).glob('[0-9]*'):
        try:
            if (entry/'comm').read_bytes().strip() == b'btattach':   # a name can be cut within a character
                words = (entry/'cmdline').read_bytes().split(b'\0')
                if words == [b''] or tty.encode() in words:
                    found.append(int(entry.name))
        except (FileNotFoundError, ProcessLookupError):
            pass
    return found

def wait_ended(pid, seconds):
    try:
        process = os.pidfd_open(pid)
    except ProcessLookupError:
        return
    try:
        # Readable once the process has closed its files, so the driver has let go of the tty as well.
        if not select.select([process], [], [], seconds)[0]:
            raise Invalid('bluetooth_transport_stop_timed_out')
    finally:
        os.close(process)

def release(profile=None, sysfs='/sys/class/rfkill', proc='/proc', seconds=10):
    """The counterpart of prepare(): give up Bluetooth's share of the combo chip's power. The chip goes off when Wi-Fi
    does not use it either. Never with the tty still open: the drivers do not expect to lose the power under it. A
    board that was never started has nothing to give up."""
    tty = TTY.get(profile or PLATFORM.read_text().strip())
    if tty is None:
        raise Invalid('unknown_bluetooth_platform')
    entries = [e for e in board_rfkill(sysfs) if (e/'soft').read_text().strip() == '0']
    if len(entries) > 1:
        raise Invalid('board_bluetooth_rfkill_missing_or_ambiguous')
    if entries:
        for pid in attachers(tty, proc):
            wait_ended(pid, seconds)
        rfkill_set(entries[0], True)

def controller_address(profile):
    # Preserve existing addresses; do not derive a shared value from an absent machine-id.
    override = Path('/etc/mu300/bluetooth.conf')
    if override.exists():
        for line in override.read_text().splitlines():
            if line.startswith('BDADDR='):
                return address(line[7:].strip())
    legacy = Path('/var/lib/mu300/bdaddr')
    state = Path('/etc/unisoc-bluetooth/address.json')
    if state.exists():
        return address(json.loads(state.read_text())['address'])
    if profile == 'mu300-pcie' and legacy.exists():
        mac = address(legacy.read_text().strip())
    else:
        raw = bytearray(os.urandom(6))
        raw[0] = (raw[0] | 2) & 0xfe
        mac = ':'.join(f'{value:02X}' for value in raw)
    atomic_json(state, {'address': mac})
    return mac

def prepare(profile):
    if profile == 'mu300-pcie':
        run('/sbin/modprobe', 'wcn_bsp')
        run('/sbin/modprobe', 'sprdbt_tty')
        for _ in range(20):
            if Path(TTY[profile]).exists():
                break
            time.sleep(.1)
        if not Path(TTY[profile]).exists():
            raise Invalid('bluetooth_tty_missing')
        rfkill_unblock()
        run('/opt/mu300/bin/mu300-bt-init', '-d', TTY[profile],
            '-p', '/usr/lib/firmware/bt_configure_pskey.ini',
            '-r', '/usr/lib/firmware/bt_configure_rf.ini', '-a', controller_address(profile))
    elif profile == 'u30pro-aic-uart':
        run('/sbin/modprobe', 'aic8800_bsp')
        run('/sbin/modprobe', 'aic_bt_rfkill')
        if not Path(TTY[profile]).exists():
            raise Invalid('bluetooth_uart_missing')
        rfkill_unblock()
        aic_address(TTY[profile], controller_address(profile))
    else:
        raise Invalid('unknown_bluetooth_platform')

if __name__ == '__main__':
    try:
        prepare(PLATFORM.read_text().strip())
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print('Bluetooth transport: ' + str(error), file=sys.stderr)
        sys.exit(1)
