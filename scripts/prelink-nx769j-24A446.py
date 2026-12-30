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


def fit_wifi(layout):
    """Use separate permanent holes for WCN tables and mutable state."""
    names = {s['name'] for s in layout.native.segments}
    regions = {'__NXWIFI_RO': ('__PRELINK_TEXT', 1), '__NXWIFI_RW': ('__DATA', 3)}
    if not names.intersection(regions):
        return
    if not names.issuperset(regions):
        raise ValueError('Incomplete NX769J wireless layout')
    occupied = layout.occupied
    try:
        # hole() normally runs before the kernel is placed. Avoid its
        # existing mappings too, then let Layout.validate check all spans.
        layout.occupied = occupied + [(at, layout.end(name)) for name, at in layout.placements.items()
                                      if name in ('__TEXT', '__DATA')]
        for name, (container, prot) in regions.items():
            seg = layout.segment(name)
            root = layout.roots[container]
            for im, s in ((layout.native, seg), (layout.cache, root)):
                if struct.unpack_from('<II', im.data, s['command_offset'] + 56) != (prot, prot):
                    raise ValueError(f'Unexpected wireless permissions in {s["name"]}')
            if not 0 < seg['size'] <= 0x40000 or seg['filesize'] > seg['size']:
                raise ValueError(f'Unexpected wireless span in {name}')
            at = layout.hole(container, seg['size'])
            layout.reserve(name, at)
            layout.occupied.append((at, at + seg['size']))
    finally:
        layout.occupied = occupied


def fit_data(layout):
    """Move native __DATA back when its page-aligned span meets retained kext data."""
    page = 0x4000
    root = layout.roots['__DATA']
    old_start = root['va']
    old_end = old_start + root['size']
    needed = (layout.used('__DATA') + page - 1) & -page
    blockers = sorted(begin for begin, finish in layout.occupied
                      if old_start <= begin < old_end and begin < old_start + needed)
    if not blockers:
        return
    first = blockers[0]
    start = (first - needed) & -page
    code_end = (layout.end('__KLD') + page - 1) & -page
    if start < code_end:
        raise ValueError(
            f'No room for native __DATA before retained data: need {needed:#x}, '
            f'code ends {code_end:#x}, first retained data {first:#x}')
    if start >= old_start:
        raise ValueError('Native __DATA needs a relocation but no earlier range is available')
    if any(begin < first and finish > start for begin, finish in layout.occupied):
        raise ValueError('Native __DATA relocation would overlap another retained segment')
    delta = old_start - start
    if root['fileoff'] < delta:
        raise ValueError('Native __DATA relocation precedes the root __DATA file mapping')
    root['va'] = start
    root['size'] = old_end - start
    root['fileoff'] -= delta
    root['filesize'] += delta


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
    data = "        self.reserve('__DATA', self.roots['__DATA']['va'])"
    if source.count(data) != 1:
        raise ValueError('Unexpected XnuPrelink data placement')
    source = source.replace(data, '        fit_data(self)\n' + data + '\n        fit_wifi(self)')
    path.write_text(source + '\n\n' + inspect.getsource(fit_data) + '\n\n' + inspect.getsource(fit_last_const) + '\n\n' + inspect.getsource(fit_wifi))


