#!/usr/bin/env python3
"""Normalize Apple Clang constructs for UniXNU's Linux XNU toolchain."""
from __future__ import annotations

import argparse
from pathlib import Path

OLD = b'#define OS_PTRAUTH_SIGNED_PTR_AUTH_NULL(type) __ptrauth(ptrauth_key_process_independent_data, 1, ptrauth_string_discriminator(type), "authenticates-null-values")'
NEW = b'#define OS_PTRAUTH_SIGNED_PTR_AUTH_NULL(type) __ptrauth(ptrauth_key_process_independent_data, 1, ptrauth_string_discriminator(type))'
IO_DECL = (
    '\tkern_return_t CallPlatformFunction_Impl(OSString *functionName, bool waitForFunction,\n'
    '\t    OSDictionary *inParam, OSDictionary **outParam);\n\n'
)
IO_ANCHOR = '\tfriend class IOUserServer;\n'

def _files(tree: Path):
    # Do not traverse compiler outputs, binary files or symlinks to other trees.
    for name in ('base.h', 'IOCircularDataQueueImplementation.h'):
        for path in tree.rglob(name):
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(tree.resolve()):
                yield path


def patch_headers(tree: Path) -> int:
    if not tree.is_dir():
        raise ValueError(f'missing tree: {tree}')
    changed = 0
    for path in _files(tree):
        data = path.read_bytes()
        if OLD in data:
            path.chmod(path.stat().st_mode | 0o200)
            path.write_bytes(data.replace(OLD, NEW))
            changed += 1
    return changed


def patch_io_service(tree: Path) -> int:
    changed = 0
    for path in tree.rglob('IOService.h'):
        if path.is_symlink() or not path.resolve().is_relative_to(tree.resolve()):
            continue
        text = path.read_text(encoding='utf-8')
        if 'CallPlatformFunction_Impl(OSString *functionName' in text:
            continue
        if IO_ANCHOR not in text:
            continue
        if text.count(IO_ANCHOR) != 1:
            raise ValueError(f'ambiguous IOService declaration anchor: {path}')
        path.chmod(path.stat().st_mode | 0o200)
        path.write_text(text.replace(IO_ANCHOR, IO_DECL + IO_ANCHOR), encoding='utf-8')
        changed += 1
    return changed


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', type=Path, required=True)
    args = parser.parse_args()
    headers = patch_headers(args.tree)
    declarations = patch_io_service(args.tree)
    print(f'patched headers={headers} io_service={declarations}')


if __name__ == '__main__':
    main()
