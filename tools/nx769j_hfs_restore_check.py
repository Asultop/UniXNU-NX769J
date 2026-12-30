"""Rehearse the R265/R266 HFSX rollback in an anonymous temporary file only."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import tempfile

from nx769j_hfs_snapshot import inspect as inspect_volume


PAGE = 4096
BASE = 16 << 30
SIZE = 3 << 30
CHUNK = 512 << 20
STEP = 4 << 20
VOLUME = '145e162485db3cbd'
IMAGE = '7cecdb3916d610edcd5a0d97e6f3c8b801d3121931ee1dc5337bd52614e2789c'
GPT = 'd9f0797ee22c8f4351ea75b6fd7d27398eca71fa14ef2c5b1644609ce4480cf0'
ROOT = '9e7d341d9ecac1b5b93629d78ce923111df46030b0411da86f601bcfa3e74977'
SEED = '3e924e1093704c039ae6fa673225ab02219249946e53e7a8ef5fb1fda855c4cc'


def require(condition, message):
    if not condition:
        raise ValueError(message)


def pair(first, second):
    reports = []
    images = []
    for directory in (first, second):
        report = directory / 'snapshot.json'
        image = directory / 'clone.raw.gz'
        for path in (report, image):
            require(path.is_file() and not path.is_symlink() and path.stat().st_nlink == 1,
                    'regular independent inputs required')
        require(report.stat().st_size <= 65536, 'snapshot report too large')
        reports.append(json.loads(report.read_bytes()))
        images.append(image)
    require(not images[0].samefile(images[1]), 'same backup')
    a, b = reports
    require(a == b, 'different snapshot reports')
    require(a['writes'] == [] and a['sha256'] == IMAGE and a['gpt'] == GPT and
            a['manifest'] == ROOT and a['seed'] == SEED and len(a['chunks']) == 6 and
            [h['volume_id'] for h in a['headers']] == [VOLUME, VOLUME], 'snapshot identity')
    return a, images


class SimulatedWindow:
    """Translate partition-relative byte offsets into a private file with two guards."""

    def __init__(self, workspace):
        self.file = tempfile.TemporaryFile(dir=workspace, buffering=0)
        self.left, self.right = os.urandom(PAGE), os.urandom(PAGE)
        try:
            self._store(0, self.left)
            self._store(PAGE + SIZE, self.right)
        except BaseException:
            self.file.close()
            raise

    def _store(self, offset, data):
        self.file.seek(offset)
        require(self.file.write(data) == len(data), 'short temporary write')

    def write(self, at, data):
        require(BASE <= at < BASE + SIZE and 0 < len(data) <= BASE + SIZE - at and
                at % PAGE == len(data) % PAGE == 0, 'outside aligned HFSX window')
        self._store(PAGE + at - BASE, data)

    def read(self, offset, length):
        require(0 <= offset < SIZE and 0 < length <= SIZE - offset, 'outside HFSX read')
        self.file.seek(PAGE + offset)
        data = self.file.read(length)
        require(len(data) == length, 'short temporary read')
        return data

    def guards(self):
        self.file.seek(0)
        require(self.file.read(PAGE) == self.left, 'left guard')
        self.file.seek(PAGE + SIZE)
        require(self.file.read(PAGE + 1) == self.right, 'right guard or size')

    def boundaries(self):
        for at, size in ((BASE-PAGE, PAGE), (BASE+SIZE, PAGE), (BASE+SIZE-PAGE, PAGE*2),
                         (BASE+1, PAGE), (BASE, PAGE-1), (BASE, 0)):
            try:
                self.write(at, bytes(size))
            except ValueError as exc:
                if str(exc) != 'outside aligned HFSX window':
                    raise
            else:
                raise ValueError('invalid range accepted')
        self.guards()


def verify_streams(readers, report, window=None):
    """Hash all streams separately. Stage the primary header only after both pass."""
    totals = [hashlib.sha256() for _ in readers]
    for i, expected in enumerate(report['chunks']):
        partial = [hashlib.sha256() for _ in readers]
        for pos in range(i * CHUNK, (i + 1) * CHUNK, STEP):
            blocks = [read(STEP) for read in readers]
            for data, part, total in zip(blocks, partial, totals):
                require(len(data) == STEP, 'short image')
                require(data == blocks[0], 'backup data mismatch')
                part.update(data)
                total.update(data)
            if window is not None:
                if pos == 0:
                    primary = blocks[0][:PAGE]
                    window.write(BASE + PAGE, blocks[0][PAGE:])
                else:
                    window.write(BASE + pos, blocks[0])
        require(all(h.hexdigest() == expected for h in partial), 'chunk digest')
    require(not any(read(1) for read in readers), 'trailing image data')
    require(all(h.hexdigest() == IMAGE for h in totals), 'full image digest')
    if window is not None:
        # Simulate the final interruption point. No primary header has been published.
        os.fsync(window.file.fileno())
        window.guards()
        require(window.read(0, PAGE) == bytes(PAGE), 'premature primary header')
        window.write(BASE, primary)
        os.fsync(window.file.fileno())


def rehearse(first, second):
    report, images = pair(first, second)
    with tempfile.TemporaryDirectory(prefix='nx769j-restore-') as workspace:
        window = SimulatedWindow(workspace)
        with window.file:
            try:
                window.boundaries()
                with gzip.open(images[0], 'rb') as a, gzip.open(images[1], 'rb') as b:
                    verify_streams([a.read, b.read], report, window)
                window.file.seek(PAGE)
                remaining = SIZE

                def read_back(n):
                    nonlocal remaining
                    data = window.file.read(min(n, remaining))
                    remaining -= len(data)
                    return data

                verify_streams([read_back], report)
                require(remaining == 0, 'incomplete readback')
                actual = inspect_volume(window.read, VOLUME)
                require(actual['headers'] == report['headers'] and actual['journal'] == report['journal'],
                        'header or journal mismatch')
            finally:
                window.guards()
    return dict(offline=True, verified_backups=2, verified_chunks=6, bytes_read_back=SIZE,
                sha256=IMAGE, guard_pages=2, rejected_ranges=6, primary_last=True,
                headers_match=True, journal_match=True, pending=actual['journal']['pending'])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument('snapshot', type=Path)
    parser.add_argument('independent', type=Path)
    args = parser.parse_args()
    print(json.dumps(rehearse(args.snapshot, args.independent)))