def create_seeded_map(local, kernel, fileset, reference, seed, output):
    """Reuse a previously qualified pairing by symbol name and close interior targets with the current matcher."""
    sys.path.insert(0, str(local))
    from collections import defaultdict
    from fileset_names import external_definitions, EXEC_SEGMENTS
    from fileset_match import Matcher, Side, match_images
    from kc_image import Image

    original_data = fileset.read_bytes()
    native_data = kernel.read_bytes()
    reference_data = reference.read_bytes()
    seed_data = seed.read_bytes()
    seed_record = json.loads(seed_data)
    provenance = seed_record.get('provenance', {})
    if provenance.get('kernelcache_sha256') != hashlib.sha256(original_data).hexdigest():
        raise ValueError('Prelink name seed is bound to another kernelcache')

    cache = Image(original_data)
    if 'com.apple.kernel' not in cache.entries:
        raise ValueError('Prelink name seed requires com.apple.kernel')
    _, entry_offset = cache.entries['com.apple.kernel']
    entry = Image(original_data, entry_offset)
    fixups = cache.fixups()
    original = Side(entry, fixups, entry.mapped())
    native_image = Image(native_data)
    native = Side(native_image, native_image.fixups(), native_image.mapped())
    matcher = Matcher(original, native)
    definitions = external_definitions(native_image)

    kernel_ranges = entry.mapped()
    def inside(address):
        return any(start <= address < end for start, end in kernel_ranges)
    targets = {fix[0] for site, fix in fixups.items() if inside(fix[0]) and not inside(site)}
    name_counts = defaultdict(int)
    target_counts = defaultdict(int)
    for collection in ('functions', 'data'):
        for key, name in seed_record.get(collection, {}).items():
            if name:
                name_counts[name] += 1
                if int(key, 16) in targets:
                    target_counts[name] += 1
    selected_target = {name: next(int(key, 16) for collection in ('functions', 'data')
                                  for key, value in seed_record.get(collection, {}).items()
                                  if value == name and int(key, 16) in targets)
                       for name, count in target_counts.items() if count == 1}
    functions = {}
    data = {}
    ambiguous = []
    for key, name in seed_record.get('functions', {}).items():
        original_address = int(key, 16)
        native_address = definitions.get(name)
        selected = selected_target.get(name)
        if selected is not None and original_address != selected:
            continue
        if selected is None and name_counts[name] != 1:
            ambiguous.append((original_address, name, 'function'))
            continue
        if (name and native_address is not None and original_address in original.functions and
                native_address in native.functions):
            matcher.bind(original_address, native_address, 'legacy-symbol')
            functions[original_address] = native_address
    for key, name in seed_record.get('data', {}).items():
        original_address = int(key, 16)
        native_address = definitions.get(name)
        selected = selected_target.get(name)
        if selected is not None and original_address != selected:
            continue
        if selected is None and name_counts[name] != 1:
            ambiguous.append((original_address, name, 'data'))
            continue
        if name and native_address is not None and not original.in_exec(original_address):
            data[original_address] = (native_address, 'legacy-symbol')

    reference_pairing = match_images(original_data, reference_data, 'com.apple.kernel',
                                     max_rounds=40, pure_leaves=False)
    reference_image = Image(reference_data)
    reference_side = Side(reference_image, reference_image.fixups(), reference_image.mapped())
    matcher.anchor_reference(reference_side, reference_pairing)
    matcher.anchor_reference_order(reference_side, reference_pairing)
    matcher.anchor_strings()
    matcher.anchor_checked_shapes()

    inputs = {'kernelcache_sha256': hashlib.sha256(original_data).hexdigest(),
              'native_sha256': hashlib.sha256(native_data).hexdigest(), 'entry': 'com.apple.kernel'}
    matcher.reviewed_data(inputs, data)
    matcher.reference_data(reference_side, reference_pairing, targets, data)
    for _ in range(40):
        bound = (matcher.anchor_shapes() + matcher.propagate() + matcher.pair_data(data) +
                 matcher.pair_metaclass_getters(data) + matcher.pair_metaclass_vtables(data) +
                 matcher.pair_vtable_users(data) + matcher.pair_vtables(data) + matcher.anchor_vtables(data) +
                 matcher.pair_calls() + matcher.pair_data_users(data) + matcher.pair_reference_shapes(data))
        if not bound:
            break
    ambiguous_by_name = defaultdict(list)
    for original_address, name, kind in ambiguous:
        if kind == 'function':
            unresolved = original_address not in matcher.pairs
        else:
            unresolved = original_address not in data
        if unresolved:
            ambiguous_by_name[name].append((original_address, kind))
    for name, entries in sorted(ambiguous_by_name.items()):
        native_address = definitions.get(name)
        if native_address is None or len(entries) != 1:
            continue
        original_address, kind = entries[0]
        if kind == 'function' and original_address in original.functions and native_address in native.functions:
            matcher.bind(original_address, native_address, 'legacy-symbol-resolved')
            functions[original_address] = native_address
        elif kind == 'data' and not original.in_exec(original_address):
            data[original_address] = (native_address, 'legacy-symbol-resolved')
    matcher.pair_pure_leaves(targets)
    matcher.pair_data_slots(targets, data)
    matcher.pair_data_by_users(targets, data)
    matcher.pair_sysctl_variables(targets, data)
    matcher.pair_data_fields(targets, data)
    payload = matcher.report(data)
    payload['inputs'] = inputs
    payload['reference_sha256'] = hashlib.sha256(reference_data).hexdigest()
    payload['method'] = 'legacy-name-seed'
    payload['seed_provenance'] = provenance
    output.write_text(json.dumps(payload, indent=1) + '\n')
    print(f'seeded prelink map: {len(functions)} direct function seeds, {len(data)} direct data seeds, '
          f'{payload["stats"]["functions_matched"]} functions and {payload["stats"]["data_matched"]} data in final map')
    return payload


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
    parser.add_argument('--fileset-map', type=Path, action='append')
    parser.add_argument('--seed-map', type=Path, action='append')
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
        forwarded = list(args)
        if options.seed_map:
            if len(options.seed_map) != 1 or options.fileset_map:
                raise ValueError('Use one --seed-map and do not combine it with --fileset-map')
            seed = source(options.seed_map)
            generated = Path(work) / 'seeded.map.json'
            create_seeded_map(local, source(options.kernel), source(options.prelinked),
                              source(options.fileset_reference), seed, generated)
            forwarded += ['--fileset-map', str(generated)]
        filtered = []
        index = 0
        while index < len(forwarded):
            if forwarded[index] == '--seed-map':
                index += 2
                continue
            filtered.append(forwarded[index])
            index += 1
        return subprocess.call([sys.executable, str(local / 'emit_prelink.py'), *filtered], cwd=tree)


if __name__ == '__main__':
    sys.exit(run(TREE, sys.argv[1:]))
