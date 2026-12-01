#!/usr/bin/env python3
"""MU300 desktop installer. The ZIP's original Magisk deployment is independent."""
import argparse
from contextlib import contextmanager
import getpass
import hashlib
import importlib.util
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import secrets
import shlex
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
import uuid
import zlib
GUI = None  # Optional structured observer for the shared Tauri backend.

class Outcome:
    def __init__(self,state,message,next_step=''):
        self.state=state;self.message=message;self.next_step=next_step

class InstallerCancelled(Exception):
    pass

def display_outcome(result,elapsed):
    labels={'success':'SUCCESS / 成功','pending':'NEXT STEP REQUIRED / 仍需下一步',
            'checked':'CHECK PASSED / 校验通过','failure':'FAILED / 失败','cancelled':'CANCELLED / 已取消'}
    print('\n'+'='*56)
    print('['+labels[result.state]+'] '+result.message)
    if result.next_step:print('Next / 下一步: '+result.next_step)
    for line in hotspot_lines(HOTSPOT_PLAN):print(line)
    print(f'Elapsed / 总耗时: {int(elapsed)} s',flush=True)

def run_cli(argv=None):
    argv=list(sys.argv[1:] if argv is None else argv)
    started=time.monotonic();code=0;result=None
    try:
        result=main(argv)
        if not isinstance(result,Outcome):raise RuntimeError('Operation returned without a completion status')
    except (InstallerCancelled,KeyboardInterrupt):
        result=Outcome('cancelled','Operation cancelled / 操作已取消。');code=130
    except Exception as exc:
        result=Outcome('failure',str(exc).strip() or type(exc).__name__);code=1
    except SystemExit as exc:
        code=exc.code if isinstance(exc.code,int) else 1
        # argparse exits with a number after printing its own message; a helper's sys.exit('text') says why.
        if isinstance(exc.code,str) and exc.code.strip():result=Outcome('failure',exc.code.strip())
        elif code:result=Outcome('failure','Invalid arguments / 命令行参数无效。')
    if result is not None:display_outcome(result,time.monotonic()-started)
    interactive=sys.stdin is not None and sys.stdin.isatty()
    if '--no-pause' not in argv and ('--pause' in argv or interactive):
        try:input('\nPress Enter to exit / 按回车退出… ')
        except (EOFError,KeyboardInterrupt):pass
    return code

def digest(path):
    h=hashlib.sha256()
    with open(path,'rb') as f:
        for b in iter(lambda:f.read(1048576),b''): h.update(b)
    return h.hexdigest()

def payload_file(root,name):
    # Legacy previews had the Magisk payload at the top level.
    metadata=Path(root)/'desktop/manifest.json'
    layout=json.loads(metadata.read_text()).get('magisk_layout',{}) if metadata.is_file() else {}
    return Path(root)/layout.get(name,name)

def public_rootfs(source,target):
    # One shared rootfs in the ZIP. Desktop paths filter this on the computer,
    # so installation/update never uses the build machine's modem runtime.
    start=last=time.monotonic()
    with tarfile.open(source,'r:gz') as src, tarfile.open(target,'w:gz',compresslevel=6) as dst:
        for member in src:
            name=PurePosixPath(member.name.removeprefix('./'))
            if name.is_absolute() or '..' in name.parts:raise ValueError('unsafe rootfs path')
            n=str(name)
            if n=='opt/mu300/android' or n.startswith('opt/mu300/android/'):continue
            if n=='opt/mu300/vendor' or n.startswith('opt/mu300/vendor/'):continue
            if n.startswith('lib/firmware/') and not (n.startswith('lib/firmware/rtl_nic/') or n in ('lib/firmware/regulatory.db','lib/firmware/regulatory.db.p7s')):continue
            dst.addfile(member,src.extractfile(member) if member.isfile() else None)
            now=time.monotonic()
            if now-last>=2:
                print(f'  Preparing shared rootfs / 正在准备共享系统包… {int(now-start)} s',flush=True)
                last=now

@contextmanager
def payload_rootfs(root,tf=False):
    source=payload_file(root,'mu300-openwrt.tar.gz')
    marker = root/'desktop/manifest.json'
    if tf or (marker.is_file() and json.loads(marker.read_text()).get('format') == 3):
        yield source
        return
    print('Preparing shared rootfs / 准备共享系统包，剔除构建机固件…',flush=True)
    start=time.monotonic()
    with tempfile.TemporaryDirectory(prefix='mu300 rootfs ') as temp:
        target=Path(temp)/'rootfs.tar.gz'
        public_rootfs(source,target)
        print(f'  Rootfs ready / 系统包准备完成: {time.monotonic()-start:.1f} s',flush=True)
        yield target

def package_root():
    if Path(__file__).name == 'OpenWrt-Installer.py':
        return Path(__file__).resolve().parent
    here=Path(sys.executable if getattr(sys,'frozen',False) else __file__).resolve().parent
    return here.parent if here.name=='desktop' else here

def module(root):
    spec=importlib.util.spec_from_file_location('desktop_boot_image',root/'desktop/boot_image.py')
    m=importlib.util.module_from_spec(spec);spec.loader.exec_module(m);return m

def verify(root):
    m=json.loads((root/'desktop/manifest.json').read_text())
    for n,h in {**m['magisk'],**m['desktop']}.items():
        p=(root/n).resolve()
        if not p.is_relative_to(root.resolve()) or not p.is_file() or digest(p)!=h:
            raise ValueError('Package checksum failed: '+n)
    return m

def confirm(message):
    if GUI:
        GUI.ctx.boundary()
        return
    print('\n'+message)
    if input('Type yes to continue / 输入 yes 继续: ').strip()!='yes': raise InstallerCancelled()

def image_size(text, maximum):
    try: size=float(text)
    except ValueError: raise ValueError('Image size must be a number in GiB') from None
    if not (2<=size<=maximum/1024): raise ValueError(f'Choose 2–{maximum/1024:.2f} GiB')
    return int(size*1024)//4*4

def allocation(before, part_mib):
    need=part_mib*2048
    target=(before-need)//2048*2048
    if target<4194304 or need<4194304: raise ValueError('At least 2 GiB is required for each system')
    return target,need

# This script is loaded from the package before Adapter can bind package_root.
# A frozen host's sys.executable is tools/backend, not this external script's
# directory. Resolve sibling resources from __file__ in both host modes.
_entry_path = Path(__file__).resolve()
_support = _entry_path.parent
if _entry_path.name == 'OpenWrt-Installer.py':
    _support = _support/'desktop'
elif not (_support/'gpt.py').is_file():
    _support = _support.parent/'installer/backend'
_gpt_path = _support/'gpt.py'
_spec=importlib.util.spec_from_file_location('mu300_storage_gpt',_gpt_path)
_gpt=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_gpt)
gpt_backup_layout=_gpt.gpt_backup_layout
gpt_space=_gpt.gpt_space
gpt_add_root=_gpt.gpt_add_root
free_root_range=_gpt.free_root_range
_storage_path = _gpt_path.with_name('storage.py')
_spec=importlib.util.spec_from_file_location('mu300_storage',_storage_path)
_storage=importlib.util.module_from_spec(_spec);_spec.loader.exec_module(_storage)

# Extension packages (docs/EXTENSIONS.zh-CN.md), only with --extension FILE: checked here with installer/backend's
# extension.py, their signature with fusion_signature.py and the release signers (fusion-signers) next to it,
# offered per mutually exclusive group (default: none), and the selected files are placed unchanged in the image's
# /etc/mu300/extensions/pending/. OpenWrt's own mu300-ext installs them at first boot; nothing of them is unpacked or
# run on Android. Without --extension nothing here runs or prints.
EXTENSION_PENDING='etc/mu300/extensions/pending'

def extension_library():
    spec=importlib.util.spec_from_file_location('mu300_extension',_gpt_path.with_name('extension.py'))
    m=importlib.util.module_from_spec(spec);sys.modules[spec.name]=m;spec.loader.exec_module(m);return m

def extension_origin(lib,ext,allow_unsigned):
    """The signer of an imported package, or None for an unsigned one --allow-unsigned-extension allowed."""
    spec=importlib.util.spec_from_file_location('mu300_fusion_signature',_gpt_path.with_name('fusion_signature.py'))
    sign=importlib.util.module_from_spec(spec);spec.loader.exec_module(sign)
    signers=_gpt_path.with_name('fusion-signers').read_text(encoding='utf-8')
    return lib.check_origin(ext,signers,sign.verify,allow_unsigned,flag='--allow-unsigned-extension')

def payload_target(root):
    """(OpenWrt version, apk architecture, platform) of the package's OpenWrt payload, read as mu300-ext reads them
    on the device: etc/openwrt_release, etc/apk/arch, etc/mu300/platform (u30pro: ums9632; none: MU300, ums9620)."""
    found={}
    with tarfile.open(payload_file(root,'mu300-openwrt.tar.gz'),'r:gz') as tar:
        for member in tar:
            name=member.name.removeprefix('./')
            if name in ('etc/openwrt_release','etc/apk/arch','etc/mu300/platform') and member.isfile() and member.size<65536:
                found[name]=tar.extractfile(member).read().decode('utf-8','replace')
    release=re.search(r"^DISTRIB_RELEASE='([^']*)'",found.get('etc/openwrt_release',''),re.M)
    arch=(found.get('etc/apk/arch','').splitlines() or [''])[0].strip()
    if not release or not release[1] or not arch:
        raise ValueError('The OpenWrt payload has no version or package architecture / OpenWrt 载荷缺少版本或软件包架构')
    marker=found.get('etc/mu300/platform')
    if marker is not None and marker.strip()!='u30pro':
        raise ValueError('Unknown platform marker in the OpenWrt payload / OpenWrt 载荷的平台标记无法识别: '+marker.strip())
    return release[1],arch,'ums9632' if marker is not None else 'ums9620'

