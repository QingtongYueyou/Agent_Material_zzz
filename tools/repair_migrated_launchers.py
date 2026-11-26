"""Repair pip/uvicorn launchers after a Windows environment migration.

Preview by default; pass --apply to regenerate launchers with backups.
Run using conda run -n agno-assist python tools/repair_migrated_launchers.py.
"""

import argparse
import importlib.metadata
from pathlib import Path
import shutil
import sys

from pip._vendor.distlib.scripts import ScriptMaker


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--apply', action='store_true')
    args = parser.parse_args()
    if sys.platform != 'win32':
        parser.error('This repair is for Windows launchers only.')
    scripts = Path(sys.executable).parent / 'Scripts'
    maker = ScriptMaker(None, str(scripts))
    maker.executable = sys.executable
    maker.clobber = True
    maker.variants = {''}
    for package, names in (
        ('pip', ['pip', 'pip3', f'pip{sys.version_info.major}.{sys.version_info.minor}']),
        ('uvicorn', ['uvicorn']),
    ):
        entry = next(ep for ep in importlib.metadata.distribution(package).entry_points
                     if ep.group == 'console_scripts' and ep.name == package)
        for name in names:
            target = scripts / f'{name}.exe'
            if not target.is_file():
                continue
            data = target.read_bytes()
            # distlib appends the interpreter shebang directly before its ZIP.
            zip_start = data.find(b'PK\x03\x04')
            shebang_start = data.rfind(b'#!', 0, zip_start)
            if zip_start < 0 or shebang_start < 0:
                raise RuntimeError(f'Unrecognized launcher: {target}')
            old = data[shebang_start + 2:zip_start].strip().decode('utf-8').strip('"')
            if Path(old) == Path(sys.executable):
                print(f'OK: {name}')
                continue
            if Path(old).is_file():
                raise RuntimeError(f'Refusing to replace a launcher for an existing interpreter: {old}')
            print(f'{name}: {old} -> {sys.executable}')
            if args.apply:
                backup = target.with_suffix('.exe.pre-migration.bak')
                if backup.exists():
                    raise RuntimeError(f'Backup already exists: {backup}')
                shutil.copy2(target, backup)
                maker.make(f'{name} = {entry.value}')


if __name__ == '__main__':
    main()
