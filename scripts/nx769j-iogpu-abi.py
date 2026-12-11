#!/usr/bin/env python3
"""The IOGPU surface iOS 16.5 exposes, and what the Metal frontend expects.

AdrenoMetal is the component that would let SpringBoard composite through the GPU,
and its catalog entry names two ABIs: ipados-17.7.11-21H461 and macos-27.3-26C5035r.
This board runs ios-16.5-20F66, so the frontend has to be bound to the class
surface that cache actually carries. scripts/data/nx769j-iogpu-abi.json records
that surface; this check keeps the record honest and names the gap.

Usage: nx769j-iogpu-abi.py [--kernelcache PATH]   |   --selftest
"""
import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
DATA = HERE / 'data/nx769j-iogpu-abi.json'
PROFILE = HERE.parent / 'os-profiles/ios-16.5-20F66/profile.toml'
CATALOG_ABI = ['ipados-17.7.11-21H461', 'macos-27.3-26C5035r']


def load(path=DATA):
    return json.loads(path.read_text(encoding='utf-8'))


def problems(data):
    rows = []
    names = data['classes']
    if len(names) != len(set(names)):
        rows.append('the list repeats a class name')
    if names != sorted(names):
        rows.append('the list is not sorted')
    bad = [name for name in names if not re.fullmatch(r'IOGPU[A-Za-z]*', name)]
    if bad:
        rows.append('not an IOGPU class name: ' + ', '.join(bad[:5]))
    if len(names) != data.get('count', len(names)):
        rows.append('count does not match the list')
    return rows


def user_clients(names):
    """The classes a driver binds to when it opens the GPU from user space."""
    wanted = ('DeviceUserClient', 'CommandQueue', 'Device', 'Resource')
    return [name for name in names if any(word in name for word in wanted)]


def from_kernelcache(path):
    out = subprocess.run(['strings', '-a', str(path)], capture_output=True, text=True)
    return sorted(set(re.findall(r'IOGPU[A-Za-z]*', out.stdout)))


def selftest():
    data = load()
    rows = problems(data)
    assert rows == [], rows
    assert 'IOGPUDeviceUserClient' in data['classes'], data['classes'][:5]
    assert 'IOGPUDeviceUserClient' in user_clients(data['classes'])
    broken = dict(data, count=len(data['classes']) + 1)
    assert 'count does not match the list' in problems(broken)
    print('selftest ok')


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--kernelcache', type=Path)
    cli.add_argument('--selftest', action='store_true')
    args = cli.parse_args()
    if args.selftest:
        selftest()
        return 0
    data = load()
    rows = problems(data)
    for row in rows:
        print('problem: ' + row)
    print('%d IOGPU classes from %s (%s)' % (len(data['classes']), data['kernelcache'],
                                             data['sha256'][:16]))
    print('user-client entry points: ' + ', '.join(user_clients(data['classes'])))
    declared = PROFILE.read_text(encoding='utf-8')
    print('profile declares IOGPUFamily: %s' % ('yes' if 'IOGPUFamily' in declared else 'no'))
    print('AdrenoMetal catalog ABIs: ' + ', '.join(CATALOG_ABI))
    print('this profile: %s -> frontend needs a 16.5 binding'
          % data['os_profile'])
    if args.kernelcache:
        found = from_kernelcache(args.kernelcache)
        added = [name for name in found if name not in data['classes']]
        gone = [name for name in data['classes'] if name not in found]
        print('kernelcache: %d name(s), +%d, -%d' % (len(found), len(added), len(gone)))
        for name in added:
            print('  only in cache: ' + name)
        for name in gone:
            print('  only in data: ' + name)
    return 1 if rows else 0


if __name__ == '__main__':
    sys.exit(main())