def extension_label(ext):
    return f'{ext.name} {ext.version} ({ext.payload_bytes/1048576:.1f} MiB)'

def import_extensions(lib,files,target):
    """Load and check every file; the id must be unique. Returns [(Extension, file sha256)]."""
    loaded=[]
    for name in files:
        path=Path(name).expanduser().resolve()
        ext=lib.load_extension(path)
        lib.check_compatibility(ext,*target)
        if any(e.id==ext.id for e,_ in loaded):
            raise lib.ExtensionConflict(f'"{ext.name}" was imported more than once / "{ext.name}" 被重复导入')
        loaded.append((ext,digest(path)))
    return loaded

def choose_extensions(args,root):
    """Import the --extension files and ask, per mutually exclusive group, which to install. Default: none."""
    if not getattr(args,'extension',None):return []
    lib=extension_library()
    loaded=import_extensions(lib,args.extension,payload_target(root))
    for ext,_ in loaded:
        signer=extension_origin(lib,ext,getattr(args,'allow_unsigned_extension',False))
        if signer:print(f'{ext.name} {ext.version}: signed by / 签名者: {signer}')
        else:print(f'{ext.name} {ext.version}: not signed, integrity checked only (--allow-unsigned-extension) / '
                   '未签名，只校验了完整性')
    asked=set();chosen=[]
    for ext,checksum in loaded:
        if ext.group in asked:continue
        members=[(e,c) for e,c in loaded if ext.group and e.group==ext.group] or [(ext,checksum)]
        if ext.group:asked.add(ext.group)
        if len(members)==1:
            answer=input(f'Install the extension {extension_label(ext)}? / 安装扩展 {ext.name}？[no]: ').strip().lower()
            if answer in ('y','yes'):chosen.append(members[0])
            elif answer not in ('','n','no'):raise ValueError('Answer yes or no / 请回答 yes 或 no')
            continue
        print(f'Extensions of the group "{ext.group}": at most one can be installed / 互斥组 "{ext.group}" 的扩展最多选一个:')
        print('  0 None / 不安装')
        for number,(e,_) in enumerate(members,1):print(f'  {number} {extension_label(e)}')
        answer=input('Choose / 选择 [0]: ').strip() or '0'
        if not answer.isdigit() or not 0<=int(answer)<=len(members):raise ValueError('Invalid choice / 选择无效')
        if int(answer):chosen.append(members[int(answer)-1])
    lib.check_groups([e for e,_ in chosen])
    for ext,_ in chosen:
        print(f'Extension selected; OpenWrt installs it at first boot / 已选扩展，OpenWrt 首次开机时安装: {extension_label(ext)}')
    if not chosen:print('No extension selected / 未选择扩展包')
    return chosen

def extension_records(selected):
    """What the transaction keeps of the selection: id, version, manifest and file hashes, and the file."""
    return [dict(ext.record(),file=str(ext.path),sha256=checksum) for ext,checksum in selected]

def staged_extensions(selected):
    """[(file, name in the image, sha256)]: <id>-<version>.fusion-ext.zip, each still the file that was checked."""
    rows=[]
    for ext,checksum in selected:
        if digest(ext.path)!=checksum:
            raise ValueError(f'{ext.path} changed after it was imported / 导入后扩展包文件已改变')
        rows.append((Path(ext.path),f'{ext.id}-{ext.version}.fusion-ext.zip',checksum))
    return rows

def resume_extensions(args,recorded):
    """The selection a prepared installation recorded, from the same files (or --extension giving them again)."""
    if not recorded:return getattr(args,'extensions',[]) or []
    if getattr(args,'extension',None):
        selected=getattr(args,'extensions',[])
    else:
        lib=extension_library()
        missing=[r['file'] for r in recorded if not Path(r['file']).is_file()]
        if missing:raise ValueError('The extension packages chosen for this installation are missing; give them again with --extension FILE / '
                                    '本次安装所选的扩展包文件不见了，请用 --extension FILE 重新给出: '+', '.join(missing))
        selected=[(lib.load_extension(r['file']),digest(r['file'])) for r in recorded]
    if sorted((e.id,e.manifest_sha256) for e,_ in selected)!=sorted((r['id'],r['manifest_sha256']) for r in recorded):
        raise ValueError('The extension packages differ from those chosen for this installation / 扩展包与本次安装所选的不一致')
    return selected

def encrypted(properties, source, raw_magic):
    # FBE can have a perfectly readable filesystem superblock. A filesystem
    # signature alone never grants permission to preserve encrypted files.
    if properties.get('state')=='encrypted' or properties.get('type') in ('file','block') or '/dm-' in source or '/mapper/' in source:
        return True
    if properties.get('state')=='unencrypted' and raw_magic in ('1020f5f2','53ef'): return False
    raise ValueError('Encryption state is unknown; refusing a preserving shrink')

def android_profile(model,platform=''):
    names=[s.strip().upper() for s in model.splitlines()]
    if 'MU5352' in names:
        if names!=['MU5352','MU5352'] or platform.strip()!='ums9620':
            raise ValueError('M3 requires MU5352 / MU5352 and the UMS9620 platform')
        return 'u30air'
    if 'MU3356' in names or 'F50PRO' in names or 'F50 PRO' in names:
        if platform.strip()!='ums9632':raise ValueError('F50 Pro requires the UMS9632 platform')
        return 'f50pro'
    if any(n in ('MU5358','MU5358D','MU5358E') for n in names) or 'U30PRO' in names or 'U30 PRO' in names:
        return 'u30pro'
    if 'MU3351' in names or 'V50' in names:
        if 'MU3351' not in names or 'V50' not in names or platform.strip()!='ums9620':
            raise ValueError('V50 requires product MU3351 and the UMS9620 platform')
        return 'v50'
    if re.search(r'U30.?Air',model,re.I):return 'u30air'
    if re.search(r'MU300|F50',model,re.I):return 'f50'
    raise ValueError('Not a supported MU300/F50/V50/U30Air: '+model)

def env(values):
    return ''.join(k+'='+shlex.quote(str(v))+'\n' for k,v in values.items())

# The default hotspot (the user decided): Android's own hotspot name and password when they can be read; otherwise
# <ModelName>-<last 4 hex digits of the wlan0 MAC> and a random 12-character password. ModelName is what the device
# derives itself (rootfs lib/model-name.sh); an explicit name and password always win. The host decides here, so the
# installer knows what the hotspot will be called and can show a generated password at the end.
HOTSPOT_KEY_CHARS=''.join(c for c in 'ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789' if c not in 'IOl01')  # as hotspot-start
HOTSPOT_MODELS={'f50':'F50','v50':'V50','u30air':'U30Air','u30pro':'U30Pro','f50pro':'F50Pro'}
HOTSPOT_PLAN=None  # what the last settings() chose; display_outcome() shows it
ANDROID_SOFTAP_SSID=r"""X=/data/misc/apexdata/com.android.wifi/WifiConfigStoreSoftAp.xml
ssid=$(sed -n 's/.*<string name="WifiSsid">&quot;\(.*\)&quot;<\/string>.*/\1/p; s/.*<string name="WifiSsid">\([^&<]*\)<\/string>.*/\1/p' $X 2>/dev/null | head -1)
psk=$(sed -n 's/.*<string name="Passphrase">\(.*\)<\/string>.*/\1/p' $X 2>/dev/null | head -1 | sed "s/&amp;/\&/g; s/&lt;/</g; s/&gt;/>/g; s/&quot;/\"/g; s/&apos;/'/g")
[ -n "$ssid" ] && [ ${#psk} -ge 8 ] && printf '%s' "$ssid"
true"""

def hotspot_key():
    return ''.join(secrets.choice(HOTSPOT_KEY_CHARS) for _ in range(12))

def hotspot_model(profile,model=''):
    """(ModelName, device-model marker) for an Android profile: M3 is the MU5352 variant of the U30 Air board."""
    if profile not in HOTSPOT_MODELS:raise ValueError('No hotspot model name for profile '+str(profile))
    if profile=='u30air' and 'MU5352' in {line.strip().upper() for line in model.splitlines()}:return 'M3','m3'
    return HOTSPOT_MODELS[profile],''

def android_hotspot_ssid(a):
    """The name of Android's hotspot when the device-side import can use it (name and a password of 8+ characters), else ''.
    Only the name leaves the device; the importing scripts read the password themselves."""
    return a.shell(ANDROID_SOFTAP_SSID).strip()

def android_wlan_mac4(a):
    """The last 4 hex digits of Android's wlan0 MAC in upper case, '' when it cannot be read."""
    mac=a.shell('cat /sys/class/net/wlan0/address 2>/dev/null; true').strip().lower()
    return mac.replace(':','')[-4:].upper() if re.fullmatch(r'([0-9a-f]{2}:){5}[0-9a-f]{2}',mac) else ''

