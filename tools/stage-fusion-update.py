#!/usr/bin/env python3
"""Stage the device updater (fusion-update) into an image root. No downloads or device I/O.

The updater's own program and helper come with rootfs/overlay/opt/mu300; this adds the
release-verification modules it shares with the installer (installer/backend) and the allowed
release signers, and the /usr/bin command. MU300 images run it inside build-rootfs.sh, the
UMS9632 products from u30pro-package.py, so every image carries the same files.
"""
import argparse
from pathlib import Path

DESTINATION = 'opt/mu300/lib/fusion-update'
MODULES = ('fusion_signature.py', 'fusion_index.py', 'fusion_components.py', 'fusion_extensions.py', 'extension.py',
           'fusion-signers')
COMMAND = 'usr/bin/fusion-update'


def stage(root, backend):
    root, backend = Path(root), Path(backend)
    target = root / DESTINATION
    if not (target / 'fusion_update.py').is_file() or not (root / 'opt/mu300/bin/fusion-update').is_file():
        raise SystemExit('Copy rootfs/overlay/opt/mu300 into the image before staging fusion-update')
    for name in MODULES:
        data = (backend / name).read_bytes().replace(b'\r\n', b'\n')
        path = target / name
        if path.is_symlink():
            path.unlink()
        path.write_bytes(data)
        path.chmod(0o644)
    (target / 'fusion_update.py').chmod(0o755)
    (root / 'opt/mu300/bin/fusion-update').chmod(0o755)
    link = root / COMMAND
    link.parent.mkdir(parents=True, exist_ok=True)
    if link.is_symlink() or link.exists():
        link.unlink()
    link.symlink_to('/opt/mu300/bin/fusion-update')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--root', required=True)
    parser.add_argument('--backend', required=True, help='the repository installer/backend directory')
    args = parser.parse_args()
    stage(args.root, args.backend)
