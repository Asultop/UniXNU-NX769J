#!/usr/bin/env python3
"""Add an EDL action to the menu a payload image carries.

scripts/unixnu/payload.py writes EFI/UniXNU/unixnu.toml with a fixed entry list
(xnu, optional install, reset, shutdown, optional tools) and takes no extra
entries from board.toml, so a board cannot ask for one there. This rewrites that
file inside an already built payload, before an image is packed, and is
idempotent.

The action itself is implemented in the menu application by
firmware/menu/edl.py: a platform-specific reset whose reason is "EDL", which is
how Qualcomm's reset handler enters download mode.

Usage:
    python3 scripts/add-edl-menu-entry.py out/r12/payload.img
"""
import sys
from pathlib import Path

ENTRY = '[[entry]]\nid = "edl"\ntitle = "EDL (9008)"\ntype = "action"\naction = "edl"\n'
CONFIG = '/EFI/UniXNU/unixnu.toml'
ANCHOR = '[[entry]]\nid = "reset"'


def main(argv):
    if len(argv) != 2:
        raise SystemExit(__doc__)
    image = Path(argv[1])
    if not image.is_file():
        raise SystemExit(f'{image} is not a file')
    from pyfatfs.PyFatFS import PyFatFS

    fat = PyFatFS(str(image))
    try:
        text = fat.readbytes(CONFIG).decode('utf-8')
        if 'id = "edl"' in text:
            print(f'{image}: already carries the EDL entry')
            return 0
        if text.count(ANCHOR) != 1:
            raise SystemExit(f'{image}: menu anchor matched {text.count(ANCHOR)} times')
        text = text.replace(ANCHOR, ENTRY + ANCHOR, 1)
        fat.writebytes(CONFIG, text.encode('utf-8'))
        readback = fat.readbytes(CONFIG).decode('utf-8')
        if 'id = "edl"' not in readback or 'action = "edl"' not in readback:
            raise SystemExit(f'{image}: the entry did not survive the write')
    finally:
        fat.close()
    print(f'{image}: EDL entry added')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