def hotspot_plan(a,args,ssid='',key=''):
    """Decide the hotspot of this installation: dict(source user|android|generated, ssid, key, generated, model, marker).

    user: the given name and password. android: nothing is sent, the device imports Android's hotspot.
    generated: key is a new password (args.wifi_key when it already has the right form: a resumed installation keeps
    the one it showed), ssid is <ModelName>-<MAC4> with the MAC Android reports - the Linux wlan0 shares its chip -
    or, when Android shows no MAC, '' and the first boot names it from the Linux MAC (ssid_pattern says how)."""
    name,marker=hotspot_model(a.profile,a.model) if a is not None else ('','')
    if ssid:return dict(source='user',ssid=ssid,key=key,generated=False,model=name,marker=marker)
    if a is None:raise ValueError('An Android device is needed to plan the default hotspot')
    imported=android_hotspot_ssid(a)
    if imported:return dict(source='android',ssid=imported,key='',generated=False,model=name,marker=marker)
    mac4=android_wlan_mac4(a)
    key=getattr(args,'wifi_key','') or ''
    if not re.fullmatch('['+HOTSPOT_KEY_CHARS+']{12}',key):key=hotspot_key()
    return dict(source='generated',ssid=name+'-'+mac4 if mac4 else '',ssid_pattern=name+'-<MAC4>',key=key,generated=True,model=name,marker=marker)

def hotspot_lines(plan):
    """The summary shown when an installation ends (CLI and GUI); the password only for one the installer generated."""
    if plan is None:return []
    if plan['source']=='android':
        return ['Hotspot / 热点: imported from Android: '+plan['ssid']+' (same password as Android) / 已导入 Android 热点，密码与 Android 相同']
    if plan['source']=='user':
        return ['Hotspot / 热点: '+plan['ssid']+' (the name and password you entered) / 您输入的名称和密码']
    ssid=plan['ssid'] or plan['ssid_pattern']+' (the last 4 hex digits of the wlan0 MAC, set at first boot / 首次开机按 wlan0 MAC 末四位确定)'
    return ['Hotspot / 热点: generated, no usable Android hotspot / 未能导入 Android 热点，已生成',
            '  SSID: '+ssid,'  Password / 密码: '+plan['key']]

def settings(args, image_mib, mode, kernel, a=None):
    global HOTSPOT_PLAN
    ssid='' if GUI else input('Hotspot name / 热点名称 [import Android]: ').strip()
    key=input('Hotspot key / 热点密码 (visible / 明文输入): ') if ssid else ''
    if ssid and (len(ssid.encode())>32 or '\n' in ssid or '\r' in ssid): raise ValueError('SSID must be 1–32 UTF-8 bytes')
    if ssid and (not 8<=len(key)<=63 or any(ord(c)<32 or ord(c)>126 for c in key)): raise ValueError('Wi-Fi key must be 8–63 ASCII characters')
    plan=hotspot_plan(a,args,ssid,key)
    HOTSPOT_PLAN=plan
    if GUI and hasattr(GUI,'note_hotspot'):GUI.note_hotspot(plan)
    apn='' if GUI else input('APN [SIM default / SIM 默认]: ').strip()
    if apn and not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9.-]{0,99}',apn):raise ValueError('Invalid APN')
    sent=plan['source']!='android'
    return env({'IMAGE_MIB':image_mib,'DESKTOP_MODE':mode,'KERNEL':kernel,'SSID':plan['ssid'] if sent else '','WIFI_KEY':plan['key'] if sent else '',
                'DEVICE_MODEL':plan['marker'],'APN':apn,'PWHASH':'','GROW_FS':int(getattr(args,'grow_fs',True))})

