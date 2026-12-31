#!/usr/bin/env python3
"""Repair legacy-encoded Python source in dwarf_python_api safely.

Run from the astro_dwarf_session repository root:
    python fix_source_encoding.py

Pass a different path if required:
    python fix_source_encoding.py path/to/websockets_testV2.py
"""
from __future__ import annotations

import argparse
import ast
from pathlib import Path
import shutil
import sys

DEFAULT = Path('dwarf_python_api/lib/websockets_testV2.py')


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('file', nargs='?', type=Path, default=DEFAULT)
    args = parser.parse_args()
    path = args.file
    if not path.is_file():
        print(f'ERROR: file not found: {path}', file=sys.stderr)
        return 2
    raw = path.read_bytes()
    try:
        raw.decode('utf-8')
    except UnicodeDecodeError:
        pass
    else:
        print(f'Already UTF-8; no changes made: {path}')
        return 0

    # Windows-1252 is a plausible legacy encoding given the observed 0xE9.
    # Do not silently replace undecodable bytes or overwrite any existing backup.
    try:
        source = raw.decode('cp1252')
        ast.parse(source, filename=str(path))
    except (UnicodeDecodeError, SyntaxError) as exc:
        print(f'ERROR: cannot safely decode/parse as Windows-1252: {exc}', file=sys.stderr)
        return 1

    backup = path.with_name(path.name + '.encoding-backup')
    if backup.exists():
        print(f'ERROR: backup already exists; refusing to overwrite it: {backup}', file=sys.stderr)
        return 1

    converted = source.encode('utf-8')
    # Validate the resulting UTF-8 source before touching the original.
    try:
        ast.parse(converted.decode('utf-8'), filename=str(path))
    except SyntaxError as exc:
        print(f'ERROR: converted source does not parse: {exc}', file=sys.stderr)
        return 1

    shutil.copy2(path, backup)
    try:
        path.write_bytes(converted)
    except OSError as exc:
        shutil.copy2(backup, path)
        print(f'ERROR: failed to write; restored backup: {exc}', file=sys.stderr)
        return 1
    print(f'Converted to UTF-8: {path}')
    print(f'Original preserved at: {backup}')
    print('Next: run `python -m py_compile ' + str(path) + '`')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
