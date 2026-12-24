#!/usr/bin/env python3
"""The sign-in extension in the released system on the released kernels, in QEMU: the scenarios in fusion-portal/.

    sudo python3 openwrt/tests/fusion-portal-emulator.py --root ROOT --kernel IMAGE --extension ZIP --work DIR \\
        [--update ZIP] [--other ZIP] [--modules DIR] [--qemu 'podman run --rm -v DIR:DIR IMAGE qemu-system-aarch64'] \\
        [--jobs N] [main life more extra time wifi package beside disk cost look]

ROOT is the released root file system unpacked (mu300-openwrt.tar.gz), IMAGE a kernel's arch/arm64/boot/Image, ZIP the
built extension package; the system's own mu300-ext installs it in every scenario. The machine has veth pairs instead of a
radio, a modem and a USB cable (fusion-portal/lib.sh). Scenarios:

  main     off, on, not signed in, guest and account, IPv4 and IPv6, the fast lane and its cut, limits, time
  life     firewall reload, restart, stop and flush, a crash, settings, ports, another LAN address, off, stop
  more     what strangers and other sites may try, passwords, managing from a phone, a stand-in for another extension
  extra    other settings, IPv6 only, a crowd, frames the gate sees        time  weeks and months, wake-ups, memory
  wifi     hostapd on simulated radios, strict verification with a copied address (--modules; --env WPA=sae for WPA3)
  package  install, what a guest gets at first, update (--update: a later build), remove, install again: what stays and
           what goes
  beside   together with a published extension (--other: the Nikki package), running, with its rules
  disk     a file system that lasts: reboot, power cuts, update of the extension and of the system
  cost     instructions per forwarded packet (one processor, a clock that counts them)
  look     not a test and not in the default list: the system with LuCI at http://127.0.0.1:PORT (--port, MU300 kernel) as the
           computer on the USB cable sees it, for fusion-portal-browser.py or a look by hand; PORT+1 runs a script sent to it,
           PORT+2 is an HTTP proxy on the station c1, for a browser that has to be on the hotspot

A kernel with virtio drivers (MU300) gets a real disk for `disk` and a system update in it. The Pro kernel has no driver for
any disk QEMU offers: there an ext4 image lies over the root, and the machine hands it over on its console.

Needs root (device nodes, owners), cpio, mkfs.ext4 and qemu-system-aarch64, which emulates the processor: a scenario takes 2
to 15 minutes. Nothing outside --work and --out is written, no network and no device is used. Exit 1 if a scenario fails or
does not finish."""
import argparse
import base64
import concurrent.futures
import gzip
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent / 'fusion-portal'
SCENARIOS = ('look', 'main', 'life', 'more', 'extra', 'time', 'wifi', 'package', 'beside', 'disk', 'cost')
# the services a LAN router needs; the rest looks for a modem, a battery and buttons
SERVICES = {'boot', 'log', 'sysctl', 'system', 'rpcd', 'dnsmasq', 'firewall', 'network', 'odhcpd', 'uhttpd', 'done', 'dropbear',
            'ttyd', 'ucitrack', 'urngd', 'wpad', 'umount', 'sysfixtime', 'mu300-extensions'}
FORCED = b'earlycon=sprd_serial'      # MU300's kernel ignores the loader's command line
SECONDS = {'look': 3600, 'time': 1200, 'cost': 1500, 'more': 900, 'wifi': 1500, 'life': 700, 'disk': 600, 'beside': 900, 'extra': 900}


def run(*command, **more):
    subprocess.run([str(c) for c in command], check=True, **more)


