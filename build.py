#!/usr/bin/env python3
"""Package the Calibre OPDS Client plugin into a distributable .zip archive."""

import pathlib
import zipfile

ROOT = pathlib.Path(__file__).resolve().parent
DIST = ROOT / 'dist'
ARCHIVE = DIST / 'calibre-opds-client.zip'

PLUGIN_FILES = [
    'plugin-import-name-opds_client.txt',
    '__init__.py',
    'ui.py',
    'opds_client.py',
    'dialog.py',
    'config.py',
]


def build() -> pathlib.Path:
    DIST.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(ARCHIVE, 'w', compression=zipfile.ZIP_DEFLATED) as zf:
        for rel in PLUGIN_FILES:
            path = ROOT / rel
            if path.exists():
                zf.write(path, arcname=rel)
    return ARCHIVE


if __name__ == '__main__':
    out = build()
    print(f'Built plugin archive: {out}')
