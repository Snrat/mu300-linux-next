#!/usr/bin/env python3
"""Compatibility entry into the in-tree installer (OpenWrt Tools) at installer/."""
from pathlib import Path
import runpy
import sys

_SHARED = Path(__file__).resolve().parents[1] / 'installer'
_SOURCE = _SHARED / 'build-release-index.py'
if not _SOURCE.is_file():
    raise RuntimeError('installer/ is missing from this checkout / 当前检出缺少 installer/ 目录')
sys.path.insert(0,str(_SHARED))
_exports = runpy.run_path(str(_SOURCE),run_name='__main__' if __name__=='__main__' else 'openwrt_tools_entry')
globals().update({key:value for key,value in _exports.items() if not key.startswith('__')})