class Machine:
    def __init__(self, args):
        self.args, self.work = args, args.work.resolve()
        self.work.mkdir(parents=True, exist_ok=True)
        args.out.mkdir(parents=True, exist_ok=True)
        self.kernel, self.append = self.work / 'Image', ''
        image = args.kernel.read_bytes()
        at = image.find(FORCED)
        self.virtio = at >= 0
        if self.virtio:       # the same kernel, only another forced command line of the same length
            old = image[at:image.index(b'\0', at)]
            new = b'console=hvc0 loglevel=4 log_buf_len=4M printk.devkmsg=on rdinit=/init panic=5 clk_ignore_unused fw_devlink=permissive'
            image = image.replace(old, new.ljust(len(old)))
        else:
            self.append = 'console=ttyAMA0 rdinit=/init loglevel=4 panic=5'
        self.kernel.write_bytes(image)
        self.root, self.base = self.work / 'root', self.work / 'base.cpio.gz'
        self.prepare()

    def prepare(self):
        """The released root with fewer services, a fixed uplink and the scenarios in /t."""
        shutil.rmtree(self.root, ignore_errors=True)
        run('cp', '-a', self.args.root, self.root)
        for link in (self.root / 'etc/rc.d').iterdir():
            if link.name[3:] not in SERVICES:
                link.unlink()
        for path in [*self.root.glob('lib/modules/*/mali*'), *self.root.glob('etc/hotplug.d/ieee80211/11-*')]:
            path.unlink()
        self.put(HERE / 'machine-init', 'init', 0o755)
        self.put(HERE / 'machine-uplink', 'etc/uci-defaults/99-zz-test', 0o755)
        (self.root / 'etc/rc.local').write_text('exec sh /t/run.sh </dev/null >$(cat /run/testconsole) 2>&1 &\nexit 0\n')
        # the last thing at a shutdown: the disk as it is then, for the kernel that has none
        self.put(HERE / 'machine-last', 'etc/init.d/zzlast', 0o755)
        (self.root / 'etc/rc.d/K99zzlast').symlink_to('../init.d/zzlast')
        for path in HERE.iterdir():
            if path.is_file() and not path.name.startswith('machine-'):
                self.put(path, 't/' + path.name, 0o644)
        for name, path in (('portal', self.args.extension), ('update', self.args.update), ('other', self.args.other)):
            if path:
                self.put(path, f't/{name}.fusion-ext.zip', 0o644)
        if self.args.modules:
            for path in self.args.modules.glob('*.ko'):
                self.put(path, 'modules/' + path.name, 0o644)
        self.pack(self.root, self.base)

    def put(self, source, target, mode):
        path = self.root / target
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(source.read_bytes())
        path.chmod(mode)

    @staticmethod
    def pack(folder, target):
        with open(target, 'wb') as out:
            find = subprocess.Popen(['find', '.'], cwd=folder, stdout=subprocess.PIPE)
            cpio = subprocess.Popen(['cpio', '-o', '-H', 'newc', '--quiet', '-R', '0:0'], cwd=folder, stdin=find.stdout, stdout=subprocess.PIPE)
            run('gzip', '-1', stdin=cpio.stdout, stdout=out)
        if find.wait() or cpio.wait():
            raise SystemExit('cpio failed')

    def boot(self, *args, **more):
        """The machine's console. Now and then it stops before its first line, when the console device comes too late: again."""
        for _ in range(3):
            text = self.once(*args, **more)
            if '\nmachine: ' in '\n' + text:
                break
        return text

    def once(self, label, initrd, seconds, extra=(), one=False):
        """Runs the machine until it stops. CUTNOW on the console pulls the plug."""
        console, monitor = self.work / f'{label}.console', self.work / f'{label}.monitor'
        for path in (console, monitor):
            path.unlink(missing_ok=True)
        console.touch()
        cpu = ['-accel', 'tcg,thread=single', '-icount', 'shift=1,sleep=off', '-smp', '1'] if one else ['-accel', 'tcg,thread=multi', '-smp', '4']
        port = ['-chardev', f'file,id=c0,path={console}']
        port += ['-device', 'virtio-serial-device', '-device', 'virtconsole,chardev=c0', '-serial', 'none'] if self.virtio else ['-serial', 'chardev:c0']
        command = self.args.qemu.split() + ['-M', 'virt,gic-version=3,virtualization=on', '-cpu', 'cortex-a76', *cpu, '-m', '2048', '-display', 'none',
                                            '-monitor', f'unix:{monitor},server=on,wait=off', '-nodefaults', '-no-reboot',
                                            '-kernel', str(self.kernel), '-initrd', str(initrd), '-append', self.append, *port, *extra]
        start = time.time()
        with open(self.work / f'{label}.qemu', 'w') as log:
            process = subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
            while process.poll() is None:
                late = time.time() - start > seconds
                if late or b'\nCUTNOW' in console.read_bytes()[-4000:]:
                    with socket.socket(socket.AF_UNIX) as s:     # no goodbye to the guest: what is on the disk is on the disk
                        s.connect(str(monitor))
                        s.sendall(b'quit\n')
                        process.wait(30)
                    if late:
                        with console.open('a') as f:
                            f.write(f'\nNOT FINISHED after {seconds} s\n')
                    break
                time.sleep(0.2)
        said = (self.work / f'{label}.qemu').read_text(errors='replace').strip()
        return console.read_text(errors='replace').replace('\r', '') + (f'\nQEMU: {said}\n' if said else '')

    def overlay(self, label, files):
        folder = self.work / f'{label}.files'
        shutil.rmtree(folder, ignore_errors=True)
        for name, content in files.items():
            path = folder / name
            path.parent.mkdir(parents=True, exist_ok=True)
            if isinstance(content, Path):
                shutil.copyfile(content, path)
            else:
                path.write_text(content)
        extra, target = self.work / f'{label}.extra.gz', self.work / f'{label}.cpio.gz'
        self.pack(folder, extra)
        with open(target, 'wb') as out:
            for part in (self.base, extra):
                with open(part, 'rb') as f:
                    shutil.copyfileobj(f, out)
        shutil.rmtree(folder)
        extra.unlink()
        return target

    def script(self, name):
        return ''.join(f'export {e}\n' for e in self.args.env) + f'. /t/{name}.sh\n'

    def scenario(self, name):
        label = f'{self.args.name}-{name}'
        if name == 'disk':
            return self.with_disk(label)
        initrd, extra = self.overlay(label, {'t/run.sh': self.script(name)}), []
        if name == 'look':
            forward = ''.join(f',hostfwd=tcp:127.0.0.1:{self.args.port + i}-:{80 + i}' for i in range(3))
            extra = ['-netdev', f'user,id=n0,restrict=on{forward}', '-device', 'virtio-net-device,netdev=n0']
        text = self.boot(label, initrd, SECONDS.get(name, 600), extra, one=name == 'cost')
        initrd.unlink()
        return text

    def with_disk(self, label):
        text, disk = '', self.work / f'{label}.img'
        disk.unlink(missing_ok=True)
        if self.virtio:
            # as on a device: the system is the directory `openwrt` of the Linux partition
            small, big = self.work / f'{label}.initrd', self.work / f'{label}.disk'
            for folder in (small, big):
                shutil.rmtree(folder, ignore_errors=True)
            (small / 'opt/mu300/bin').mkdir(parents=True)
            shutil.copy2(self.root / 'opt/mu300/bin/busybox', small / 'opt/mu300/bin/busybox')
            for module in ('virtio_console', 'virtio_blk'):
                shutil.copy2(next(self.root.glob(f'lib/modules/*/{module}.ko')), small / f'{module}.ko')
            shutil.copy2(self.root / 'init', small / 'init')
            initrd = self.work / f'{label}.cpio.gz'
            self.pack(small, initrd)
            big.mkdir()
            (self.root / 't/run.sh').write_text(self.script('disk'))
            run('cp', '-a', self.root, big / 'openwrt')
            run('tar', '-czf', big / 'mu300-openwrt-rootfs.tar.gz', '-C', self.root, '--owner=0', '--group=0', '.')
            (self.root / 't/run.sh').unlink()
            run('mkfs.ext4', '-q', '-d', big, disk, '1200M')
            shutil.rmtree(big)
            shutil.rmtree(small)
            extra = ['-drive', f'file={disk},if=none,id=d0,format=raw,cache=writethrough', '-device', 'virtio-blk-device,drive=d0']
        else:
            run('mkfs.ext4', '-q', disk, '96M')
        for phase in range(1, 8):
            if not self.virtio:
                initrd, extra = self.overlay(label, {'t/run.sh': self.script('disk'), 'disk.img': disk}), []
            part = self.boot(f'{label}{phase}', initrd, SECONDS['disk'], extra)
            handed = re.search(r'\nDISK BEGIN\n(.*?)\nDISK END\n', part, re.S)
            if handed:
                disk.write_bytes(gzip.decompress(base64.b64decode(handed[1])))
                part = part.replace(handed[1], f'({len(handed[1])} characters)')
            text += part
            if 'TEST END' in part or 'NOT FINISHED' in part or not (handed or self.virtio):
                break
        disk.unlink()
        initrd.unlink()
        return text


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--root', type=Path, required=True)
    parser.add_argument('--kernel', type=Path, required=True)
    parser.add_argument('--extension', type=Path, required=True)
    parser.add_argument('--update', type=Path)
    parser.add_argument('--other', type=Path)
    parser.add_argument('--modules', type=Path)
    parser.add_argument('--work', type=Path, required=True)
    parser.add_argument('--out', type=Path, help='the consoles go here (default: --work)')
    parser.add_argument('--name', default='run', help='starts the names of the consoles')
    parser.add_argument('--qemu', default='qemu-system-aarch64')
    parser.add_argument('--jobs', type=int, default=2)
    parser.add_argument('--port', type=int, default=18080, help='for the scenario look')
    parser.add_argument('--env', action='append', default=[], metavar='NAME=VALUE', help='for the scenario')
    parser.add_argument('scenarios', nargs='*', metavar='SCENARIO', help=' '.join(SCENARIOS))
    args = parser.parse_args()
    args.out = args.out or args.work
    if os.geteuid():
        parser.error('run it as root')
    names = args.scenarios or list(SCENARIOS[1:])
    if unknown := set(names) - set(SCENARIOS):
        parser.error(f'no such scenario: {", ".join(sorted(unknown))}')
    machine, bad = Machine(args), 0
    with concurrent.futures.ThreadPoolExecutor(args.jobs) as pool:
        for future in concurrent.futures.as_completed(jobs := {pool.submit(machine.scenario, name): name for name in names}):
            name, text = jobs[future], future.result()
            (args.out / f'{args.name}-{name}.console').write_text(text)
            passed, failed, ended = len(re.findall(r'^PASS ', text, re.M)), re.findall(r'^FAIL .*', text, re.M), 'TEST END' in text
            print(f'{args.name} {name}: {passed} passed, {len(failed)} failed' + ('' if ended else ', DID NOT FINISH'), flush=True)
            for line in failed:
                print('   ', line[:400], flush=True)
            bad += bool(failed) or not ended or not passed and name not in ('cost', 'look')
    return 1 if bad else 0


if __name__ == '__main__':
    sys.exit(main())
