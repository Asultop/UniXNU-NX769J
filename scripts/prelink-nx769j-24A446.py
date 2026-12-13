#!/usr/bin/env python3
"""Run the shared fileset matcher with D94AP evidence in a private directory."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile


TREE = Path(__file__).resolve().parents[1]
FIXTURE = 'fileset-d94ap-24A446-symbols.json'


def run(tree, args):
    kit = tree / 'kits/XnuPrelink'
    fixture = tree / 'patches/xnuprelink' / FIXTURE
    pins = json.loads(fixture.read_text())['inputs']
    parser = argparse.ArgumentParser(allow_abbrev=False, add_help=False)
    for name in ('kernel', 'prelinked', 'fileset-reference', 'output'):
        parser.add_argument('--' + name, required=True, type=Path, action='append')
    parser.add_argument('--slide')
    parser.add_argument('--root', action='append')
    parser.add_argument('--early-security-init', action='append')
    options = parser.parse_args(args)
    # Resolve paths relative to the same directory as the subprocess. The
    # upstream parser accepts abbreviations, so only forward known arguments.
    def source(paths):
        if len(paths) != 1:
            raise ValueError('Expected exactly one file per prelink input')
        return tree / paths[0]

    if len(options.output) != 1:
        raise ValueError('Expected one candidate path')
    with source(options.prelinked).open('rb') as stream:
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
    if pins != {'kernelcache_sha256': digest, 'entry': 'com.apple.kernel'}:
        raise ValueError('D94AP symbol evidence does not match this kernelcache')
    for paths in (options.kernel, options.fileset_reference):
        with source(paths).open('rb') as stream:
            header = stream.read(32)
        if len(header) != 32 or struct.unpack_from('<4I', header) != (0xfeedfacf, 0x100000c, 0xc0000002, 2):
            raise ValueError('Expected an arm64e.kernel MH_EXECUTE input')
    # The matcher discovers fixtures relative to its own file and includes their
    # hashes in the map signature. Never modify a shared XnuPrelink checkout.
    with tempfile.TemporaryDirectory(dir=tree / 'build', prefix='prelink-d94ap-') as work:
        local = Path(work) / 'XnuPrelink'
        shutil.copytree(kit, local, ignore=shutil.ignore_patterns('.git', '__pycache__'))
        shutil.copyfile(fixture, local / 'fixtures' / FIXTURE)
        return subprocess.call([sys.executable, str(local / 'emit_prelink.py'), *args], cwd=tree)


if __name__ == '__main__':
    sys.exit(run(TREE, sys.argv[1:]))
