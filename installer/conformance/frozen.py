"""The host Python installer as the conformance baselines were recorded with it, frozen in G5 (frozen-r2/).

G5 retired the host-side Python installer (tools/fusion-install.py, fusion_driver.py, fusion_remote.py,
desktop/installer.py, installer/backend_entry.py, resources.py and the host-only modules of installer/backend).
The products have not carried it since G6f (D57), but the synthetic conformance bundle (make_bundle.py,
r2_package.py) still holds it byte for byte, the fake device and the engine's vector generator use some of
its modules as test helpers, and the baselines were recorded with that bundle. frozen-r2/ keeps those files
at their repository paths. Nothing runs them as an installer; the Python reference (reference.py) went with
them, and the first layer of the baselines is now a frozen golden file.

src(PATH) is the frozen copy of a repository file when there is one, else the repository's own: a frozen
copy wins, so a file G5 changed in the repository (installer/backend/package.py, desktop/README.md and
desktop/START-HERE.md) keeps its recorded bytes in the bundle. backend() imports installer/backend with its
frozen modules on the package's search path.
"""
from pathlib import Path
import sys

TOP = Path(__file__).resolve().parents[2]
FROZEN = Path(__file__).resolve().parent / 'frozen-r2'


def src(path):
    """The file at repository path PATH (a str or PurePosixPath relative to the top): its frozen copy if any."""
    frozen = FROZEN / path
    return frozen if frozen.exists() else TOP / path


def listing(path):
    """The files under repository directory PATH, frozen or not, as sorted paths relative to it."""
    names = set()
    for root in (TOP / path, FROZEN / path):
        if root.is_dir():
            names.update(p.relative_to(root).as_posix() for p in root.rglob('*')
                         if p.is_file() and '__pycache__' not in p.parts and p.suffix != '.pyc')
    return sorted(names)


def backend():
    """installer/backend, importable with its frozen modules: the repository's directory first, so a module
    still kept there is that one."""
    installer = str(TOP / 'installer')
    if installer not in sys.path:
        sys.path.insert(0, installer)
    import backend as package
    frozen = str(FROZEN / 'installer/backend')
    if frozen not in package.__path__:
        package.__path__.append(frozen)
    return package
