#!/usr/bin/env python3
"""Compare four independent local NX769J 3 GiB HFSX captures, without mounting.

Supply the baseline, first read and two repeat directories in that order.
Exit 0 requires complete agreement. Exit 1 preserves a verified difference.
Exit 2 means at least one input was unusable. No content, paths or identifiers
are printed. A repeated difference establishes a difference in the captures,
not the cause of a write. Journal inspection never replays a transaction.
"""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import stat
import struct
import sys
import zlib

if __name__ == '__main__':
    sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools'))
import nx769j_hfs_restore_check as pins
import nx769j_hfs_snapshot as hfs
import nx769j_owner_snapshot as owner


ROLES = ('baseline', 'first', 'verify', 'confirm')
N = 6
PAGE = 4096
CHUNK = 512 << 20
STEP = 4 << 20
SAMPLES = dict(primary=2, backup=5, root=1, owner=1, guard0=1, guard1=1)


class Invalid(Exception):
    """Only fixed diagnostic labels may reach stdout."""


def require(condition, label):
    if not condition:
        raise Invalid(label)


def signature(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def checked_stat(path, directory=False):
    st = path.lstat()
    require(not getattr(st, 'st_file_attributes', 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT,
            'reparse_point')
    if directory:
        require(stat.S_ISDIR(st.st_mode), 'not_directory')
    else:
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1, 'not_independent_file')
    return signature(st)


class Capture:
    def __init__(self, root):
        self.root = Path(root).absolute()
        self.files = {}
        self.report = {}
        self.perimeter = {}
        self.result = {'valid': False}

    @contextmanager
    def read(self, relative, size=None, maximum=None):
        path = self.root / relative
        if path.parent != self.root:
            checked_stat(path.parent, True)
        before = checked_stat(path)
        require(self.files.setdefault(path, before) == before, 'input_changed')
        require(size is None or before[2] == size, 'length')
        require(maximum is None or 0 < before[2] <= maximum, 'length')
        with path.open('rb') as f:
            # Windows lstat and fstat can expose different ctime semantics.
            # Compare file identity, length and mtime between APIs, then
            # recheck all five fields independently through each API.
            opened = signature(os.fstat(f.fileno()))
            require(opened[:4] == before[:4], 'input_changed')
            yield f
            require(signature(os.fstat(f.fileno())) == opened, 'input_changed')

    def chunk(self, index):
        return self.read(f'chunk-{index}/data.bin', size=CHUNK)

    def at(self, offset, length):
        i, pos = divmod(offset, CHUNK)
        require(0 <= i < N and pos+length <= CHUNK, 'volume_range')
        with self.chunk(i) as f:
            f.seek(pos)
            return f.read(length)

    def boundaries(self):
        for phase in ('before', 'after'):
            pages = {}
            for name, count in SAMPLES.items():
                self.check = phase + '_' + name
                with self.read(f'{phase}-{name}/data.bin', size=count*PAGE) as f:
                    pages[name] = f.read(count*PAGE)
                require(len(pages[name]) == count*PAGE, 'short_read')
            self.check = phase + '_gpt'
            owner.validate_tables(pages['primary'], pages['backup'])
            require(hashlib.sha256(pages['primary']+pages['backup']).hexdigest() == pins.GPT,
                    'gpt_pin')
            self.check = phase + '_root'
            require(hashlib.sha256(pages['root']).hexdigest() == pins.ROOT, 'manifest_pin')
            self.check = phase + '_owner'
            owner.validate_container(pages['owner'])
            self.check = phase + '_guards'
            require(pages['guard0'] == pages['guard1'] == bytes(PAGE), 'guard_changed')
            if phase == 'before':
                self.perimeter = pages
            else:
                for name in SAMPLES:
                    require(self.perimeter[name] == pages[name], name + '_changed')
        self.result['boundary_checks_passed'] = True

    def verify(self):
        self.check = 'directory'
        require({p.name for p in self.root.glob('chunk-*')} ==
                {f'chunk-{i}' for i in range(N)}, 'chunk_inventory')
        self.check = 'report'
        with self.read('snapshot.json', maximum=65536) as f:
            r = json.load(f, object_pairs_hook=unique_keys)
        require(type(r) is dict and set(r) == {'sha256', 'chunks', 'writes', 'gpt', 'manifest',
                                              'seed', 'headers', 'journal'}, 'schema')
        require(r['writes'] == [] and r['gpt'] == pins.GPT and r['manifest'] == pins.ROOT
                and r['seed'] == pins.SEED, 'policy')
        require(type(r['chunks']) is list and len(r['chunks']) == N, 'chunk_count')
        self.report = r
        self.boundaries()
        self.check = 'volume'
        actual = hfs.inspect(self.at, pins.VOLUME)
        for key in ('headers', 'journal'):
            # JSON booleans must not compare equal to integer counters.
            require(json.dumps(actual[key], sort_keys=True) == json.dumps(r[key], sort_keys=True),
                    key + '_mismatch')
        self.result.update(volume_checked=True, journal_pending=actual['journal']['pending'])
        whole = hashlib.sha256()
        self.check = 'gzip'
        with self.read('clone.raw.gz', maximum=N*CHUNK+(4 << 20)) as packed:
            stream = zlib.decompressobj(16+zlib.MAX_WBITS)
            for index in range(N):
                self.check = f'chunk_{index}'
                part = hashlib.sha256()
                with self.chunk(index) as raw:
                    left = CHUNK
                    while left:
                        self.check = f'gzip_{index}'
                        compressed = stream.unconsumed_tail or packed.read(256 << 10)
                        require(compressed and not stream.eof, 'short_gzip')
                        data = stream.decompress(compressed, min(left, STEP))
                        if not data:
                            continue
                        self.check = f'chunk_{index}'
                        require(raw.read(len(data)) == data, 'gzip_disagrees')
                        left -= len(data)
                        whole.update(data)
                        part.update(data)
                    require(not raw.read(1), 'long_chunk')
                require(part.hexdigest() == r['chunks'][index], 'chunk_digest')
                self.result['chunks_checked'] = index+1
            self.check = 'gzip_trailer'
            while not stream.eof:
                compressed = stream.unconsumed_tail or packed.read(4096)
                require(compressed, 'short_gzip')
                require(not stream.decompress(compressed, 1), 'long_gzip')
            require(not stream.unused_data and not packed.read(1), 'trailing_gzip')
        self.check = 'image'
        require(whole.hexdigest() == r['sha256'], 'volume_digest')
        self.result.update(bytes_verified=N*CHUNK, valid=True)


def unique_keys(pairs):
    obj = {}
    for key, value in pairs:
        require(key not in obj, 'duplicate_key')
        obj[key] = value
    return obj


def differences(base, other):
    changed = [i for i, pair in enumerate(zip(base.report['chunks'], other.report['chunks']))
               if pair[0] != pair[1]]
    blocks = 0
    for i in changed:
        with base.chunk(i) as a, other.chunk(i) as b:
            for _ in range(0, CHUNK, STEP):
                x, y = a.read(STEP), b.read(STEP)
                if x != y:
                    blocks += sum(x[j:j+PAGE] != y[j:j+PAGE] for j in range(0, len(x), PAGE))
    return dict(changed_chunks=changed, changed_4k_blocks=blocks,
                headers_equal=base.report['headers'] == other.report['headers'],
                journal_equal=base.report['journal'] == other.report['journal'],
                boundary_changes=[k for k in SAMPLES if base.perimeter[k] != other.perimeter[k]])


def compare(baseline, first, verify, confirm):
    items = [Capture(p) for p in (baseline, first, verify, confirm)]
    seen = set()
    for item in items:
        try:
            item.check = 'directory'
            require(not item.root.drive.startswith('\\\\') and '..' not in item.root.parts, 'local_only')
            for directory in reversed(item.root.parents):
                checked_stat(directory, True)
            identity = checked_stat(item.root, True)[:2]
            require(identity not in seen, 'reused_directory')
            seen.add(identity)
            item.verify()
            if item != items[0] and items[0].result['valid']:
                item.check = 'comparison'
                item.result.update(differences(items[0], item))
        except Invalid as exc:
            item.result.update(valid=False, check=item.check, error=str(exc))
        except (ValueError, OSError, struct.error, zlib.error, RecursionError):
            item.result.update(valid=False, check=item.check, error='invalid_or_unreadable')
    for item in items:
        try:
            for path, stamp in item.files.items():
                require(checked_stat(path) == stamp, 'input_changed')
        except (Invalid, OSError):
            item.result.update(valid=False, check='final_recheck', error='input_changed')
    if not all(item.result['valid'] for item in items):
        classification, code = 'invalid_input', 2
    elif any(item.result['boundary_changes'] for item in items[1:]):
        classification, code = 'boundary_divergence', 1
    else:
        base, initial, repeat, last = [item.report['sha256'] for item in items]
        if base == initial == repeat == last:
            classification, code = 'all_equal', 0
        elif repeat == last == base:
            classification, code = 'first_only_divergence', 1
        elif initial == repeat == last:
            classification, code = 'repeatable_change', 1
        else:
            classification, code = 'unresolved_divergence', 1
    return dict(classification=classification, consistent=code == 0, exit_code=code,
                captures=dict(zip(ROLES, (item.result for item in items))))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for role in ROLES:
        parser.add_argument(role, type=Path)
    result = compare(**vars(parser.parse_args()))
    print(json.dumps(result, sort_keys=True, indent=2))
    return result['exit_code']


if __name__ == '__main__':
    raise SystemExit(main())
