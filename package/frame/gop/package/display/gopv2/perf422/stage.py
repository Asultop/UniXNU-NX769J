#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Apply the submit prefix change to a fresh D94AP NativeMetal V2 export."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
REV = '2ff51c48d99817a3ae586108388e8a3af4cd219b'
UNIT = 'objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm'
STOCK = 'ce8ee3fced76bc23ac57c96aad3ded8be02ba780f1525153cb065f8c0c73556a'
PATCH = '0001-submit-prefix.patch'
PATCH_HASH = '1158f3e683a9bfe90e4a72aa86795b80e42b250e7b8d76ac5eecd2f3cd5dc9b6'
RESULT = 'b459cbc0afc8c622fc1396b24c7c32d4cfc15ee91638154e2df98fca1d070361'


def pinned(path, expected):
    data = path.read_bytes()
    if path.resolve(strict=True) != path or sha256(data).hexdigest() != expected:
        raise ValueError('Unexpected NativeMetal input ' + str(path))
    return data


def receipt():
    return dict(revision=REV, unit=UNIT, original_sha256=STOCK, patch=PATCH,
                patch_sha256=PATCH_HASH, result_sha256=RESULT)


def validate(metal):
    metal = metal.resolve(strict=True)
    rev = metal / '.driver-rev'
    if (metal / '.git').exists() or (rev.exists() and rev.read_text().strip() != REV):
        raise ValueError('Expected unpacked NativeMetal ' + REV)
    return metal / UNIT


def check(metal):
    pinned(HERE / PATCH, PATCH_HASH)
    pinned(validate(metal), RESULT)
    return receipt()


def apply(metal):
    """Call after the D94AP ABI change and D94Display.inc, before inventory."""
    unit = validate(metal)
    if (metal / '.driver-rev').exists():
        raise ValueError('Refusing a sealed source export')
    original = pinned(unit, STOCK)
    patch = pinned(HERE / PATCH, PATCH_HASH)
    with tempfile.TemporaryDirectory(prefix='.submit-', dir=metal) as name:
        work = Path(name).resolve()
        temp = work / UNIT
        temp.parent.mkdir(parents=True)
        temp.write_bytes(original)
        subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--no-index', '--whitespace=error', '-'],
                       cwd=work, env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(work.parent)),
                       input=patch, check=True)
        pinned(temp, RESULT)
        pinned(unit, STOCK)
        os.replace(temp, unit)
    return check(metal)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('metal', type=Path)
    parser.add_argument('--check', action='store_true')
    args = parser.parse_args()
    print(json.dumps((check if args.check else apply)(args.metal), indent=2))
