#!/usr/bin/env python3
"""Print the version from ripstation.py, or the CHANGELOG notes for it.
  release_notes.py version        -> 21.0.0
  release_notes.py notes [X.Y.Z]  -> the CHANGELOG section for that version (exit 1 if missing/empty)"""
import os, re, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def version():
    m = re.search(r"^VERSION = '(\d+\.\d+\.\d+)'", open(os.path.join(ROOT, 'ripstation.py'), encoding='utf-8').read(), re.M)
    if not m:
        sys.exit('VERSION not found in ripstation.py')
    return m.group(1)


def notes(v):
    text = open(os.path.join(ROOT, 'CHANGELOG.md'), encoding='utf-8').read()
    m = re.search(r'^## \[' + re.escape(v) + r'\][^\n]*\n(.*?)(?=^## |^---\s*$|\Z)', text, re.M | re.S)
    if not m or not m.group(1).strip():
        sys.exit(f'CHANGELOG.md has no notes for {v}')
    return m.group(1).strip()


if __name__ == '__main__':
    cmd = sys.argv[1] if len(sys.argv) > 1 else 'version'
    if cmd == 'version':
        print(version())
    elif cmd == 'notes':
        print(notes(sys.argv[2] if len(sys.argv) > 2 else version()))
    else:
        sys.exit(__doc__)
