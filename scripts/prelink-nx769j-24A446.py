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


def stage_layout(kit):
    # XnuPrelink 0ac4483 places __DATA and split __TEXT itself. Keep its
    # segment overlap checks and reject all unsupported imports and binds.
    for name, pin in (
        ('fileset_layout.py', '3cb3a835d28fd2a345d5f5e1e1a60feb6c8cdddf63206690eeb2999b40d41de1'),
        ('fileset_segmented.py', 'ee4558109dacd75202a439329514c5aedaacad6dafe25952133a780def34e8c7'),
    ):
        if hashlib.sha256((kit / name).read_text().encode()).hexdigest() != pin:
            raise ValueError(f'Unreviewed layout dependency {name}')


def assemble_seed(seed):
    """Build the D94AP name table from reviewed, non-overlapping inputs."""
    record = json.loads(seed.read_bytes())
    delta = json.loads(seed.with_name('nx769j-24A446-prelink-delta.json').read_bytes())
    if set(delta) != {'functions', 'data'}:
        raise ValueError('Unexpected D94AP delta fields')
    for group, count in [('functions', 52), ('data', 1)]:
        if len(delta[group]) != count or record[group].keys() & delta[group].keys():
            raise ValueError(f'Invalid or overlapping D94AP {group} delta')
        record[group].update(delta[group])
    encoded = (json.dumps(record, indent=1, sort_keys=True) + '\n').encode()
    if hashlib.sha256(encoded).hexdigest() != '38fadfe91816e9e72e1d13316032e30875719ec46cde645b8750b9676a57110d':
        raise ValueError('Unexpected assembled D94AP seed digest')
    return encoded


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
    seed_data = assemble_seed(seed)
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


def verify_candidate(path, native, cache_sha):
    """Reject a reduced or mismatched Fileset before the core promotes the output."""
    report = json.loads(path.with_suffix('.json').read_bytes())
    closure = json.dumps(sorted(report['closure'])).encode()
    if hashlib.sha256(closure).hexdigest() != '0da97b14ca2480a6a6286f9f8eb36cb8b893c10ab872e44449f052b714d1b1c5':
        raise ValueError('Unexpected D94AP dependency closure')
    if (report['format'] != 'MH_FILESET' or report['page_size'] != 16384 or
            report['mapping_complete'] is not True or report['candidate_written'] is not True or
            report['missing'] != {} or report['stubbed'] != {} or report['allow_missing'] is not False):
        raise ValueError('Incomplete D94AP candidate')
    with native.open('rb') as stream:
        native_sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    with path.open('rb') as stream:
        candidate_sha = hashlib.file_digest(stream, 'sha256').hexdigest()
    if (report['inputs']['kernelcache_sha256'] != cache_sha or
            report['inputs']['native_sha256'] != native_sha or
            report['candidate_bytes'] != path.stat().st_size or report['candidate_sha256'] != candidate_sha):
        raise ValueError('D94AP candidate digest mismatch')


def run(tree, args):
    kit = tree / 'kits/XnuPrelink'
    fixture = tree / 'patches/xnuprelink' / FIXTURE
    pins = json.loads(fixture.read_text())['inputs']
    parser = argparse.ArgumentParser(allow_abbrev=False, add_help=False)
    for name in ('kernel', 'prelinked', 'fileset-reference', 'output'):
        parser.add_argument('--' + name, required=True, type=Path, action='append')
    parser.add_argument('--page-size', type=int, choices=(16384,), required=True)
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
        status = subprocess.call([sys.executable, str(local / 'emit_prelink.py'), *filtered], cwd=tree)
        if status == 0:
            verify_candidate(source(options.output), source(options.kernel), digest)
        return status


if __name__ == '__main__':
    sys.exit(run(TREE, sys.argv[1:]))
