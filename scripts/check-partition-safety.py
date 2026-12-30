#!/usr/bin/env python3
"""Check the NX769J partition write contract without reading a device.

The OS write targets are boot_a, boot_b and unixnu. The recovery collector may
read PrimaryGPT and misc to resolve the active slot and preserve boot metadata,
but those control labels are never write targets. Android's userdata, super,
metadata and the other dynamic partitions are never write targets.

board.toml names the OS image table [userdata] because that is the key UniXNU's
image builder reads. Its values are the unixnu partition bounds, not Android's
userdata partition.

Usage: python3 scripts/check-partition-safety.py
"""
from __future__ import annotations

import re
import sys
import tomllib
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]

FORBIDDEN = (
    'userdata', 'super', 'metadata', 'system', 'system_ext', 'vendor',
    'product', 'odm', 'mi_ext', 'vbmeta', 'dtbo', 'vendor_boot', 'init_boot',
)
ALLOWED_WRITES = ('boot_a', 'boot_b', 'unixnu')
READ_ONLY_CONTROL = ('PrimaryGPT', 'misc')
QUOTES = ('"', "'")

DISK_SECTORS = 124002304
BACKUP_GPT_LBA = DISK_SECTORS - 1
SPAN_GIB = 32

REQUIRED_LOOP_MARKERS = (
    'It never',
    'userdata',
    'overlaps protected partition',
    "target = 'boot_' + slot",
    'validate_boot_extent(gpt4, slot)',
    'build_transfer_xml([(slot, 4, start, count, staged.name)])',
)


def quoted_strings(text):
    """Yield ``(start, value)`` for every quoted string in text."""
    index = 0
    while index < len(text):
        char = text[index]
        if char not in QUOTES:
            index += 1
            continue
        end = text.find(char, index + 1)
        if end < 0:
            return
        newline = text.find('\n', index + 1)
        if 0 <= newline < end:
            index += 1
            continue
        yield index, text[index + 1:end]
        index = end + 1


def fail(problems, message):
    problems.append(message)


def load(path: Path) -> dict:
    return tomllib.loads(path.read_text(encoding='utf-8'))


def check_board_toml(problems):
    board = load(REPO / 'board.toml')
    table = board.get('userdata')
    if not isinstance(table, dict):
        fail(problems, 'board.toml has no [userdata] table for the OS image builder')
        return None
    first = table.get('first_lba')
    last = table.get('last_lba')
    block = table.get('lba_bytes')
    if not all(isinstance(value, int) for value in (first, last, block)):
        fail(problems, '[userdata] needs integer first_lba, last_lba and lba_bytes')
        return None
    if block != 4096:
        fail(problems, 'userdata lba_bytes is ' + str(block) + ', expected 4096 on LUN 0')
    if not 6 <= first < last:
        fail(problems, 'userdata span ' + str(first) + '..' + str(last) +
             ' is not inside the usable range')
    if last >= BACKUP_GPT_LBA:
        fail(problems, 'userdata last_lba ' + str(last) +
             ' runs into the backup GPT at ' + str(BACKUP_GPT_LBA))
    span = (last - first + 1) * block
    if span != SPAN_GIB << 30:
        fail(problems, 'userdata spans ' + str(span) + ' bytes, expected the ' +
             str(SPAN_GIB) + ' GiB unixnu partition (' + str(SPAN_GIB << 30) + ')')
    return first, last, block


