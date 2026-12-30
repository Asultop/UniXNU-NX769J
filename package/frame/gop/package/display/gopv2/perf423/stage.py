#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Extend a fresh R422 NativeMetal export with the upstream empty import fast path."""
import argparse
import json
import os
from pathlib import Path
import runpy
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
BASE = runpy.run_path(str(HERE.parent / 'perf422/stage.py'))
UNIT = BASE['UNIT']
REV = BASE['REV']
STOCK = 'b459cbc0afc8c622fc1396b24c7c32d4cfc15ee91638154e2df98fca1d070361'
PATCH = '0001-empty-imports.patch'
PATCH_HASH = 'c933ce78cb7a82d86a3dcf9b055d97bb56dd0e0e50849dbf82ba631b4cfa4029'
RESULT = 'c0aab789df37e4285dabd23f7a6a44aa5082f0781854d4b5db8de5628a094fe1'
RUST = {
    'rust/native-metal-v2-ffi/src/lib.rs':
        'd4d2d7357841f5a0ead8add377a3a5fe1ee256070c272db33e235304691ea43e',
    'rust/metal-plan/src/resource.rs':
        '5c9a7e24b304b98d2e46b5fca15a10576d0dc9074b9bdc9ad60da20a9314fb44',
    'rust/metal-plan/src/batch_builder.rs':
        'd6501a7f62f137eb8a97304e0f62c7c739d2a962c5c651a6d4336f505cdc4176',
}


def render(metal, old, patch, *, reverse=False):
    with tempfile.TemporaryDirectory(prefix='.roots-', dir=metal) as name:
        work = Path(name).resolve()
        temp = work / UNIT
        temp.parent.mkdir(parents=True)
        temp.write_bytes(old)
        cmd = ['git', '-c', 'core.autocrlf=false', 'apply', '--no-index', '--whitespace=error']
        if reverse:
            cmd.append('--reverse')
        subprocess.run(cmd + ['-'], cwd=work, input=patch, check=True,
                       env=dict(os.environ, GIT_CEILING_DIRECTORIES=str(work.parent)))
        BASE['pinned'](temp, STOCK if reverse else RESULT)
        if not reverse:
            BASE['pinned'](metal / UNIT, STOCK)
            os.replace(temp, metal / UNIT)


def validate(metal):
    unit = BASE['validate'](metal)
    if BASE['RESULT'] != STOCK:
        raise ValueError('Incompatible queue stage')
    for file, expected in RUST.items():
        BASE['pinned'](metal / file, expected)
    return unit, BASE['pinned'](HERE / PATCH, PATCH_HASH)


def check(metal):
    metal = metal.resolve(strict=True)
    unit, _ = validate(metal)
    BASE['pinned'](unit, RESULT)
    return dict(revision=REV, unit=UNIT, original_sha256=STOCK,
                result_sha256=RESULT, patch=PATCH, patch_sha256=PATCH_HASH,
                submit=BASE['receipt'](), dependencies=RUST)


def apply(metal):
    metal = metal.resolve(strict=True)
    unit, patch = validate(metal)
    if (metal / '.driver-rev').exists():
        raise ValueError('Sealed source export')
    BASE['check'](metal)
    render(metal, BASE['pinned'](unit, STOCK), patch)
    return check(metal)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('metal', type=Path)
    parser.add_argument('--check', action='store_true')
    options = parser.parse_args()
    print(json.dumps((check if options.check else apply)(options.metal), indent=2))
