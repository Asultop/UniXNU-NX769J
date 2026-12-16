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


def fit_last_const(layout):
    """Map only whole 4 KiB pages before the first retained D94AP constant."""
    name = '__LASTDATA_CONST'
    segment = layout.segment(name)
    room = layout.room('__DATA_CONST', layout.placements[name]) & ~4095
    if room >= segment['size']:
        return
    native = layout.native
    sections = [(s['name'], s['va'] - segment['va'], s['size'])
                for s in native.sections if s['segment'] == name]
    start, end = segment['va'], segment['va'] + segment['size']
    offset = segment['fileoff']
    if (room < 4096 or segment['size'] != 16384 or segment['filesize'] != 16384 or
            sections != [('__mod_init_func', 0, 8)] or offset + 16384 > len(native.data) or
            any(native.data[offset + 8:offset + 16384]) or
            [site for site in native.fixups() if start <= site < end] != [start] or
            any(start + room <= target < end for target, *_ in native.fixups().values()) or
            any(start + room <= symbol < end for symbol in native.symbols())):
        raise ValueError('D94AP __LASTDATA_CONST does not fit without discarding live bytes')
    layout.mapped[name] = room


def stage_layout(kit):
    # Keep the upstream emitter and overlap checks. Both its byte copy and
    # Mach-O load command writer already use Layout.span for short mappings.
    path = kit / 'fileset_layout.py'
    if not path.is_file():
        return  # A packaging fixture can omit the emitter implementation.
    image = kit / 'kc_image.py'
    image_source = image.read_text()
    import_guard = "        if imports:\n            raise ValueError('Chained fixup imports are not supported')\n"
    if image_source.count(import_guard) != 1:
        raise ValueError('Unexpected chained-fixup import guard')
    image_source = image_source.replace(import_guard,
        '        # Imports belong to bind fixups; the chain walk below skips them.\n')
    bind_guard = "                        if (value >> 62) & 1:\n                            raise ValueError('Chained binds are not supported')\n"
    if image_source.count(bind_guard) != 1:
        raise ValueError('Unexpected chained-fixup bind guard')
    image.write_text(image_source.replace(bind_guard,
        '                        if (value >> 62) & 1:\n'
        '                            if not step:\n'
        '                                break\n'
        '                            site += step * 4\n'
        '                            continue\n'))
    for file, pin in ((path, '85e23971aab0342896ead15069ae309272f5a08bcfa21a68e599ff3b5e672151'),
                      (kit / 'fileset_segmented.py', 'bbefc290f5b5c02bbd740aaf8de6d940ea1101c3c62add75926267888beb1794')):
        if hashlib.sha256(file.read_text().encode()).hexdigest() != pin:
            raise ValueError('Review changed XnuPrelink mapping code before adapting D94AP')
    import inspect
    marker = "        self.reserve('__LASTDATA_CONST', align(self.end('__DATA_CONST')))"
    source = path.read_text()
    if source.count(marker) != 1:
        raise ValueError('Unexpected XnuPrelink constant placement')
    source = source.replace(marker, marker + '\n        fit_last_const(self)')
    path.write_text(source + '\n\n' + inspect.getsource(fit_last_const))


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
        stage_layout(local)
        shutil.copyfile(fixture, local / 'fixtures' / FIXTURE)
        return subprocess.call([sys.executable, str(local / 'emit_prelink.py'), *args], cwd=tree)


if __name__ == '__main__':
    sys.exit(run(TREE, sys.argv[1:]))
