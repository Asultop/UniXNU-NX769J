#!/usr/bin/env python3
"""Check a local NX769J Adreno 750 firmware directory against one complete release."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import stat


ROOT = Path(__file__).resolve().parents[1]
VERSIONS = {'stock': '20240716.171840', 'reference': '11.0.3'}
MANIFESTS = {
    'stock': ROOT / 'package/gpu/firmware/Nx769jGpuFirmware-20240716.171840.json',
    'reference': ROOT / 'scripts/data/nx769j-adreno-inputs.json',
}
FILES = ('gen70900_sqe.fw', 'gmu_gen70900.bin', 'gen70900_aqe.fw', 'gen70900_zap.mbn')


def unique_keys(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f'duplicate manifest key {key!r}')
        result[key] = value
    return result


def load_manifest(path):
    """Read the firmware section shared with the board's GPU builder."""
    try:
        doc = json.loads(path.read_text(encoding='utf-8'), object_pairs_hook=unique_keys)
        fw = doc['firmware']
        if not isinstance(fw['package'], str) or not fw['package'].strip():
            raise ValueError('missing package identity')
        files = fw['files']
        if not isinstance(files, dict) or files.keys() != set(FILES):
            raise ValueError('expected exactly the four gen70900 filenames')
        for name, pin in files.items():
            if type(pin['bytes']) is not int or pin['bytes'] <= 0:
                raise ValueError(f'invalid byte count for {name}')
            if not isinstance(pin['sha256'], str) or not re.fullmatch('[0-9a-f]{64}', pin['sha256']):
                raise ValueError(f'invalid SHA-256 for {name}')
        return fw
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f'invalid manifest {path} ({exc})') from exc


def check_firmware(open_member, profile='auto'):
    """Open each logical file once. A single profile must match every size and digest."""
    if profile not in ('auto', *MANIFESTS):
        raise ValueError(f'unknown profile {profile!r}')
    releases = {key: load_manifest(path) for key, path in MANIFESTS.items()}
    for key, fw in releases.items():
        if not re.search(rf'(?<![0-9.]){re.escape(VERSIONS[key])}(?![0-9.])', fw['package']):
            raise ValueError(f'{MANIFESTS[key]} does not name the expected release {VERSIONS[key]}')
    common = set(releases)
    files = {}
    for name in FILES:
        digest = hashlib.sha256()
        size = 0
        try:
            with open_member(name) as stream:
                while chunk := stream.read(65536):
                    size += len(chunk)
                    digest.update(chunk)
        except OSError as exc:
            files[name] = {'matches': [], 'error': str(exc)}
            common.clear()
            continue
        sha = digest.hexdigest()
        pins = {key: fw['files'][name] for key, fw in releases.items()}
        sized = [key for key, pin in pins.items() if pin['bytes'] == size]
        matches = [key for key in sized if pins[key]['sha256'] == sha]
        files[name] = {'bytes': size, 'sha256': sha, 'matches': matches}
        if not matches:
            files[name]['error'] = 'SHA-256 mismatch' if sized else 'size mismatch'
        common.intersection_update(matches)

    detected = next(iter(common)) if len(common) == 1 else None
    result = {'requested': profile, 'detected': detected, 'files': files}
    if any('error' in entry for entry in files.values()):
        result['error'] = 'unreadable or unrecognized firmware'
    elif not common:
        result['error'] = 'mixed firmware profiles'
    elif detected is None:
        result['error'] = 'ambiguous firmware profiles'
    elif profile not in ('auto', detected):
        result['error'] = f'expected {profile}, found {detected}'
    if detected:
        result['version'] = VERSIONS[detected]
        result['package'] = releases[detected]['package']
    result['ok'] = 'error' not in result
    return result


def read_shared_gmu(path, device=ROOT):
    """The CPU staging path consumes only the image shared by both firmware sets."""
    path = Path(path)
    name = 'gmu_gen70900.bin'
    if path.name != name or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError(f'expected a regular {name} file')
    pins = [load_manifest(Path(device) / p.relative_to(ROOT))['files'][name] for p in MANIFESTS.values()]
    with path.open('rb') as stream:
        data = stream.read(78588 + 1)
    digest = hashlib.sha256(data).hexdigest()
    if len(data) != 78588 or any((p['bytes'], p['sha256']) != (len(data), digest) for p in pins):
        raise ValueError('GMU size or digest differs from the two NX769J releases')
    return data


def check_directory(directory, profile='auto'):
    directory = Path(directory)

    def open_member(name):
        path = directory / name
        if not stat.S_ISREG(path.lstat().st_mode):
            raise OSError(f'expected a regular file at {path}')
        return path.open('rb')

    return check_firmware(open_member, profile)


def main(argv=None):
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('directory', type=Path, help='directory containing the four vendor/firmware files')
    cli.add_argument('--profile', choices=('auto', *MANIFESTS), default='auto',
                     help='stock (20240716.171840), reference (11.0.3) or auto (default)')
    cli.add_argument('--json', action='store_true', help='emit the complete report as JSON')
    args = cli.parse_args(argv)
    try:
        result = check_directory(args.directory, args.profile)
    except (OSError, ValueError) as exc:
        result = {'ok': False, 'error': str(exc)}
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for name, entry in result.get('files', {}).items():
            details = f"{entry['bytes']} {entry['sha256']} " if 'bytes' in entry else ''
            print(name, details + (entry.get('error') or ','.join(entry['matches'])))
        if result['ok']:
            print('PASS', result['detected'], result['version'])
        else:
            print('FAIL', result['error'])
    return 0 if result['ok'] else 1


if __name__ == '__main__':
    raise SystemExit(main())
