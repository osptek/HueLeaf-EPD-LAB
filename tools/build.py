"""Build the Community desktop and stdio server. No installation, downloads, or registration."""
from __future__ import annotations

import argparse
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
MODULES = (
    'bridge', 'core', 'decode_movie', 'desktop_api', 'desktop_dispatch',
    'desktop_receipts', 'dw', 'hardware', 'integration', 'lab', 'library',
    'mcp_schemas', 'motion', 'motion_profiles', 'motion_schedule', 'optics',
    'palette', 'solver_port', 'dataset_export', 'graph', 'trainer', 'model_store', 'model_tools',
)


def copy(src, dest):
    if not src.is_file() or src.resolve() != src:
        raise RuntimeError(f'Missing file or redirected input: {src}')
    dest.parent.mkdir(exist_ok=True, parents=True)
    if dest.parent.resolve() != dest.parent:
        raise RuntimeError(f'Redirected output: {dest}')
    if dest.exists():
        if dest.read_bytes() == src.read_bytes():
            return
        raise FileExistsError(dest)
    shutil.copyfile(src, dest)


def tree(src, dest, *, wheel=False):
    for p in sorted(src.rglob('*')):
        if not p.is_file():
            continue
        rel = p.relative_to(src)
        if wheel and (set(rel.parts) & {'tests', '__pycache__', 'include', 'test'}
                      or p.suffix in {'.pyc', '.pdb', '.pyi', '.lib'}
                      or p.name in {'direct_url.json', 'RECORD', 'REQUESTED', 'INSTALLER'}):
            continue
        copy(p, dest / rel)


def pack_python(dest):
    # An app-local Windows runtime is optional. Build from a clean, dedicated environment.
    # Only copy the named packages. Never copy an entire site-packages or virtualenv.
    src = Path(sys.base_prefix).resolve()
    label = 'python' + str(sys.version_info.major) + str(sys.version_info.minor)
    for name in ('python.exe', 'python3.dll', label + '.dll', 'vcruntime140.dll', 'vcruntime140_1.dll', 'LICENSE.txt'):
        copy(src / name, dest / name)
    for f in sorted((src / 'DLLs').iterdir()):
        if f.suffix.lower() in ('.pyd', '.dll') and not f.name.startswith(('_test', '_ctypes_test', '_tkinter', 'tcl', 'tk8')):
            copy(f, dest / 'DLLs' / f.name)
    (dest / (label + '._pth')).write_text(label + '.zip\nDLLs\nLib\\site-packages\n', encoding='ascii')
    exclude = {'test', 'tests', 'site-packages', '__pycache__', 'idlelib', 'tkinter', 'turtledemo', 'ensurepip', 'venv'}
    with zipfile.ZipFile(dest / (label + '.zip'), 'x') as z:
        for root, dirs, names in os.walk(src / 'Lib'):
            dirs[:] = sorted(set(dirs) - exclude)
            for name in sorted(names):
                f = Path(root) / name
                if f.suffix in ('.py', '.pickle', '.txt') and f.resolve() == f:
                    z.writestr(zipfile.ZipInfo(f.relative_to(src / 'Lib').as_posix()), f.read_bytes())
    out = dest / 'Lib' / 'site-packages'
    for name, module in (('Pillow', 'PIL'), ('pyserial', 'serial'), ('numpy', 'numpy')):
        dist = importlib.metadata.distribution(name)
        site = Path(dist.locate_file('')).resolve()
        metadata, = site.glob(name + '-' + dist.version + '.dist-info')
        tree(site / module, out / module, wheel=True)
        tree(metadata, out / metadata.name, wheel=True)
        for q in site.glob(name.lower() + '.libs'):
            tree(q, out / q.name, wheel=True)