class Android:
    def __init__(self,args):
        self.args=args
        bundled=package_root()/('tools/adb.exe' if sys.platform=='win32' else
                                'tools/macos/adb' if sys.platform=='darwin' else 'tools/adb')
        self.adb=args.adb or (str(bundled) if bundled.is_file() else shutil.which('adb')) or str(bundled)
        listing=self.call('devices','-l').decode(errors='replace')
        serials=[l.split()[0] for l in listing.splitlines() if len(l.split())>=2 and l.split()[1]=='device']
        if args.serial: self.serial=args.serial
        elif len(serials)==1: self.serial=serials[0]
        elif len(serials)>1 and sys.stdin.isatty() and not GUI:
            for index,serial in enumerate(serials,1):print(f'  {index}. Device / 设备 ••••{serial[-4:]}')
            selected=input('Select device number / 选择设备编号: ').strip()
            if not selected.isdigit() or not 1<=int(selected)<=len(serials):raise ValueError('Invalid device number; use --serial SERIAL')
            self.serial=serials[int(selected)-1]
        else: raise ValueError('Specify --serial; expected one online Android device: '+repr(serials))
        if self.serial not in serials: raise ValueError('Android is not online: '+self.serial)
        if sys.platform=='win32' and not GUI:
            helper=package_root()/'desktop/windows_mtp.py'
            if helper.is_file():
                spec=importlib.util.spec_from_file_location('_mu300_windows_mtp',helper)
                module=importlib.util.module_from_spec(spec);spec.loader.exec_module(module)
                entries=[]
                for line in listing.splitlines():
                    values=line.split()
                    if len(values)>=2 and values[0]==self.serial:
                        entries.append({'serial':self.serial,'wireless':':' in self.serial,
                                        'label':next((v[6:] for v in values[2:] if v.startswith('model:')),'')})
                module.prepare_devices(entries)
        if self.shell('id -u',root=False).strip()=='0': self.su=False
        else:
            self.su=True
            if self.shell('id -u').strip()!='0': raise ValueError('Grant the Android su permission and retry')
        model=self.shell('getprop ro.product.model; getprop ro.product.device')
        self.profile=android_profile(model,self.shell('getprop ro.board.platform').strip())
        self.model=model.strip();self.slot=self.shell('getprop ro.boot.slot_suffix').strip().removeprefix('_')
        if self.slot not in ('a','b'): raise ValueError('Cannot identify Android slot')
        self.linux='b' if self.slot=='a' else 'a'
        self.p='/data/local/tmp/mu300-desktop-'+secrets.token_hex(6)
        self.t=self.p+'/work';self.bb=self.p+'/busybox'
        if not getattr(args,'probe',False):
            self.shell('mkdir -p '+self.t+'; chown 2000:2000 '+self.p+' '+self.t+'; chmod 700 '+self.p)

    def call(self,*args,timeout=1800,serial=None):
        cmd=[self.adb]
        selected=serial if serial is not None else getattr(self,'serial',None)
        if selected:cmd+=['-s',selected]
        proc=subprocess.Popen(cmd+list(args),stdout=subprocess.PIPE,stderr=subprocess.PIPE,
            **({'creationflags':subprocess.CREATE_NO_WINDOW} if os.name=='nt' else {}))
        start=time.monotonic()
        while True:
            try: out,err=proc.communicate(timeout=min(10,timeout));break
            except subprocess.TimeoutExpired:
                if time.monotonic()-start>timeout:
                    proc.kill();proc.communicate();raise TimeoutError('ADB operation timed out; do not retry a storage write blindly')
                print(f'  Working / 正在执行… {int(time.monotonic()-start)} s',flush=True)
        if proc.returncode:
            message=(err.decode(errors='replace')+'\n'+out.decode(errors='replace')).strip()
            raise RuntimeError(message or f'ADB {args[0]} failed, exit {proc.returncode}; check the device connection')
        return out

    def reboot(self):
        if GUI:GUI.reboot()
        # The ADB reboot service acknowledges the request before shutting down;
        # a root shell may disconnect before it can return an exit status.
        try:self.call('reboot',timeout=30)
        except (RuntimeError,ConnectionError,EOFError):
            if not GUI:raise
        print('Reboot request sent / 已发送重启请求。')

    def shell(self,script,root=True,timeout=1800):
        # adb shell has an additional remote shell layer; quote its entire
        # command. No host shell is used and user input never becomes code.
        cmd='su -c '+shlex.quote(script) if root and self.su else 'sh -c '+shlex.quote(script)
        text=self.call('shell',cmd,timeout=timeout).decode('utf-8',errors='replace').replace('\r','')
        return text

    def push(self,path,name):
        remote=self.p+'/'+name
        parent=shlex.quote(str(Path(remote).parent).replace('\\','/'))
        # adb push runs as Android shell even when su is available. Private
        # staging belongs to shell; root remains able to consume it.
        self.shell('mkdir -p '+parent+'; chown 2000:2000 '+parent+'; chmod 700 '+parent)
        if GUI:
            GUI.push(self.call,self.shell,path,remote)
            return remote
        self.call('push',str(path),remote)
        want=digest(path)
        got=self.shell('sha256sum '+shlex.quote(remote)).split()[0]
        if got!=want:raise ValueError('Upload checksum failed: '+name)
        return remote

    def put(self,data,name):
        with tempfile.TemporaryDirectory() as t:
            p=Path(t)/'upload';p.write_bytes(data.encode() if isinstance(data,str) else data)
            return self.push(p,name)

    def download(self,command,destination,expected_size=None):
        helper=package_root()/'desktop/binary_io.py'
        spec=importlib.util.spec_from_file_location('desktop_binary_io',helper)
        binary=importlib.util.module_from_spec(spec);spec.loader.exec_module(binary)
        # Native container backups also run through this portable entry on
        # Windows/macOS and embedded Android ADB. Keep the transfer budget here
        # so slow links do not inherit the small shared metadata-read timeout.
        def transfer(*args, **kwargs):
            if args and args[0] == 'pull':
                kwargs['timeout'] = max(888, kwargs.get('timeout', 0))
            return self.call(*args, **kwargs)
        return binary.pull_binary(transfer,self.shell,command,destination,expected_size)

    def read(self,command,expected_size=None):
        with tempfile.TemporaryDirectory() as temp:
            local=Path(temp)/'read.bin'
            self.download(command,local,expected_size)
            return local.read_bytes()

    def run(self,body,effect=None):
        if GUI and effect:
            GUI.stage('transfer_install')
            return GUI.action(effect,lambda:self.run(body))
        script='#!/system/bin/sh\nset -eu\nP='+self.p+'\nT='+self.t+'\nBB='+self.bb+'\nexport MU300_PAYLOAD_DIR=$P MU300_INSTALL_TMP=$T MU300_BUSYBOX=$BB MU300_KEEP_PAYLOAD=1\nmkdir -p "$T/bin"\n"$BB" --install -s "$T/bin"\nexport PATH="$T/bin:$PATH"\n'+body+'\n'
        if getattr(self, 'vendor_checksum', None):
            # The rootfs/TF helper consumes the same verified private staging tree.
            script=script.replace('mkdir -p "$T/bin"', 'export MU300_VENDOR_STAGE="$P/vendor" MU300_VENDOR_SHA='+self.vendor_checksum+'\nmkdir -p "$T/bin"', 1)
        p=self.put(script,'run.sh')
        result=self.shell(self.bb+' nsenter -t 1 -m '+self.bb+' sh '+p)
        print(result,end='');return result

    def storage(self):
        return _storage.parse_inventory(self.shell(_storage.inventory_script(package_root())))

    def gpt(self,s):
        disk='/dev/block/'+_storage.disk_node(s['NODE'])
        primary_cmd,backup_cmd=_storage.gpt_header_commands(s)
        primary=self.read(primary_cmd)
        backup=self.read(backup_cmd)
        front,tail=gpt_backup_layout(primary,backup,s['DISK_SIZE'])
        first=self.read(f'dd if={disk} bs=512 count={front} 2>/dev/null')
        last=self.read(f'dd if={disk} bs=512 skip={tail} count={s["DISK_SIZE"]-tail} 2>/dev/null')
        info=gpt_space(first,last,s['DISK_SIZE'])
        userdata=[p for p in info['parts'] if p['name']=='userdata']
        if len(userdata)!=1 or (userdata[0]['start'],userdata[0]['end']-userdata[0]['start']+1)!=(s['START'],s['SIZE']):
            raise ValueError('GPT userdata differs from the running kernel; reboot Android first')
        end=max(p['end'] for p in info['parts'])
        candidates={27762098176//512,(end//4096+1)*4096}
        candidates.update(a for a,_ in info['gaps'])
        blocked=[]
        for offset in sorted(candidates):
            for a,n in info['gaps']:
                if a<=offset and offset+4<=a+n:
                    raw=self.read(f'dd if={disk} bs=512 skip={offset} count=4 2>/dev/null')
                    if len(raw)!=2048:raise ValueError('Incomplete free-space signature read')
                    if raw[1080:1082]==b'\x53\xef' or raw[1024:1028]==bytes.fromhex('1020f5f2'):
                        blocked.append((a,n))
        info['safe_gaps']=[gap for gap in info['gaps'] if gap not in blocked]
        info['largest']=max((n for _,n in info['safe_gaps']),default=0) if info['empty'] else 0
        info['first']=first;info['last']=last
        return info

    def prepare_payload(self,root,tf=False,with_rootfs=True):
        names=['storage-lib.sh','busybox','android-bootchain.sh','bootchain.sh','switch.sh','mu300-vendor-from-device.sh','rootfs-critical.sha256','rootfs.requirements']
        if payload_file(root,'u30pro-map.tsv').is_file():names+=['u30pro-map.tsv']
        if tf:names+=['android-install.sh','tf-install-worker.sh','tf-storage.sh','tf-stage.sh','payload.sha256']
        for n in names:
            source=root/'desktop'/n if n in ('storage-lib.sh','android-bootchain.sh','bootchain.sh') else payload_file(root,n)
            self.push(source,n)
        if with_rootfs:
            with payload_rootfs(root,tf=tf) as archive:
                self.push(archive,'mu300-openwrt.tar.gz')
            self.push_extensions()
        self.shell('chmod 755 '+self.bb+' '+self.p+'/*.sh')
        if not tf:
            for n in ('android-image.sh','android-write-part.sh','android-write-free.sh','android-loop.sh'):self.push(root/'desktop'/n,n)
            self.push(root/'desktop/files/boot/ext4-geometry.sh','ext4-geometry.sh')
            for p in (root/'desktop/files/boot/repair').rglob('*'):
                if p.is_file():self.push(p,p.relative_to(root).as_posix())
            self.shell('chmod -R u+rx '+self.p+'/desktop/files/boot/repair')
        self.run('"$BB" sh "$P/android-bootchain.sh" check')

    def push_extensions(self):
        """The selected extension packages, unchanged, with their checksums: android-image.sh or configure.sh
        copies them into the image's pending directory. Nothing more happens to them on Android."""
        rows=staged_extensions(getattr(getattr(self,'args',None),'extensions',None) or [])
        if not rows:return
        for path,name,_ in rows:self.push(path,'extensions/'+name)
        self.put(''.join(f'{checksum}  {name}\n' for _,name,checksum in rows),'extensions.sha256')

    def live(self):
        data=self.read('dd if=/dev/block/by-name/misc bs=1 skip=2048 count=32 2>/dev/null')
        if len(data)!=32:raise ValueError('Incomplete misc read')
        return data

    def backup(self,path,s):
        self.native_backup=path
        path.mkdir(parents=True,exist_ok=False)
        path.joinpath('identity.json').write_text(json.dumps({**s,'serial':self.serial,'android_slot':self.slot},indent=2)+'\n')
        if getattr(getattr(self,'args',None),'extensions',None):
            # this installation's record folder: which extension packages it places in the image
            path.joinpath('extensions.json').write_text(json.dumps(extension_records(self.args.extensions),indent=2)+'\n')
        disk='/dev/block/'+_storage.disk_node(s['NODE'])
        primary_cmd,backup_cmd=_storage.gpt_header_commands(s)
        primary=self.read(primary_cmd)
        alternate=self.read(backup_cmd)
        front,tail=gpt_backup_layout(primary,alternate,s['DISK_SIZE'])
        items={'misc-head.bin':'dd if=/dev/block/by-name/misc bs=4096 count=1',
               'gpt-first.bin':f'dd if={disk} bs=512 count={front}',
               'gpt-last.bin':f'dd if={disk} bs=512 skip={tail} count={s["DISK_SIZE"]-tail}'}
        bsp=('boot','uboot','sml','teecfg','trustos','vbmeta')
        for n in bsp:
            for slot in ('a','b'):items[f'{n}_{slot}.img']=f'cat /dev/block/by-name/{n}_{slot}'
        for n,cmd in items.items():
            print('Backing up / 备份:',n)
            if n=='misc-head.bin':size=4096
            elif n=='gpt-first.bin':size=front*512
            elif n=='gpt-last.bin':size=(s['DISK_SIZE']-tail)*512
            else:size=int(self.shell('blockdev --getsize64 /dev/block/by-name/'+n.removesuffix('.img')).strip())
            self.download(cmd+' 2>/dev/null',path/n,expected_size=size)
        first=path.joinpath('gpt-first.bin').read_bytes();last=path.joinpath('gpt-last.bin').read_bytes()
        if len(first)!=front*512 or len(last)!=(s['DISK_SIZE']-tail)*512:raise ValueError('Incomplete GPT backup')
        table,count,entry=struct.unpack_from('<QII',primary,72)
        primary_table=first[table*s.get('SECTOR_SIZE',512):table*s.get('SECTOR_SIZE',512)+count*entry]
        backup_table=last[:count*entry]
        if primary_table!=backup_table or zlib.crc32(primary_table)!=struct.unpack_from('<I',primary,88)[0]:raise ValueError('GPT table checksum/copy mismatch')
        path.joinpath('SHA256SUMS').write_text(''.join(digest(path/n)+'  '+n+'\n' for n in items))
        path.joinpath('gpt-layout.json').write_text(json.dumps({'front_sectors':front,'tail_start':tail,'disk_sectors':s['DISK_SIZE']},indent=2)+'\n')

    def flash(self,image,bc):
        if GUI:return GUI.action('boot-and-misc-'+hashlib.sha256(image).hexdigest()[:16],lambda:self._flash(image,bc))
        return self._flash(image,bc)

    def _flash(self,image,bc):
        native=package_root()/'desktop/native_u30pro.py'
        if native.is_file():
            spec=importlib.util.spec_from_file_location('native_u30pro_boot',native)
            adapter=importlib.util.module_from_spec(spec);spec.loader.exec_module(adapter)
            if adapter.enabled(package_root()):
                return adapter.flash(self,image,bc,package_root(),GUI)
        self.put(image,'boot-desktop.img');self.put(bc,'misc-linux.bin')
        self.run('''[ "$(getprop ro.boot.slot_suffix)" = "_'''+self.slot+'''" ]
"$BB" sh "$P/android-bootchain.sh" sync "$T/bootchain-backup"
dev=/dev/block/by-name/boot_'''+self.linux+'''
[ "$(blockdev --getsize64 "$dev")" -eq "$(stat -c %s "$P/boot-desktop.img")" ]
dd if="$dev" of="$T/boot-before.img" bs=1048576
dd if="$P/boot-desktop.img" of="$dev" bs=1048576 conv=fsync
dd if="$dev" of="$T/boot-check.img" bs=1048576
if ! cmp -s "$P/boot-desktop.img" "$T/boot-check.img"; then
    dd if="$T/boot-before.img" of="$dev" bs=1048576 conv=fsync
    dd if="$dev" of="$T/boot-check.img" bs=1048576
    cmp -s "$T/boot-before.img" "$T/boot-check.img" || echo 'BOOT RESTORE FAILED; do not switch slots'
    exit 1
fi
dd if=/dev/block/by-name/misc of="$T/misc-before.bin" bs=1 skip=2048 count=32
dd if="$P/misc-linux.bin" of=/dev/block/by-name/misc bs=1 seek=2048 conv=notrunc,fsync
dd if=/dev/block/by-name/misc of="$T/misc-check.bin" bs=1 skip=2048 count=32
if ! cmp -s "$P/misc-linux.bin" "$T/misc-check.bin"; then
    dd if="$T/misc-before.bin" of=/dev/block/by-name/misc bs=1 seek=2048 conv=notrunc,fsync
    exit 1
fi
echo 'BOOT-VERIFIED; OpenWrt selected'
''')

def transaction(path,record):
    tmp=path.with_suffix('.tmp');tmp.write_text(json.dumps(record,indent=2)+'\n');tmp.replace(path)
    if GUI:GUI.saved(path,record)

def validate_resume(s,r,slot,serial,root_geometry,marker,root_verified=False):
    if s['CID']!=r['storage']['CID'] or s['NODE']!=r['storage']['NODE'] or s['START']!=r['storage']['START'] or slot!=r['android_slot'] or serial!=r['serial']:
        raise ValueError('Resume device/slot differs from the saved transaction')
    if s['SIZE']!=r['target'] or root_geometry!=(s['START']+r['target'],r['need']):raise ValueError('Prepared partition geometry differs')
    if not root_verified and marker.strip()!=('MU300-PART-PREPARED-V2 '+r['token']).encode():raise ValueError('Preparation token mismatch; refusing to overwrite a root')

def resume_payload_id(manifest):
    # Paths, EXE, prompts and upload scripts can change in a repair release.
    # Bind the transaction to actual system/boot content and filesystem tools.
    layout=manifest.get('magisk_layout',{})
    files={}
    boot_name = 'boot-components.bin' if manifest.get('format') == 3 else 'boot-linux.img'
    for name in (boot_name,'mu300-openwrt.tar.gz','rootfs-critical.sha256','rootfs.requirements','busybox'):
        h=manifest['magisk'].get(layout.get(name,name),'')
        if not re.fullmatch('[a-f0-9]{64}',h):raise ValueError('Incomplete resume payload metadata: '+name)
        files[name]=h
    for name,h in manifest['desktop'].items():
        if name.startswith('desktop/files/boot/repair/'):
            files[name]=h
    if not any(n.startswith('desktop/files/boot/repair/') for n in files):
        raise ValueError('Missing resume filesystem tool checksums')
    canonical={'format':1,'layout':'mu300root-container','kernel':manifest['kernel'],'files':files}
    return hashlib.sha256(json.dumps(canonical,sort_keys=True,separators=(',',':')).encode()).hexdigest()

def validate_resume_package(root,manifest,r,record):
    current=resume_payload_id(manifest)
    if r.get('payload_identity'):
        if r['payload_identity']!=current:raise ValueError('Resume boot/rootfs/tools differ from the prepared installation')
        return current
    # Old records bound the entire manifest. Recover that exact metadata first;
    # never accept an arbitrary sibling package just because its kernel matches.
    candidates=[Path(record).parent/'package-manifest.json',Path(root)/'desktop/manifest.json']
    olddir=r.get('package_dir')
    if olddir:candidates.append(Path(olddir)/'desktop/manifest.json')
    candidates.extend(p/'desktop/manifest.json' for p in Path(root).parent.iterdir() if p.is_dir())
    for path in candidates:
        if not path.is_file() or digest(path)!=r.get('package'):continue
        if resume_payload_id(json.loads(path.read_text()))!=current:
            raise ValueError('Resume boot/rootfs/tools differ from the recorded package')
        print('Compatible repair package verified / 修复版关键安装载荷一致，可继续续装。')
        return current
    raise ValueError('Original package metadata is missing; keep its folder or restore package-manifest.json beside the transaction')

def bind_resume_package(root,manifest,r,record):
    r['payload_identity']=resume_payload_id(manifest)
    r['package']=digest(Path(root)/'desktop/manifest.json')
    r['package_dir']=str(Path(root).resolve())
    snapshot=Path(record).parent/'package-manifest.json'
    temp=snapshot.with_suffix('.tmp')
    temp.write_bytes((Path(root)/'desktop/manifest.json').read_bytes());temp.replace(snapshot)
    transaction(Path(record),r)

def load_resume(args,root,manifest,a,s):
    base=Path(args.backup_dir).expanduser()
    record=Path(args.transaction).expanduser() if args.transaction else next(iter(sorted(base.glob('*/transaction.json'),key=lambda p:p.stat().st_mtime,reverse=True)),None)
    if not record:raise ValueError('No saved transaction; specify --transaction FILE')
    r=json.loads(record.read_text());rootnode=s.get('ROOT')
    if not rootnode:raise ValueError('No prepared mu300root found')
    geometry=tuple(int(x) for x in a.shell('cat /sys/class/block/'+rootnode+'/start /sys/class/block/'+rootnode+'/size').split())
    marker=a.read('dd if=/dev/block/'+rootnode+' bs=512 count=1 2>/dev/null').split(b'\0',1)[0]
    verified=r.get('state')=='installed' or bool(GUI and GUI.ctx.record['effects'].get('root-part-write',{}).get('state')=='done')
    validate_resume(s,r,a.slot,a.serial,geometry,marker,root_verified=verified)
    validate_resume_package(root,manifest,r,record)
    return record,r,geometry

def boot(root,m,mode,live,slot,android=None,**kwargs):
    if android is not None and hasattr(android, 'generic_base'):
        base = android.generic_base
    else:
        base = payload_file(root,'boot-linux.img').read_bytes()
    return m.build(base,root/'desktop/files/boot',mode,live,slot,**kwargs)

def prepare_generic(root, manifest, a, m, *, saved=None):
    if manifest.get('format') != 3:
        return
    loader = runpy.run_path(str(root/'desktop/device-payload.py'))
    live = loader['prepare'](root, a, manifest, payload_file)
    if saved is not None:
        loader['verify_identity'](saved.get('vendor_identity'), a.vendor_identity)
    approved = GUI.ctx.record.get('generic_device') if GUI else None
    if approved is not None:
        loader['verify_identity'](approved, a.vendor_identity)
    if a.shell('blockdev --getsize64 /dev/block/by-name/boot_'+a.linux).strip() != str(len(a.generic_base)):
        raise ValueError('Linux boot partition size differs from the verified stock template')
    boot(root, m, 'part', live, a.slot, android=a)
    if GUI and approved is None:
        GUI.ctx.record['generic_device'] = a.vendor_identity
        GUI.ctx.store.save(GUI.ctx.record)


def check_boot(root):
    # Exercise the real packaged repacker, including in a frozen Windows EXE.
    # Synthetic A/B data stays entirely on the computer; no ADB/SSH is used.
    m=module(root)
    manifest = json.loads((root/'desktop/manifest.json').read_text())
    generic = manifest.get('format') == 3
    if generic:
        codec = runpy.run_path(str(root/'desktop/boot-runtime.py'))
        payload = payload_file(root,'boot-components.bin').read_bytes()
        template = bytearray(64 << 20)
        template[:8] = b'ANDROID!'
        struct.pack_into('<I', template, 40, 4)
        template[-64:-60] = b'AVBf'
        struct.pack_into('>QQQ', template, len(template)-52, 4096, 4096, 64)
        source = codec['generic_image'](bytes(template),payload)
    else:
        source = payload_file(root,'boot-linux.img').read_bytes()
    kernel_size=struct.unpack_from('<I',source,8)[0]
    for slot,mode in (('a','sd'),('b','install-part')):
        bc=bytearray(32);bc[:4]=('_'+slot).encode()+b'\0\0';bc[4:8]=b'BCAB';bc[8]=1;bc[9]=2
        bc[12],bc[14]=(0x9f,0x1e) if slot=='a' else (0x1e,0x9f)
        bc[28:]=struct.pack('<I',zlib.crc32(bc[:28]))
        if generic:
            image=m.build(source,root/'desktop/files/boot',mode,bytes(bc),slot)
        else:
            image=boot(root,m,mode,bytes(bc),slot)
        if image[4096:4096+kernel_size]!=source[4096:4096+kernel_size] or image[44:55]!=b'loglevel=5\0':
            raise ValueError('Desktop boot changed kernel or Linux sentinel')
        print('Desktop boot build verified:',mode,'Android slot',slot,'(no device writes)')

def preflight_native(root, a):
    spec=importlib.util.spec_from_file_location('u30pro_boot_preflight',root/'desktop/native_u30pro.py')
    native=importlib.util.module_from_spec(spec);spec.loader.exec_module(native)
    base=a.generic_base if hasattr(a, 'generic_base') else payload_file(root,'boot-linux.img').read_bytes()
    native.flash(a,base,b'',root,GUI,dry_run=True)

SWITCH_DIR='/data/adb/mu300'

def install_linux_switch(a,root):
    """Leave the root command /data/adb/mu300/mu300-linux (with bootchain.sh and busybox) on Android, so the user can
    switch back to the installed system with `su -c /data/adb/mu300/mu300-linux`. It works from Magisk, KernelSU or
    APatch. This step is optional: whatever goes wrong is logged, never raised (the installation is already verified)."""
    try:
        sources={'mu300-linux':payload_file(root,'switch.sh'),'bootchain.sh':root/'desktop/bootchain.sh','busybox':payload_file(root,'busybox')}
        for name,source in sources.items():a.push(source,'switch-command/'+name)
        out=a.shell("""set -e
d=%s; s=%s/switch-command
mkdir -p "$d"; chown 0:0 "$d"; chmod 700 "$d"
for n in busybox bootchain.sh mu300-linux; do
    cp "$s/$n" "$d/$n.new"; chown 0:0 "$d/$n.new"; chmod 700 "$d/$n.new"
done
for n in busybox bootchain.sh mu300-linux; do mv "$d/$n.new" "$d/$n"; done
sync
cd "$d"; sha256sum busybox bootchain.sh mu300-linux
rm -rf "$s"
"""%(SWITCH_DIR,a.p))
        found={line.split()[1]:line.split()[0] for line in out.splitlines() if len(line.split())==2}
        for name,source in sources.items():
            if found.get(name)!=digest(source):raise ValueError('checksum of '+SWITCH_DIR+'/'+name+' differs from the package')
        print('On-device switch installed / 设备端切换命令已安装: su -c '+SWITCH_DIR+'/mu300-linux  (status, --dry-run)')
        return True
    except Exception as exc:
        if isinstance(exc,InstallerCancelled):raise
        print('WARNING / 警告: the on-device switch command was NOT installed / 设备端切换命令未安装: '
              +(str(exc).strip() or type(exc).__name__)+'\nThe OpenWrt installation above is complete and verified; only '+SWITCH_DIR
              +'/mu300-linux is missing. Copy tools/android-linux-switch.sh there by hand if you want it. / 上方 OpenWrt 安装已完成并校验，仅缺少该命令。',flush=True)
        return False

def install(args,root,manifest):
    # Every successful installation method ends here, so this is the one place that leaves the switch command behind.
    # A pending outcome is not an installation yet (the device finishes it offline); boot-openwrt installs nothing.
    a=Android(args)
    outcome=install_system(args,root,manifest,a)
    if getattr(outcome,'state',None)=='success' and not getattr(args,'boot_openwrt',False):install_linux_switch(a,root)
    return outcome

def install_system(args,root,manifest,a):
    m=module(root)
    print('Device / 设备:',a.model,'Android',a.slot,'Linux',a.linux)
    if args.boot_openwrt:
        helper=importlib.util.spec_from_file_location('desktop_boot_control',root/'desktop/boot_control.py')
        control=importlib.util.module_from_spec(helper);helper.loader.exec_module(control)
        return control.boot_installed_mu300(globals(),a,root)
    s=a.storage()
    if not args.resume:
        prepare_generic(root, manifest, a, m)
    native_platform=manifest.get('platform')=='u30pro'
    if native_platform and not args.resume:
        if not GUI:
            directory=Path(args.backup_dir).expanduser()/('native-'+time.strftime('%Y%m%d-%H%M%S')+'-'+s['CID'][-8:])
            a.backup(directory,s)
        preflight_native(root,a)
    if args.tf:
        sd=a.shell('if [ -b /dev/block/mmcblk1p1 ]; then echo /dev/block/mmcblk1p1; elif [ -b /dev/block/mmcblk1 ]; then echo /dev/block/mmcblk1; fi').strip()
        if not sd:raise ValueError('No TF card found; choose an internal-storage method instead')
        if GUI:GUI.validate_plan(sd,capacity=int(a.shell('cat /sys/class/block/'+sd.rsplit('/',1)[-1]+'/size').strip())*512)
        confirm('This formats '+sd+'; its existing data will be erased / 会清空所选 TF 分区。')
        a.prepare_payload(root,tf=True)
        custom=settings(args,2048,'sd',manifest['kernel'],a)
        a.put(custom,'desktop-settings.env')
        a.push(root/'desktop/configure.sh','desktop-configure.sh')
        # Custom desktop choices are a private uploaded copy. Neither the
        # original Magisk scripts nor their ZIP checksums are changed.
        original=payload_file(root,'android-install.sh').read_text(encoding='utf-8')
        hook='    . "$P/desktop-configure.sh"\n    desktop_configure "$R"\n'
        needle='    rm -rf "$M/$os" && mv "$M/$os.new" "$M/$os"'
        if original.count(needle)!=1:raise ValueError('Unsupported Android installer version')
        private=original.replace(needle,hook+needle)
        a.put(private,'android-install.sh')
        live=a.live()
        private_boot=boot(root,m,'sd',live,a.slot,android=a)
        a.put(private_boot,'boot-linux.img')
        a.put(hashlib.sha256(private_boot).hexdigest()+'\n','boot-linux.sha256')
        replacements={'android-install.sh':hashlib.sha256(private.encode()).hexdigest(),
                      'boot-linux.img':hashlib.sha256(private_boot).hexdigest(),
                      'android-bootchain.sh':digest(root/'desktop/android-bootchain.sh'),
                      'bootchain.sh':digest(root/'desktop/bootchain.sh')}
        payload=payload_file(root,'payload.sha256').read_text()
        if manifest.get('format') == 3:
            payload=re.sub(r'^(.*?)  boot-components\.bin$',r'\1  boot-linux.img',payload,flags=re.M)
        for name,checksum in replacements.items():
            payload=re.sub(r'^[a-f0-9]{64}(\s+\*?'+re.escape(name)+r')$',lambda match:checksum+match[1],payload,flags=re.M)
        a.put(payload,'payload.sha256')
        a.put(env({'SD_MODE':1,'SD_DEV':sd,'FORMAT':1,'SYNC_BOOTCHAIN':1,'OSES':'openwrt','WIPE_LEGACY':0,'UPDATE':0,'BOOT_OS':'openwrt','DEFAULT_LINUX':1,'BOOT_ATTEMPTS':5,'IMPORT_HOTSPOT':1,'KERNEL':manifest['kernel'],'PWHASH':''}),'mu300-install.env')
        # The original TF worker handles release, formatting and readback.
        # Only its desktop upload has custom settings and fresh A/B blocks.
        native_env='export MU300_PLATFORM=u30pro MU300_TF_DEFER_BOOT=1\n' if native_platform else ''
        a.run(native_env+'export MU300_TF_BOOTDEV=/dev/block/by-name/boot_'+a.linux+'\n"$BB" sh "$P/tf-install-worker.sh"',**({'effect':'root-tf-write'} if GUI else {}))
        if native_platform:a.flash(private_boot,m.boot_control(live,a.slot))
        return Outcome('success','TF installation verified / TF 安装和写入校验已完成。','Reboot the device manually / 请手动重启设备。')
    base=Path(args.backup_dir).expanduser()
    if args.resume:
        record,r,geom=load_resume(args,root,manifest,a,s)
        args.extensions=resume_extensions(args,r.get('extensions'))
        prepare_generic(root,manifest,a,m,saved=r)
        if native_platform:
            if not GUI:
                a.native_backup=Path(record).parent
            preflight_native(root,a)
        confirm('Resume installation into the prepared OpenWrt partition / 继续安装到已准备的 OpenWrt 分区。')
        if args.extensions or r.get('extensions'):r['extensions']=extension_records(args.extensions)
        bind_resume_package(root,manifest,r,record)
        a.prepare_payload(root)
        return direct_write(a,root,m,manifest,s,geom[1],record,r)
    if args.reinstall_part:
        node=s.get('ROOT')
        if not node:raise ValueError('No existing mu300root to reinstall')
        capacity=int(a.shell('cat /sys/class/block/'+node+'/size').strip())
        if GUI:GUI.validate_plan(node,capacity=capacity*512)
        confirm('Reinstall erases only the existing OpenWrt partition, including its settings / 会清空原 OpenWrt 分区及设置。')
        if not GUI and not getattr(a,'native_backup',None):
            directory=base/(time.strftime('%Y%m%d-%H%M%S')+'-'+s['CID'][-8:])
            a.backup(directory,s)
        a.prepare_payload(root)
        return direct_write(a,root,m,manifest,s,capacity)
    # A new partition in a GPT gap never needs to access the encrypted raw
    # userdata. Decide this path before requesting a shrink/reset.
    if not args.data:
        if s.get('ROOT'):raise ValueError('mu300root exists; choose reinstall or update')
        space=a.gpt(s)
        if any(p['name']=='mu300root' for p in space['parts']):
            raise ValueError('GPT already has mu300root; reboot Android to refresh partition nodes, then choose reinstall/update')
        if not space['empty']:raise ValueError('GPT has no unused partition entry; nothing was changed')
        free_max=space['largest']//2048//4*4
        shrink_max=(s['SIZE']//2048-2048)//4*4
        maximum=max(free_max,shrink_max)
        print(f'Internal storage / 内置存储: {s["DISK_SIZE"]/2097152:.2f} GiB; GPT unused / 未分配可用: {free_max/1024:.2f} GiB')
        size=image_size(args.size or input(f'OpenWrt partition GiB / 分区大小 [4], max {maximum/1024:.2f}: ') or '4',maximum)
        offset=free_root_range(space,size*2048)
        if offset is not None:
            if GUI:GUI.validate_plan('GPT unallocated space',capacity=size*1048576,gap_start=offset)
            if args.format_userdata:raise ValueError('Free-space installation preserves userdata; omit --format-userdata')
            confirm(f'Use {size/1024:.2f} GiB of unallocated internal storage; Android userdata is preserved / 使用未分配空间，不缩容、不格式化 Android。Selected raw range will be overwritten / 所选空闲区域原始内容将被覆盖。')
            backup=base/(time.strftime('%Y%m%d-%H%M%S')+'-'+s['CID'][-8:]);a.backup(backup,s)
            if (backup/'gpt-first.bin').read_bytes()!=space['first'] or (backup/'gpt-last.bin').read_bytes()!=space['last']:
                raise ValueError('GPT changed during preflight; nothing was installed')
            a.prepare_payload(root)
            return free_write(a,root,m,manifest,s,space,offset,size*2048)
    is_encrypted=encrypted({'state':s['STATE'],'type':s['TYPE']},s['SOURCE'],s['EXT'] if s['EXT']=='53ef' else s['MAGIC'])
    if args.data and is_encrypted:raise ValueError('Encrypted userdata cannot host a bootable image. Choose independent-partition installation.')
    if args.data:
        print("EXPERIMENTAL / 实验性功能：userdata 镜像模式可能破坏 Android 的 F2FS 文件系统。\n"
              "This mode may damage Android's F2FS filesystem. Prefer TF or an independent internal partition.")
        maximum=(s['FREE']//1024-1024-256)
        print(f'Available / 可用: {s["FREE"]/1048576:.2f} GiB; image maximum {maximum/1024:.2f} GiB')
        size=image_size(args.size or input('Image size GiB / 镜像大小 [4]: ') or '4',maximum)
        if GUI:GUI.validate_plan('userdata-image',capacity=size*1048576)
        confirm('Create a userdata image; an existing image will be retained as a backup / 新建镜像，保留已有镜像备份。')
        a.prepare_payload(root)
        a.put(settings(args,size,'data-image',manifest['kernel'],a),'desktop-settings.env')
        a.run('"$BB" sh "$P/android-image.sh"',**({'effect':'root-image-write'} if GUI else {}))
        live=a.live();a.flash(boot(root,m,'data-image',live,a.slot,android=a),m.boot_control(live,a.slot))
        return Outcome('success','Userdata image and boot verified / userdata 镜像和启动镜像已安装并校验。','Reboot the device manually / 请手动重启设备。')
    if s['START']%2048:raise ValueError('userdata starts at an unsupported unaligned sector')
    target,need=allocation(s['SIZE'],size)
    destructive=is_encrypted or args.format_userdata
    if GUI:GUI.validate_plan('userdata shrink',wipe=destructive,capacity=size*1048576)
    if not destructive and not GUI:
        destructive=input('Format Android userdata instead of preserving it? / 是否格式化 Android 数据？[no]: ').strip().lower()=='yes'
    if not destructive and (target//2 < (s['SIZE']//2-s['FREE']+1048576)):
        raise ValueError('Android data + 1 GiB reserve does not fit the selected smaller userdata')
    confirm('Userdata will be formatted and Android reset / userdata 将格式化，Android 数据全部清空。' if destructive else 'Shrink userdata offline while preserving Android data / 离线缩小 userdata，保留 Android 数据。')
    backup=base/(time.strftime('%Y%m%d-%H%M%S')+'-'+s['CID'][-8:]);a.backup(backup,s)
    live=a.live()
    if destructive:
        token=secrets.token_hex(16)
        aa=bytearray(live);aa[:4]=('_'+a.slot).encode()+b'\0\0';aa[12],aa[14]=(0x9f,0x1e) if a.slot=='a' else (0x1e,0x9f);aa[28:]=struct.pack('<I',zlib.crc32(aa[:28]))
        request=':'.join(map(str,(token,s['CID'],s['NODE'],s['START'],s['SIZE'],target,need,bytes(aa).hex())))
        r={'format':1,'state':'prepared-request','serial':a.serial,'android_slot':a.slot,'storage':s,'target':target,'need':need,'token':token,'package':digest(root/'desktop/manifest.json')}
        if manifest.get('format') == 3:
            r['vendor_identity'] = a.vendor_identity
        if getattr(args,'extensions',None):r['extensions']=extension_records(args.extensions)
        bind_resume_package(root,manifest,r,backup/'transaction.json')
        a.prepare_payload(root,with_rootfs=False)
        a.flash(boot(root,m,'prepare',live,a.slot,android=a,prepare=request),m.boot_control(live,a.slot))
        print('Saved resume transaction / 续装记录:',backup/'transaction.json')
        print('Rebooting to offline partition preparation and stock recovery. Complete Android setup, USB debugging and su; then run resume-internal-install / 重置后重新启用 USB 调试和 root，运行续装入口。')
        print('First boot resizes offline and can take several minutes. Keep power connected; it reboots after resizing. / 首次开机离线缩容通常需数分钟，请勿断电；缩容完成后自动重启，原厂恢复出厂可能另有重启。')
        a.reboot()
        return Outcome('pending','Preparation written; offline resize/reset is starting / 准备阶段已写入，设备将离线缩容并重置 Android。',
                       'Allow several minutes for offline resizing and its automatic reboot. Finish Android setup, enable USB debugging and root, then choose 5 to resume / 等待数分钟离线缩容及自动重启，完成 Android 初始化，启用 USB 调试和 root，再选 5 续装。')
    # Use a small, fully verified initial image; offline resize fills ALL space.
    a.prepare_payload(root)
    a.put(settings(args,2048,'part-stage',manifest['kernel'],a),'desktop-settings.env')
    a.run('"$BB" sh "$P/android-image.sh"')
    a.run('printf "PART_MIB='+str(size)+'\\nDATA_MIB='+str(target//2048)+'\\nGROW_FS='+str(int(getattr(args,'grow_fs',True)))+'\\nFORMAT_DATA=0\\n" > /data/mu300linux/part-install.conf\nsync')
    identity=':'.join(map(str,(s['CID'],s['NODE'],s['START'],s['SIZE'],target)))
    a.flash(boot(root,m,'install-part',live,a.slot,android=a,identity=identity),m.boot_control(live,a.slot))
    print('Offline shrink/install starts after reboot; progress at http://192.168.77.1:8089/progress.txt. / 重启后开始离线安装。')
    print('First boot may take several minutes or longer; do not interrupt power. After installation it reboots once into OpenWrt. / 首次开机缩容安装通常需数分钟，数据多或闪存慢时更久；完成后自动重启一次进入 OpenWrt，请勿中断。')
    a.reboot()
    return Outcome('pending','Payload verified; offline shrink/install is starting / 载荷校验通过，设备将离线缩容并安装。',
                   'Allow several minutes or longer; it automatically reboots once into OpenWrt. Keep power connected / 首次缩容安装通常需数分钟或更久，完成后自动重启一次进入 OpenWrt，请保持供电。')

def direct_write(a,root,m,manifest,s,sectors,record=None,r=None):
    node=s['ROOT']
    verified=bool(GUI and GUI.ctx.record['effects'].get('root-part-write',{}).get('state')=='done')
    if not verified:
        a.put(settings(a.args,2048,'part',manifest['kernel'],a),'desktop-settings.env')
        a.run('"$BB" sh "$P/android-image.sh"')
        checksum=a.shell('sha256sum '+a.t+'/openwrt.ext4.new').split()[0]
        a.run('"$BB" sh "$P/android-write-part.sh" /dev/block/'+node+' '+s['CID']+' '+str(sectors)+' '+checksum,**({'effect':'root-part-write'} if GUI else {}))
    live=a.live();a.flash(boot(root,m,'part',live,a.slot,android=a),m.boot_control(live,a.slot))
    if record:r['state']='installed';transaction(record,r)
    return Outcome('success',f'Independent partition installed and verified: {sectors/2097152:.2f} GiB / 独立分区已安装、扩容并校验。',
                   'Reboot the device manually / 请手动重启设备。')

def free_write(a,root,m,manifest,s,space,offset,sectors):
    first,last=gpt_add_root(space['first'],space['last'],s['DISK_SIZE'],offset,sectors)
    for name,data in (('gpt-before-first.bin',space['first']),('gpt-before-last.bin',space['last']),
                      ('gpt-new-first.bin',first),('gpt-new-last.bin',last)):
        a.put(data,name)
    a.put(settings(a.args,2048,'part',manifest['kernel'],a),'desktop-settings.env')
    a.run('"$BB" sh "$P/android-image.sh"')
    checksum=a.shell('sha256sum '+a.t+'/openwrt.ext4.new').split()[0]
    if not re.fullmatch('[a-f0-9]{64}',checksum):raise ValueError('Invalid image checksum')
    disk='/dev/block/'+_storage.disk_node(s['NODE'])
    a.run('"$BB" sh "$P/android-write-free.sh" '+env_args([
        disk,s['CID'],s['DISK_SIZE'],offset,sectors,checksum,space['front'],space['tail']]),**({'effect':'root-free-write'} if GUI else {}))
    # Independent verification after the device-side comparison, before
    # writing boot or selecting the alternate slot.
    if a.read(f'dd if={disk} bs=512 count={space["front"]} 2>/dev/null')!=first or a.read(
            f'dd if={disk} bs=512 skip={space["tail"]} count={s["DISK_SIZE"]-space["tail"]} 2>/dev/null')!=last:
        raise ValueError('GPT readback failed; boot selection was not changed')
    live=a.live();a.flash(boot(root,m,'part',live,a.slot,android=a),m.boot_control(live,a.slot))
    return Outcome('success',f'Installed in unallocated internal storage: {sectors/2097152:.2f} GiB; Android preserved / 未分配空间安装完成，Android 数据保留。',
                   'Reboot the device manually; the new partition appears after reboot / 手动重启后新分区生效。')

def env_args(values):
    return ' '.join(shlex.quote(str(v)) for v in values)

def ssh_exec(c,command,timeout=1800):
    _,out,_=c.exec_command(command,timeout=timeout)
    channel=out.channel;channel.set_combine_stderr(True);start=time.monotonic();last=start
    parts=[]
    while True:
        if channel.recv_ready():
            b=channel.recv(65536);parts.append(b);print(b.decode(errors='replace'),end='',flush=True)
        elif channel.exit_status_ready():break
        else:
            time.sleep(.1)
            if time.monotonic()-last>=10:print(f'  Working… {int(time.monotonic()-start)} s');last=time.monotonic()
        if time.monotonic()-start>timeout:raise TimeoutError('SSH timed out; check device status before retrying')
    rc=channel.recv_exit_status()
    if rc:raise RuntimeError('Remote operation failed, exit '+str(rc))
    return b''.join(parts).decode(errors='replace')

def ssh_read_exact(c,command,size):
    # SSH transports binary data directly. Keep diagnostic stderr separate;
    # minimal OpenWrt images need not provide od/hexdump or another encoder.
    _,out,err=c.exec_command(command,timeout=30)
    data=out.read();detail=err.read().decode(errors='replace').strip()
    rc=out.channel.recv_exit_status()
    if rc:raise RuntimeError('Cannot read boot control / 无法读取启动控制信息: '+(detail or 'exit '+str(rc)))
    if len(data)!=size:
        raise ValueError(f'Incomplete boot control / 启动控制信息读取不完整: expected {size} bytes, got {len(data)}')
    return data


def ssh_upload(c,path,destination):
    # Dropbear installations often have no SFTP subsystem. Use the same SSH
    # exec transport as commands; the caller verifies the staged file hash.
    channel=c.get_transport().open_session()
    try:
        channel.settimeout(120)
        channel.exec_command('umask 077; cat > '+shlex.quote(destination))
        size=path.stat().st_size;sent=0;last=0
        started=time.monotonic()
        with path.open('rb') as stream:
            while data:=stream.read(262144):
                channel.sendall(data);sent+=len(data)
                if GUI:GUI.transfer(path.name,sent,size,started)
                if time.monotonic()-last>=1:
                    print(f'\r  {path.name}: {sent>>20}/{size>>20} MiB',end='',flush=True)
                    last=time.monotonic()
        channel.shutdown_write()
        detail=channel.makefile_stderr().read().decode(errors='replace').strip()
        rc=channel.recv_exit_status()
        print()
        if rc:raise RuntimeError('SSH upload failed / SSH 上传失败: '+(detail or 'exit '+str(rc)))
    finally:channel.close()


def update(args,root):
    # Same implementation as the GUI backend, including older hidden-area roots.
    helper=Path(__file__).resolve().parent/'update_control.py'
    if not helper.is_file():helper=Path(root)/'desktop/update_control.py'
    spec=importlib.util.spec_from_file_location('mu300_update_control',helper)
    control=importlib.util.module_from_spec(spec);spec.loader.exec_module(control)
    return control.update_mu300(globals(),args,root)


def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    actions=p.add_mutually_exclusive_group()
    for n in ('tf','data','part','reinstall-part','resume','update','boot-openwrt','check','check-boot','check-rootfs','check-resume','probe'):
        help_text = 'EXPERIMENTAL userdata image: may damage Android F2FS; unencrypted data only' if n=='data' else None
        actions.add_argument('--'+n,action='store_true',help=help_text)
    pause=p.add_mutually_exclusive_group()
    pause.add_argument('--pause',action='store_true',help='wait for Enter after the result, including redirected input')
    pause.add_argument('--no-pause',action='store_true',help='exit immediately after the result (automation)')
    p.add_argument('--adb');p.add_argument('--serial');p.add_argument('--host');p.add_argument('--size')
    p.add_argument('--format-userdata',action='store_true');p.add_argument('--transaction')
    p.add_argument('--backup-dir',default=str(Path.home()/'mu300-backups'))
    p.add_argument('--extension',action='append',default=[],metavar='FILE',
                   help='import an extension package (.fusion-ext.zip); repeat for more / 导入扩展包，可重复')
    p.add_argument('--allow-unsigned-extension',action='store_true',
                   help='also accept unsigned extension packages (only ones you built yourself) / 也接受未签名的扩展包')
    args=p.parse_args(argv);root=package_root();manifest=verify(root)
    print('MU300 desktop package verified; kernel',manifest['kernel'])
    args.extensions=[]
    only_install='--extension imports a package for a new installation or a reinstall only / 扩展包只能在安装或重装时导入'
    if args.extension and any(getattr(args,n) for n in ('check','check_boot','check_rootfs','check_resume','probe','update','boot_openwrt')):
        raise ValueError(only_install)
    if args.check:return Outcome('checked','Package checksums passed / 安装包校验通过。')
    if args.check_rootfs:
        before=digest(payload_file(root,'mu300-openwrt.tar.gz'))
        with payload_rootfs(root) as archive:
            with tarfile.open(archive) as tar:
                print('Desktop rootfs prepared and readable:',len(tar.getmembers()),'members (no device access)')
        if digest(payload_file(root,'mu300-openwrt.tar.gz'))!=before:raise ValueError('Shared rootfs changed during preparation')
        return Outcome('checked','Shared rootfs preparation passed / 共享 rootfs 准备检查通过。')
    if args.check_boot:
        check_boot(root);return Outcome('checked','Desktop boot construction passed / 桌面启动镜像构建检查通过。')
    if args.check_resume:
        args.probe=True
        a=Android(args);_,_,geometry=load_resume(args,root,manifest,a,a.storage())
        print(f'Resume verified / 续装校验通过: {geometry[1]/2097152:.2f} GiB (no device writes)')
        return Outcome('checked',f'Resume record verified: {geometry[1]/2097152:.2f} GiB / 续装记录校验通过。')
    if args.probe:
        a=Android(args);storage=a.storage();bc=a.live();space=a.gpt(storage)
        module(root).boot_control(bc,a.slot)  # validate only, never write misc
        dt=a.read('cat /sys/firmware/fdt')
        if len(dt)<8 or dt[:4]!=bytes.fromhex('d00dfeed') or struct.unpack_from('>I',dt,4)[0]!=len(dt):
            raise ValueError('Device tree binary transport verification failed')
        print(json.dumps({'profile':a.profile,'model':a.model,'android_slot':a.slot,
                          'encryption':storage['STATE'],'encryption_type':storage['TYPE'],
                          'userdata_free_gib':round(storage['FREE']/1048576,2),
                          'emmc_gib':round(storage['DISK_SIZE']/2097152,2),
                          'gpt_unused_largest_gib':round(space['largest']/2097152,2),
                          'gpt_unused_ranges':space['safe_gaps'],
                          'dtb_bytes':len(dt),'dtb_sha256':hashlib.sha256(dt).hexdigest(),
                          'device_writes':False},ensure_ascii=False,indent=2))
        return Outcome('checked','Read-only device preflight passed / 设备只读预检通过。')
    if not any(getattr(args,n) for n in ('tf','data','part','reinstall_part','resume','update','boot_openwrt')):
        choices=('tf','data','part','reinstall_part','resume','update','boot_openwrt')
        print('1 TF card / TF 卡\n2 Userdata image [EXPERIMENTAL] / userdata 镜像【实验性：可能损坏 Android F2FS】\n3 Independent internal partition / 独立内置分区\n4 Reinstall internal system / 重装独立分区\n5 Resume after Android reset / 重置后续装\n6 Update OpenWrt / 更新\n7 Boot OpenWrt once / 临时启动 OpenWrt（启动异常可修复，无需重装）')
        selected=input('Choose / 选择 [1]: ').strip() or '1'
        if selected not in tuple(map(str,range(1,8))):raise ValueError('Invalid menu choice')
        setattr(args,choices[int(selected)-1],True)
    if args.extension and (args.update or args.boot_openwrt):raise ValueError(only_install)
    args.extensions=choose_extensions(args,root)
    if args.update:
        if manifest.get('format') == 3:raise ValueError('Use the Reinstall entry for this Fusion release')
        return update(args,root)
    return install(args,root,manifest)

if __name__=='__main__':
    sys.exit(run_cli())
