#!/usr/bin/env python3
"""Build the three Fusion device payloads, then assemble a universal ZIP."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import sys


ROOT = Path(__file__).resolve().parents[1]
PRO = ROOT/'platforms/ums9632'
RELEASE = ROOT/'tools/build-release.py'
PYTHON = sys.executable
MU300 = 'mu300-6.18'
PUBLIC_INPUTS = json.loads((PRO/'tools/public-inputs.lock.json').read_text())
KERNEL = PUBLIC_INPUTS['kernel']
IMAGE = 'mu300-mainline-build'
HELPERS = ('logdw/logdw', 'keys/mu300-keys', 'bt-init/mu300-bt-init', 'atd-io/mu300-atd-io')


def call(root, *args, env=None):
    subprocess.run(list(map(str, args)), cwd=root, env=env, check=True)


def build_mu300(work, env, jobs):
    tools = work/'artifacts/mu300-tools'
    output = work/'kernels'/('mu300-'+KERNEL)
    sources = work/'sources/mu300-mainline'
    archive = work/'cache/u30pro-downloads'/f'linux-{KERNEL}.tar.xz'
    if not archive.is_file():
        raise ValueError('The pinned Linux source archive has not been provisioned: '+str(archive))
    for path in (tools, output, sources, work/'artifacts/mu300-apks'):
        path.mkdir(parents=True, exist_ok=True)

    def logged(label, *command):
        call(ROOT, PYTHON, 'tools/build-release.py', 'run', '--workspace', work,
             '--profiles', MU300, '--label', label, '--', *command, env=env)

    logged('fusion-mainline-image', 'docker', 'build', '-t', IMAGE, 'upstream')
    common = ['docker', 'run', '--rm', '-e', 'KV='+KERNEL, '-e', 'MU300_OUT_DIR=/out',
              '-e', 'MU300_JOBS='+str(jobs),
              '-e', 'MU300_KERNEL_ARCHIVE=/kernel-source.tar.xz',
              '-e', 'MU300_KERNEL_SHA256='+PUBLIC_INPUTS['assets']['kernel']['sha256'],
              '-v', str(sources)+':/src', '-v', str(archive)+':/kernel-source.tar.xz:ro',
              '-v', str(ROOT/'upstream')+':/work', '-v', str(output)+':/out', IMAGE]
    for script in ('build.sh','build-modules.sh'):
        logged('fusion-'+script.removesuffix('.sh'), *common, 'bash', '/work/'+script)

    (tools/'tools').mkdir(exist_ok=True)
    shutil.copy2(work/'artifacts/u30pro-tools/busybox', tools/'busybox')
    for name in HELPERS:
        target = tools/'tools'/name
        target.parent.mkdir(parents=True, exist_ok=True)
        source = ROOT/'tools'/Path(name+'.c')
        logged('fusion-'+target.name, 'docker', 'run', '--rm',
               '-v', str(source)+':/helper.c:ro', '-v', str(target.parent)+':/out',
               IMAGE, 'aarch64-linux-gnu-gcc', '-O2', '-static', '-pthread', '/helper.c', '-o', '/out/'+target.name)
        call(ROOT, PYTHON, 'tools/atd-io/artifact.py', 'stamp', target, source)
    for script, out in (('build-block-mount.sh','block-mount-mu300.apk'),
                        ('build-hostapd.sh','wifi-sae'), ('build-iwinfo-ap-scan.sh','iwinfo-ap-scan')):
        logged('fusion-'+script.removesuffix('.sh'), 'sh', ROOT/'openwrt'/script,
               work/'artifacts/mu300-apks'/out)


def outputs(before, location, profile):
    paths = [p for p in (location/'release').rglob(profile+'-openwrt-*.zip')
             if p not in before and not any(part.startswith('.') for part in p.relative_to(location/'release').parts)]
    if len(paths) != 1:
        raise ValueError('Expected exactly one newly built release for '+profile)
    return paths[0]


def native_env(work, windows):
    # Same key as platforms/ums9632/tools/build-settings.py: one native build serves both platforms.
    revision = subprocess.check_output(['git','-C',str(ROOT),'rev-parse','HEAD:installer'], text=True).strip()
    folder = work/'artifacts/openwrt-tools'/revision[:7]
    env = os.environ.copy()
    env['OPENWRT_INSTALLER_SET'] = 'windows' if windows else 'all'
    env['OPENWRT_GUI_OPTIONAL'] = '0'
    desktop = [('OPENWRT_GUI_ARTIFACT', 'windows', 'windows-x64')]
    if not windows:
        desktop.append(('OPENWRT_GUI_MACOS_ARTIFACT', 'macos-arm64', 'macos-arm64'))
    for name, directory, _ in desktop:
        env.setdefault(name, str(folder/directory))
    sys.path.insert(0, str(ROOT/'installer'))
    gui = runpy.run_path(str(ROOT/'installer/package_gui.py'))
    source = gui['sources']()
    for key, _, platform in desktop:
        gui['validate_artifact'](env[key], platform, source)
    if not windows:
        key = 'OPENWRT_GUI_ANDROID_ARTIFACT'
        env.setdefault(key, str(folder/'android'))
        runpy.run_path(str(ROOT/'installer/package_android.py'))['artifact'](env[key])
    return env


def rootfs_helper_env(work):
    settings = runpy.run_path(str(PRO/'tools/build-settings.py'))['settings']
    _, _, layout = settings(workspace=work)
    prefix = runpy.run_path(str(PRO/'tools/u30pro-compiler.py'))['prefix'](layout)
    return {'STAGING_DIR': str(Path(prefix).parent.parent.parent),
            'SML_VOLTAGE_CC': prefix+'gcc', 'MODEM_LOADER_CC': prefix+'gcc'}


def clean_source_revision():
    if subprocess.check_output(['git', 'status', '--porcelain', '--ignore-submodules=none'],
                               cwd=ROOT, text=True).strip():
        raise ValueError('Build from committed firmware and installer sources')
    return subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=ROOT, text=True).strip()


def container_environment(preference):
    engines = ('docker', 'podman') if preference == 'auto' else (preference,)
    for engine in engines:
        executable = shutil.which(engine)
        if executable:
            break
    else:
        raise ValueError('Container engine not found: ' + ' or '.join(engines))
    if engine == 'docker':
        return engine, {}
    return engine, {
        'FUSION_PODMAN': str(Path(executable).absolute()),
        'PATH': str(ROOT/'tools/fusion-podman') + os.pathsep + os.environ.get('PATH', os.defpath),
    }


def require_linux_builder():
    if sys.platform != 'linux' or os.geteuid() != 0:
        raise ValueError('Run the Linux build with root permissions to preserve target filesystem ownership')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--workspace', type=Path, required=True)
    parser.add_argument('--jobs', type=int, default=4)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--container-engine', choices=('auto', 'podman', 'docker'), default='auto',
                        help='Container CLI for firmware builds (auto uses Docker if available, otherwise Podman)')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--compile-only', action='store_true',
                      help='Build firmware inputs on Linux without native installer binaries')
    mode.add_argument('--package-only', action='store_true',
                      help='Package firmware inputs prepared by --compile-only for this revision')
    editions = parser.add_mutually_exclusive_group()
    editions.add_argument('--all-installers', action='store_true',
                        help='Include Windows, Apple Silicon and Android installers (default: Windows)')
    editions.add_argument('--portable', action='store_true',
                         help='Use the cross-platform Python installer and host ADB')
    args = parser.parse_args(argv)
    work = args.workspace.expanduser().resolve()
    if not 1 <= args.jobs <= 256:
        parser.error('--jobs must be between 1 and 256')
    if args.compile_only and args.output:
        parser.error('--compile-only does not create a release ZIP')
    if work in (Path('/'), Path.home()):
        parser.error('Choose a dedicated build workspace')
    try:
        require_linux_builder()
        engine, container_env = container_environment(args.container_engine)
        release = runpy.run_path(str(RELEASE))
        with release['workspace_lock'](work/'fusion-build'):
            revision = clean_source_revision()
            prepared = work/'fusion-build/prepared-source.json'
            build_identity = {'source_commit': revision, 'container_engine': engine}
            if args.package_only and (not prepared.is_file() or
                                      json.loads(prepared.read_text()) != build_identity):
                raise ValueError('Run --compile-only in this workspace at the current source revision '
                                 'with the same container engine first')
            windows = not args.all_installers
            env = os.environ.copy() if args.compile_only or args.portable else native_env(work, windows)
            if args.portable:
                env['OPENWRT_GUI_OPTIONAL'] = '1'
            env.update(container_env)
            prior = {p for tree in (ROOT,PRO) for p in (tree/'release').rglob('*.zip')}
            if args.package_only:
                env.update(rootfs_helper_env(work))
                call(ROOT, PYTHON, 'tools/fusion-build.py', 'package', '--workspace', work, env=env)
            else:
                prepared.unlink(missing_ok=True)
                action = 'compile' if args.compile_only else 'build'
                call(ROOT, PYTHON, 'tools/build-release.py', action, '--workspace', work,
                     '--profiles', 'u30pro-6.18', 'f50pro-6.18', '--jobs', args.jobs,
                     '--label', 'fusion-pro-'+action, env=env)
                build_mu300(work, env, args.jobs)
                if args.compile_only:
                    if clean_source_revision() != revision:
                        raise ValueError('Sources changed during firmware compilation')
                    release['write_json'](prepared, build_identity)
                    print('Firmware inputs ready; use --package-only --portable or supply native installers')
                    return 0
                env.update(rootfs_helper_env(work))
                call(ROOT, PYTHON, 'tools/build-release.py', 'package', '--workspace', work,
                     '--profiles', MU300, '--label', 'fusion-mu300-release', env=env)
            if clean_source_revision() != revision:
                raise ValueError('Sources changed during release packaging')
            command = ['--portable'] if args.portable else ['--windows-only'] if windows else []
            for name, tree in (('mu300',ROOT), ('u30pro',PRO), ('f50pro',PRO)):
                command.extend(['--'+name+'-zip', outputs(prior, tree, name)])
            if args.output:
                command.extend(['--output', args.output.resolve()])
            call(ROOT, PYTHON, 'tools/fusion-build.py', 'bundle', *command, env=env)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, 'Fusion source build stopped: '+str(error)+'\n')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