def pack_dotnet(dotnet, out):
    root = dotnet.parent
    base = 'Microsoft.NETCore.App'
    wpf = 'Microsoft.WindowsDesktop.App'
    candidates = [d.name for d in (root / 'host/fxr').glob('8.0.*')
                  if d.name.split('.')[-1].isdigit() and
                  all((root / 'shared' / k / d.name).is_dir() for k in (base, wpf))]
    if not candidates:
        raise RuntimeError('Install matching .NET 8 x64 desktop and core runtimes')
    ver = max(candidates, key=lambda v: int(v.split('.')[-1]))
    copy(root / 'host/fxr' / ver / 'hostfxr.dll', out / 'hostfxr.dll')
    for kind in (base, wpf):
        part = Path('shared') / kind / ver
        tree(root / part, out / part)
    for file in ('LICENSE.txt', 'ThirdPartyNotices.txt'):
        copy(root / file, out / 'licenses' / ('dotnet-' + file))
    return ver


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path, default=ROOT / 'artifacts/win-x64')
    parser.add_argument('--portable', action='store_true', help='Bundle local x64 runtimes, without optional video and camera tools')
    args = parser.parse_args()
    if sys.platform != 'win32' or sys.maxsize <= 2**32 or sys.version_info[:2] not in ((3, 11), (3, 12)):
        parser.error('Use 64-bit CPython 3.11 or 3.12 on Windows')
    where = shutil.which('dotnet')
    if where is None:
        parser.error('Install the .NET 8 SDK for Windows x64')
    dotnet = Path(where).resolve()
    packages = {k: importlib.metadata.version(k) for k in ('Pillow', 'pyserial', 'numpy')}
    if args.portable and packages != {'Pillow': '13.0.0', 'pyserial': '3.5', 'numpy': '2.3.5'}:
        parser.error('Use the package versions in requirements.txt for a portable build')
    out = args.out.resolve()
    if out.exists() and any(out.iterdir()):
        parser.error('Choose a new or empty --out directory. Existing builds are never overwritten.')
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='hl-community-') as temp:
        env = dict(os.environ, DOTNET_CLI_HOME=temp, DOTNET_NOLOGO='1', DOTNET_CLI_TELEMETRY_OPTOUT='1',
                   DOTNET_CLI_WORKLOAD_UPDATE_NOTIFY_DISABLE='true', DOTNET_ADD_GLOBAL_TOOLS_TO_PATH='0')
        for project in ('Desktop', 'Mcp'):
            subprocess.run([dotnet, 'publish', ROOT / project / (project + '.csproj'), '-c', 'Release',
                            '--artifacts-path', Path(temp) / 'build', '-o', out,
                            '-p:UseSharedCompilation=false', '-p:NuGetAudit=false', '--nologo'],
                           cwd=ROOT, env=env, check=True)
    engine = out / 'Engine'
    for basename in MODULES:
        copy(ROOT / 'Engine' / (basename + '.py'), engine / (basename + '.py'))
    for f in ('advanced.json', 'wave.json'):
        copy(ROOT / 'Engine/examples' / f, engine / 'examples' / f)
    for key in ('e6n4', 'e6f4', 'e6q6', 'e6f6'):
        src = ROOT / 'Engine' / 'palettes' / (key + '.json')
        copy(src, engine / 'palettes' / src.name)
    for f in ('LICENSE', 'README.md', 'README.en.md', 'NOTICE.md', 'docs/solver.md', 'docs/hardware.md', 'docs/media.md',
              'examples/merge-hold.json', 'examples/solver.py', 'docs/training.md', 'docs/training.en.md',
              'tools/train.py', 'tools/dataset.py','examples/make_training_data.py','requirements.txt',
              'docs/images/workbench.png','docs/images/training.png','docs/mcp.md',
              'docs/firmware.md', 'docs/firmware.en.md',
              'docs/dataset.md','docs/dataset.en.md','docs/model-format.md'):
        if f in ('docs/hardware.md', 'docs/training.md', 'docs/training.en.md'):
            # Test and board source references are paths in the source distribution.
            import re
            text=(ROOT / f).read_text(encoding='utf-8')
            text=re.sub(r'\[([^\]]+)\]\(\.\./((?:tests|firmware)/[^)]+)\)', r'\1 (`\2`)', text)
            (out / f).write_text(text, encoding='utf-8', newline='\n')
        else:
            copy(ROOT / f, out / f)
    versions = {'edition': 'community', 'version': '2.0.0', 'python': platform.python_version(), 'packages': packages}
    for f in ('libffi.txt', 'pySerial.txt'):
        copy(ROOT / 'licenses' / f, out / 'licenses' / f)
    if args.portable:
        pack_python(engine / 'python')
        versions['dotnet'] = pack_dotnet(dotnet, out)
    else:
        (engine / 'python.path').write_text(str(Path(sys.executable).resolve()) + '\n', encoding='utf-8')
    (out / 'versions.json').write_text(json.dumps(versions, indent=2) + '\n', encoding='utf-8')
    print('Built', out)


if __name__ == '__main__':
    main()
