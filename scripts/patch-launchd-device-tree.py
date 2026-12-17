#!/usr/bin/env python3
"""Remove selected _LimitLoadToDeviceTree requirements from a launchd cache.

The modified cache must be signed by the caller when it is installed into a
sealed OS image. This tool changes only the named jobs and leaves every other
top-level entry intact.
"""
import argparse
import copy
import hashlib
import json
import os
from pathlib import Path
import plistlib
import tempfile


def patch(table, labels):
    result = copy.deepcopy(table)
    jobs = result.get('LaunchDaemons')
    if not isinstance(jobs, dict):
        raise ValueError('launchd cache has no LaunchDaemons dictionary')
    changed = []
    for label in labels:
        matches = [(key, job) for key, job in jobs.items()
                   if isinstance(job, dict) and job.get('Label') == label]
        if len(matches) != 1:
            raise ValueError(f'expected one launchd job labeled {label}, found {len(matches)}')
        key, job = matches[0]
        if '_LimitLoadToDeviceTree' not in job:
            raise ValueError(f'launchd job {label} has no _LimitLoadToDeviceTree')
        del job['_LimitLoadToDeviceTree']
        changed.append(key)
    if len(changed) != len(set(changed)):
        raise ValueError('launchd labels must identify distinct jobs')
    return result, changed


def write_atomic(path, data, mode):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(prefix=path.name + '.', dir=path.parent, delete=False) as stream:
        temporary = Path(stream.name)
        stream.write(data)
        os.fchmod(stream.fileno(), mode)
    try:
        os.replace(temporary, path)
    except BaseException:
        temporary.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('source', type=Path)
    parser.add_argument('destination', type=Path)
    parser.add_argument('labels', nargs='+')
    args = parser.parse_args()
    original = plistlib.loads(args.source.read_bytes())
    patched, changed = patch(original, args.labels)
    data = plistlib.dumps(patched, fmt=plistlib.FMT_BINARY, sort_keys=False)
    write_atomic(args.destination, data, args.source.stat().st_mode & 0o777)
    print(json.dumps({
        'source': str(args.source),
        'source_sha256': hashlib.sha256(args.source.read_bytes()).hexdigest(),
        'destination': str(args.destination),
        'destination_sha256': hashlib.sha256(data).hexdigest(),
        'removed_jobs': changed,
        'removed_labels': args.labels,
        'original_jobs': len(original['LaunchDaemons']),
        'patched_jobs': len(patched['LaunchDaemons']),
    }, indent=2))


if __name__ == '__main__':
    main()
