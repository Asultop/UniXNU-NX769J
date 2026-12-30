#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Apply the submit handoff after perf423 on an unsealed NativeMetal export."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent / 'perf423/stage.py'))
UNIT = BASE['UNIT']
STOCK = 'c0aab789df37e4285dabd23f7a6a44aa5082f0781854d4b5db8de5628a094fe1'
RESULT = '47e398b277c7f82478ea69cd5786b712f01cdc49440d0a05e0a0d6c3fdc1d693'
PATCH = '0001-submit-handoff.patch'
PATCH_HASH = '8f857095523c8fd62289329516c1c0a61cd53d02934cd4471ba53a8e53ac28cb'
pinned = BASE['BASE']['pinned']


def validate(metal):
    if BASE['RESULT'] != STOCK:
        raise ValueError('Unexpected import collector')
    unit, _ = BASE['validate'](metal)
    return unit, pinned(HERE / PATCH, PATCH_HASH)


def check(metal):
    unit, _ = validate(metal)
    pinned(unit, RESULT)
    imports = dict(revision=BASE['REV'], unit=UNIT, original_sha256=BASE['STOCK'],
                   result_sha256=STOCK, patch=BASE['PATCH'], patch_sha256=BASE['PATCH_HASH'],
                   submit=BASE['BASE']['receipt'](), dependencies=BASE['RUST'])
    return dict(revision=BASE['REV'], unit=UNIT, original_sha256=STOCK, result_sha256=RESULT,
                patch=PATCH, patch_sha256=PATCH_HASH, imports=imports, submit=imports['submit'])


def apply(metal):
    metal = metal.resolve(strict=True)
    if (metal / '.driver-rev').exists():
        raise ValueError('Sealed source export')
    BASE['check'](metal)
    unit, patch = validate(metal)
    with tempfile.TemporaryDirectory(dir=metal, prefix='.handoff-') as tmp:
        work = Path(tmp)
        temp = work / UNIT
        temp.parent.mkdir(parents=True)
        temp.write_bytes(pinned(unit, STOCK))
        subprocess.run(['git', '-c', 'core.autocrlf=false', 'apply', '--no-index',
                        '--whitespace=error', '-'], cwd=work, input=patch, check=True,
                       env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(metal)))
        pinned(temp, RESULT)
        pinned(unit, STOCK)
        os.replace(temp, unit)
    return check(metal)


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('metal', type=Path)
    cli.add_argument('--check', action='store_true')
    args = cli.parse_args()
    print(json.dumps((check if args.check else apply)(args.metal), indent=2))
