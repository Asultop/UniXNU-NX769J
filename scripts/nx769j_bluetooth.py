# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check or stage a single NX769J Bluetooth FAT image for QcaBluetooth."""
import argparse
from hashlib import sha256
from io import BytesIO
import json
from pathlib import Path
import re
from struct import unpack_from
from tempfile import TemporaryDirectory
import time

MANIFEST = Path(__file__).resolve().parents[1] / 'firmware/bluetooth/manifest.json'


def identity(data):
    return {'bytes': len(data), 'sha256': sha256(data).hexdigest()}


def check_tlv(name, data):
    patch = name.endswith('.tlv')
    if (len(data) < 5 or data[0] != (1 if patch else 2) or
            int.from_bytes(data[1:4], 'little') != len(data) - 4):
        raise ValueError('Invalid Hamilton TLV ' + name)
    if patch:
        if len(data) < 28 or data[14] > 3:
            raise ValueError('Invalid patch header ' + name)
        return
    # Check the tags the locked btqca initializer consumes. Do not log values.
    pos = 4
    required = {2: 6, 17: 6, 27: 12}
    while pos < len(data):
        if pos + 12 > len(data):
            raise ValueError('Truncated NVM header ' + name)
        tag, size = unpack_from('<HH', data, pos)
        pos += 12 + size
        if pos > len(data) or (tag in (2, 17, 27) and required.pop(tag, None) != size):
            raise ValueError('Invalid NVM record ' + name)
    if required:
        raise ValueError('Incomplete NVM ' + name)


def request_name(name):
    """Return the exact qca_get_nvm_name_by_board spelling, preserving the FAT name separately."""
    if re.fullmatch(r'hmtbtfw(?:10|20)\.tlv|hmtnv(?:10|20)\.bin', name):
        return 'qca/' + name
    match = re.fullmatch(r'(hmtnv(?:10|20))\.b([0-9a-f]{2,4})', name)
    if not match or int(match[2], 16) in (0, 0xffff):
        raise ValueError('Invalid board NVM name ' + name)
    return f'qca/{match[1]}.b{int(match[2], 16):02x}'


def board_digest(files, names):
    digest = sha256()
    for name in sorted(names):
        digest.update(name.encode('ascii') + b'\0' + sha256(files[name]).digest())
    return digest.hexdigest()


def inventory(files, roms):
    requests = {}
    for rom, spec in roms.items():
        version = f'hmtbtfw{rom}.ver'
        if files.get(version) != (spec['version'] + '\n').encode('ascii'):
            raise ValueError('Version mismatch ' + version)
        for name, pin in spec['files'].items():
            if name not in files or identity(files[name]) != pin:
                raise ValueError('Firmware mismatch ' + name)
        variants = [n for n in files if n.startswith(f'hmtnv{rom}.b') and n not in spec['files']]
        if len(variants) != spec['board_files']:
            raise ValueError('Board NVM count mismatch for ' + rom)
        for name in [*spec['files'], *sorted(variants)]:
            key = request_name(name)
            if key in requests:
                raise ValueError('Ambiguous Bluetooth request ' + key)
            check_tlv(name, files[name])
            requests[key] = {'file': name, **identity(files[name])}
        if board_digest(files, variants) != spec['boards_sha256']:
            raise ValueError('Board NVM digest mismatch for ' + rom)
    if len(files) != len(requests) + len(roms):
        raise ValueError('Unexpected FAT inventory')
    return requests


def inspect_image(image):
    profiles = json.loads(MANIFEST.read_bytes())['images']
    if image.stat().st_size not in {p['bytes'] for p in profiles.values()}:
        raise ValueError('Unrecognized Bluetooth image length')
    raw = image.read_bytes()
    fingerprint = identity(raw)
    family = next((key for key, p in profiles.items() if all(p[k] == v for k, v in fingerprint.items())), None)
    if not family:
        raise ValueError('Unrecognized Bluetooth image digest')
    # Parse only the pinned snapshot. Never reopen the input for extraction.
    from pyfatfs.PyFatFS import PyFatBytesIOFS
    with PyFatBytesIOFS(BytesIO(raw)) as volume:
        files = {}
        for path in volume.walk.files():
            if not re.fullmatch(r'/image/[a-z0-9]+\.[a-z0-9]+', path) or path[7:] in files:
                raise ValueError('Unexpected Bluetooth FAT path ' + path)
            files[path[7:]] = volume.readbytes(path)
    requests = inventory(files, profiles[family]['roms'])
    report = dict(family=family, image=fingerprint, requests=requests, hardware_verified=False)
    return report, files


def publish_stage(root, output):
    # Windows can keep a handle on a newly created firmware file briefly.
    # Retry only the directory rename and never overwrite a competing output.
    for delay in (0.05, 0.1, 0.2, 0.4, None):
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        try:
            root.rename(output)
            return
        except PermissionError as exc:
            if delay is None or getattr(exc, 'winerror', None) not in (5, 32):
                raise
            time.sleep(delay)


def stage(image, output=None):
    report, files = inspect_image(image)
    if output is not None:
        if output.exists() or output.is_symlink():
            raise FileExistsError(output)
        output.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=output.parent) as tmp:
            root = Path(tmp) / 'addon'
            folder = root / 'firmware/qca'
            folder.mkdir(parents=True)
            for entry in report['requests'].values():
                name = entry['file']
                (folder / name).write_bytes(files[name])
            (root / 'bluetooth-firmware.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf8')
            publish_stage(root, output)
    return report


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('image', type=Path)
    parser.add_argument('--out', type=Path, help='new private staging directory, omit for read-only verification')
    args = parser.parse_args()
    try:
        result = stage(args.image, args.out)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    print(result['family'], result['image']['sha256'], len(result['requests']), 'requests, hardware unverified')
