#!/usr/bin/env python3
"""Stage exactly the pinned A750 files from a local vendor/firmware directory."""
import argparse
import hashlib
import json
from pathlib import Path
from urllib.request import urlopen


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('vendor', type=Path)
    parser.add_argument('--device', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--linux', type=Path, help='Local Linux v6.16 tree in place of the public source')
    args = parser.parse_args()
    pins = json.loads((args.device / 'scripts/data/nx769j-adreno-inputs.json').read_text())
    cache = args.device / '.cache'
    inputs = {}
    for name, spec in pins['firmware']['files'].items():
        data = (args.vendor / name).read_bytes()
        if len(data) != spec['bytes'] or hashlib.sha256(data).hexdigest() != spec['sha256']:
            raise SystemExit(f'Unexpected NX769J firmware: {name}')
        inputs[cache / 'firmware/gpu' / name] = data
    for name, digest in pins['linux']['files'].items():
        path = cache / 'adreno-source' / name
        if args.linux:
            data = (args.linux / name).read_bytes()
        elif path.is_file() and hashlib.sha256(path.read_bytes()).hexdigest() == digest:
            continue
        else:
            url = 'https://raw.githubusercontent.com/torvalds/linux/' + pins['linux']['tag'] + '/' + name
            with urlopen(url, timeout=60) as response:
                data = response.read()
        if hashlib.sha256(data).hexdigest() != digest:
            raise SystemExit(f'Linux source mismatch: {name}')
        inputs[path] = data
    for path, data in inputs.items():
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
    print('Verified A750 firmware and Linux register inputs')


if __name__ == '__main__':
    main()