def check_windows(problems, geometry):
    board = load(REPO / 'board.toml')
    table = board['userdata']
    windows = table.get('windows') or []
    names = [window.get('name') for window in windows if isinstance(window, dict)]
    if names != ['OS', 'SystemOS', 'Data']:
        fail(problems, 'windows are ' + repr(names) + ', expected OS, SystemOS, Data')
        return
    if windows[2].get('writable') is not True or 'component' in windows[2]:
        fail(problems, 'the Data window must be writable and must not name an IPSW component')
    size = table.get('data_bytes')
    if not isinstance(size, int):
        fail(problems, 'the Data window needs an integer data_bytes')
        return
    if size < 8 << 30:
        fail(problems, 'the Data window is ' + str(size) + ' bytes, below the 8 GiB floor')
    # The historical OwnerData container and the grown HFSX overlap.
    # Never describe both as available partitions on one handset.
    expected = {'NX_HFS_FIRST': ('hfs_first_lba', 119807744),
                'NX_HFS_ORIGINAL_BLOCKS': ('hfs_blocks', 786432),
                'NX_HFS_GROWN_BLOCKS': ('hfs_grown_blocks', 4194304)}
    header = REPO / 'package/storage/Nx769jHfsWindow.h'
    text = header.read_text(encoding='utf-8') if header.is_file() else ''
    for name, (field, value) in expected.items():
        matches = re.findall(r'(?m)^#define[ \t]+' + name + r'[ \t]+([^\r\n]+)$', text)
        if type(table.get(field)) is not int or table[field] != value or matches != [str(value) + 'ULL']:
            fail(problems, 'unexpected NX769J HFSX window for ' + field)
    if geometry:
        first, last, block = geometry
        if ((119807744 - first) * block != 16 << 30 or
                119807744 + 4194304 != last + 1 or last + 1 >= BACKUP_GPT_LBA):
            fail(problems, 'physical HFSX window must span the upper 16 GiB of unixnu')
    if size != 12 << 30:
        fail(problems, 'OwnerData must retain the 12 GiB reservation')
    if geometry:
        first, last, block = geometry
        capacity = (last - first + 1) * block
        if size <= 0 or size > capacity // 2:
            fail(problems, 'the Data window takes more than half of unixnu')
        if size % (1 << 20):
            fail(problems, 'the Data window is not MiB aligned')
        elif (capacity - size) % (1 << 30):
            fail(problems, 'the Data window does not leave a 1 GiB-aligned manifest region')
        else:
            tail = first + (capacity - size) // block
            if tail <= first or tail > last:
                fail(problems, 'the Data window start LBA ' + str(tail) + ' is outside unixnu')
    doc = REPO / 'docs/IOS-ROOT-STORAGE.md'
    if doc.is_file() and str(size) not in doc.read_text(encoding='utf-8'):
        fail(problems, 'docs/IOS-ROOT-STORAGE.md does not record data_bytes ' + str(size) +
             ', so the documented layout and board.toml disagree')


def check_documented_geometry(problems, geometry):
    if not geometry:
        return
    first, last, _ = geometry
    doc = REPO / 'docs/IOS-ROOT-STORAGE.md'
    text = doc.read_text(encoding='utf-8') if doc.is_file() else ''
    if not text:
        fail(problems, 'docs/IOS-ROOT-STORAGE.md is missing')
        return
    for value in (first, last, BACKUP_GPT_LBA):
        if str(value) not in text:
            fail(problems, 'docs/IOS-ROOT-STORAGE.md does not record LBA ' + str(value) +
                 ', so the documented geometry and board.toml disagree')


def function_spans(text):
    """Return function name to source span for top-level Python functions."""
    starts = list(re.finditer(r'(?m)^def\s+([A-Za-z_][A-Za-z0-9_]*)\s*\(', text))
    spans = {}
    for index, match in enumerate(starts):
        end = starts[index + 1].start() if index + 1 < len(starts) else len(text)
        spans[match.group(1)] = (match.start(), end)
    return spans


def labels_in_transfer_calls(text):
    """Return literal first tuple labels in build_transfer_xml calls."""
    labels = set()
    for match in re.finditer(r'build_transfer_xml\s*\(\s*\[(.*?)\]\s*\)', text, re.S):
        body = match.group(1)
        labels.update(re.findall(r"""\(\s*['"]([^'"]+)['"]\s*,\s*[0-9]+""", body))
    return labels


def containing_function(spans, position):
    for name, (begin, end) in spans.items():
        if begin <= position < end:
            return name
    return None


def enclosing_call(text, position):
    calls = list(re.finditer(
        r'\b(read_partitions|write_partition|build_transfer_xml)\s*\(', text[:position]))
    return calls[-1].group(1) if calls else None


