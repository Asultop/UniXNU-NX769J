#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Apply the reviewed V2 backend change to a fresh NativeMetal source export."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REV = '2ff51c48d99817a3ae586108388e8a3af4cd219b'
UNIT = 'rust/backend-xnu-adreno/src/lib.rs'
STOCK = '9eb7d7a0d80eb6c663db430e4f8d922646202d0208488ba4960740149e65478c'
PATCH = '0001-validate-shared-mapping.patch'
PATCH_HASH = 'b3b0d6031949008dcee3a395874e66e7a2fadc266034a34103d77e9edef4e23f'
RESULT = 'f89349de9ba68b286fde99ea4408dd95a7140f5f412b6ef5e1f757f623f28a61'


def pinned(path: Path, expected: str) -> bytes:
    data = path.read_bytes()
    if path.is_symlink() or sha256(data).hexdigest() != expected:
        raise ValueError('Unexpected NativeMetal input ' + str(path))
    return data


def receipt():
    return dict(revision=REV, unit=UNIT, original_sha256=STOCK, patch=PATCH,
                patch_sha256=PATCH_HASH, result_sha256=RESULT)


def check(metal: Path):
    pinned(HERE / PATCH, PATCH_HASH)
    pinned(metal / UNIT, RESULT)
    return receipt()


def apply(metal: Path):
    """Run before the caller inventories the official source and writes .driver-rev."""
    metal = metal.resolve(strict=True)
    unit = metal / UNIT
    rev = metal / '.driver-rev'
    if (metal / '.git').exists() or unit.resolve(strict=True) != unit:
        raise ValueError('Use a fresh, unpacked NativeMetal tree')
    if rev.exists() and rev.read_text().strip() != REV:
        raise ValueError('NativeMetal revision mismatch')
    original = pinned(unit, STOCK)
    patch = pinned(HERE / PATCH, PATCH_HASH)
    # Do not write an unchecked patch result or run git in the caller's repository.
    with tempfile.TemporaryDirectory(prefix='nm-shared-') as name:
        work = Path(name).resolve()
        temp = work / UNIT
        temp.parent.mkdir(parents=True)
        temp.write_bytes(original)
        subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--no-index', '--whitespace=error', '-'],
                       cwd=work, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(work.parent)),
                       input=patch, check=True)
        new = pinned(temp, RESULT)
    unit.write_bytes(new)
    return check(metal)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('metal', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    print(json.dumps((check if args.check else apply)(args.metal), indent=2))
