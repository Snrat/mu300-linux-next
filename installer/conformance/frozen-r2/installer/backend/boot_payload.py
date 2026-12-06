"""Resolve generic and legacy MU300 boot members."""
import re
import tarfile
from pathlib import PurePosixPath


COMPONENTS = 'boot-components.bin'
COMPONENTS_PATH = 'payload/' + COMPONENTS
GENERIC = {'format': 1, 'path': COMPONENTS_PATH}


def boot_member(manifest):
    layout = manifest.get('magisk_layout', {})
    version = manifest.get('format')
    if version == 3:
        if (manifest.get('boot_payload') != GENERIC
                or layout.get(COMPONENTS) != COMPONENTS_PATH
                or 'boot-linux.img' in layout):
            raise ValueError('Invalid generic MU300 boot payload descriptor')
        checksums = manifest.get('magisk', {})
        if not re.fullmatch(r'[a-f0-9]{64}', checksums.get(COMPONENTS_PATH, '')):
            raise ValueError('Missing generic MU300 boot payload checksum')
        return COMPONENTS_PATH
    if 'boot_payload' in manifest or COMPONENTS in layout or version not in (None, 1, 2):
        raise ValueError('Unsupported MU300 boot payload format')
    return layout.get('boot-linux.img', 'boot-linux.img')


def audit_public_rootfs(stream):
    """Reject device content at release assembly, before distributing the ZIP."""
    with tarfile.open(fileobj=stream, mode='r|gz') as archive:
        for row in archive:
            parts = PurePosixPath(row.name.removeprefix('./')).parts
            name = '/'.join(parts)
            if (name == 'opt/mu300/android' or name.startswith('opt/mu300/android/')
                    or name == 'opt/mu300/vendor/u30pro' or name.startswith('opt/mu300/vendor/u30pro/')
                    or name.startswith('odm/firmware/aic8800/')
                    or name.startswith(('lib/firmware/wcnmodem','lib/firmware/gnssmodem',
                                        'lib/firmware/wifi_board_config','lib/firmware/bt_configure'))):
                raise ValueError('Generic rootfs contains device vendor data: ' + name)