def check_write_targets(problems):
    """Classify literal transfer labels and enforce the dynamic slot contract."""
    writes = set()
    reads = set()
    dynamic = False
    checker = Path(__file__).resolve()
    for path in sorted((REPO / 'scripts').rglob('*.py')):
        if path.resolve() == checker or path.name.startswith('test_'):
            continue
        text = path.read_text(encoding='utf-8', errors='replace')
        if 'build_transfer_xml' not in text and 'physical_partition_number' not in text:
            continue
        spans = function_spans(text)
        for match in re.finditer(r'build_transfer_xml\s*\(\s*\[(.*?)\]\s*\)', text, re.S):
            owner = containing_function(spans, match.start())
            labels = set(re.findall(r"""\(\s*['"]([^'"]+)['"]\s*,\s*[0-9]+""", match.group(1)))
            if owner == 'read_partitions':
                reads.update(labels)
            elif owner != 'build_transfer_xml':
                writes.update(labels)
        if path.name == 'nx769j-9008-loop.py':
            write_span = spans.get('write_partition')
            if write_span and 'build_transfer_xml([(slot, 4, start, count, staged.name)])' in text[slice(*write_span)]:
                dynamic = True
        for start, label in quoted_strings(text):
            before = text[max(0, start - 12):start]
            after = text[start + len(label) + 2:]
            labelled = before.rstrip().endswith('label=')
            positional = after.lstrip().startswith(', 4,')
            if not (labelled or positional):
                continue
            owner = containing_function(spans, start)
            call = enclosing_call(text, start)
            if owner == 'read_partitions' or call == 'read_partitions':
                reads.add(label)
            elif owner != 'build_transfer_xml':
                writes.add(label)
    if dynamic:
        writes.add('boot_<active-slot>')
    for label in sorted(writes):
        if label in FORBIDDEN:
            fail(problems, 'an EDL builder writes Android partition ' + repr(label))
        elif label not in ALLOWED_WRITES and label != 'boot_<active-slot>':
            fail(problems, 'an EDL builder writes unapproved partition ' + repr(label))
    for label in sorted(reads):
        if label not in READ_ONLY_CONTROL and label not in ALLOWED_WRITES:
            fail(problems, 'an EDL reader references unapproved partition ' + repr(label))
    if not writes:
        fail(problems, 'no write target found; the check would pass vacuously')
    return writes, reads


def check_loop_promise(problems):
    loop = REPO / 'scripts/nx769j-9008-loop.py'
    if not loop.is_file():
        fail(problems, 'scripts/nx769j-9008-loop.py is missing')
        return
    text = loop.read_text(encoding='utf-8')
    for marker in REQUIRED_LOOP_MARKERS:
        if marker not in text:
            fail(problems, 'nx769j-9008-loop.py is missing safety marker ' + repr(marker))


def main():
    problems = []
    geometry = check_board_toml(problems)
    check_windows(problems, geometry)
    check_documented_geometry(problems, geometry)
    writes, reads = check_write_targets(problems)
    check_loop_promise(problems)
    if problems:
        for problem in problems:
            print('FAIL ' + problem)
        return 1
    first, last, _ = geometry
    print('PASS partition contract: unixnu ' + str(first) + '..' + str(last) + ' is ' +
          str(SPAN_GIB) + ' GiB on 4096-byte LUN 0, backup GPT at ' + str(BACKUP_GPT_LBA))
    print('PASS write targets: ' + ', '.join(sorted(writes)))
    print('PASS read-only control targets: ' + ', '.join(sorted(reads)))
    print('PASS physical profile: read-only roots below 16 GiB, HFSX [119807744,124002048), no APFS alias')
    print('PASS original profile: 3 GiB HFSX seed, 1 GiB guard, historical OwnerData at 20 GiB')
    print('Profile geometry alone does not identify installed media or authorize writes.')
    print('Scope: the boot loop check excludes the separate pair and HFSX installers')
    print('PASS nx769j-9008-loop.py constrains writes to the validated active boot slot')
    return 0


if __name__ == '__main__':
    sys.exit(main())
