"""Source-owned build assets; no neighbouring firmware checkout is required."""
from pathlib import Path

HERE = Path(__file__).resolve().parent
ASSETS = {
    # The boot codec (format 3 generic boot, LZ4/cpio, UMS9632 native images) and its optional native LZ4 decoder.
    'boot.py': HERE / 'runtime/luci-app-unisoc-ota/root/usr/lib/unisoc-ota/boot.py',
    'lz4raw-aarch64.so': HERE / 'ota-native/lz4raw-aarch64.so',
    'build.json': HERE / 'ota-native/build.json',
    'storage-e5.sh': HERE / 'runtime/storage-e5.sh',
    'storage-mu300.sh': HERE / 'runtime/storage-mu300.sh',
}


def asset(name):
    path = ASSETS[name]
    if not path.is_file():
        raise ValueError('Missing source-owned installer asset: ' + name)
    return path
