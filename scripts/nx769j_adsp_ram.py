"""Build a deterministic read-only ADSP FAT16 from the NX769J HyperOS4 release."""
import argparse
import hashlib
import lzma
import os
from pathlib import Path
import re
import runpy
import struct
import sys
from uuid import UUID

from nx769j_adsp import check_service, check_split, require

MODEM = 'a3f18b690502a04df075116c495524714e40ea2dd3dbf74b725020d5783c149a'
DEST = '/EFI/UniXNU/Payloads/adsp.lzm'
PROVIDERS = '/EFI/UniXNU/Payloads/prov.lzm'
PROVIDER_SHA = 'e54ecf335fc7b0770dce4dac3468789ebd20b853f9e06df14d742acd485da2a1'
CONFIG_SHA = 'a250cac9f91baa349dfe21b3602d94d78bd406a0a9d9a0511300679318e1c553'
PROVIDER_MARKER = 'NX769J ADSP providers verified'.encode('utf-16le')
SIZE = 24 << 20
SECTOR = 512
CLUSTER = 2048
FAT_SECTORS = 48
ROOT_SECTOR = 1 + 2 * FAT_SECTORS
FIRST = (ROOT_SECTOR + 32) * SECTOR
RAW_SHA = 'e49ffb5c4dc1ea14246ab066ebf55378dc2b625e4968ad3033203610a547fc0b'
PACKED_SHA = 'b75bc8cc09e79bfcd84cd2e9beb80f4916f54df450fd7ecbc35c3486b32fb52e'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def verify_providers(data, drivers, fd=None):
    loader = drivers['DarwinBoot']
    require(digest(data) == PROVIDER_SHA and PROVIDER_MARKER in loader and
            bytes.fromhex(PROVIDER_SHA) in loader and bytes.fromhex(CONFIG_SHA) in loader and
            digest(drivers.get('uefipil.cfg', b'')) == CONFIG_SHA, 'ADSP provider identity mismatch')
    tool = runpy.run_path(str(Path(__file__).resolve().parents[1] / 'firmware/charger/owner/ram_providers.py'))
    records = tool['verify'](data)
    require(len(records) == 18, 'ADSP provider count mismatch')
    if fd is None:
        require(not any(r['name'] in drivers for r in records), 'Provider names require an audited FD')
        return set()
    extractor = runpy.run_path(str(Path(__file__).with_name('extract-uefi-drivers.py')))
    rows = list(extractor['flatten'](extractor['collect'](fd)))
    guids = {UUID(r['guid']).bytes_le.hex() for r in records}
    if not any(r['name'] in drivers for r in records) and not any(r['guid'] in guids for r in rows):
        return set()
    # FV-backed images must all be FREEFORM, never DXE dispatch candidates.
    from uefi_firmware import efi_compressor
    result = set()
    for record in records:
        name = record['name']
        guid = UUID(record['guid']).bytes_le.hex()
        matches = [r for r in rows if r['name'] == name or r['guid'] == guid]
        require(len(matches) == 1 and matches[0]['name'] == name and matches[0]['guid'] == guid
                and matches[0]['type'] == 2 and drivers.get(name) == b'', 'Unexpected provider ' + name)
        result.add(name)
    # Extract the compressed sections from the actual FV, not the RAM archive.
    default = Path(__file__).resolve().parents[1] / 'out/ios27/core'
    core = Path(os.environ.get('UNIXNU_ROOT', default))
    sys.path.insert(0, str(core / 'scripts'))
    try:
        from unixnu import boot_template as bt
    finally:
        sys.path.pop(0)
    files = bt.fv_files(bt.compressed_volume(fd)[4], 8)[2]
    for record in records:
        f, = (f for _, guid, f in files if guid == record['guid'])
        (_, kind, body), (_, ui, title) = bt.sections(f, 24, len(f))
        length = record['size'] + 4
        require(kind == 1 and ui == 21 and title[4:] == (record['name'] + '\0').encode('utf-16le')
                and body[4:9] == struct.pack('<IB', length, 1)
                and body[9:17] == struct.pack('<II', len(body) - 17, length), 'Invalid FV section')
        pe = efi_compressor.EfiDecompress(body[9:], len(body) - 9)
        require(len(pe) == length and pe[:4] == length.to_bytes(3, 'little') + b'\x10'
                and digest(pe[4:]) == record['sha256'], 'FV provider PE mismatch')
    return result


def read_release(modem):
    from pyfatfs.PyFatFS import PyFatFS

    with modem.open('rb') as stream:
        require(hashlib.file_digest(stream, 'sha256').hexdigest() == MODEM, 'Wrong modem firmware')
    with PyFatFS(str(modem), read_only=True) as fs:
        check_service(fs.readbytes('/image/battmgr.jsn'))
        files = {}
        for name in sorted(fs.listdir('/image')):
            if re.fullmatch(r'adsp(_dtb)?\.(mdt|b\d\d)', name, re.I):
                require(name.lower() not in files, 'Duplicate ADSP file')
                files[name.lower()] = fs.readbytes('/image/' + name)
    used = set()

    def read(name, limit):
        require(name in files and len(files[name]) <= limit, 'Missing or oversized ' + name)
        used.add(name)
        return files[name]

    for stem in ('adsp_dtb', 'adsp'):
        check_split(stem, read)
    require(len(used) == 60 and used == files.keys(), 'Unexpected ADSP file set')
    return files


def directory_entry(image, offset, name, attr, cluster, length):
    # Fixed 1980-01-01 date, no long-name aliases or per-machine timestamps.
    struct.pack_into('<11sB10xHHHI', image, offset, name, attr, 0, 33, cluster, length)


def make_volume(files):
    image = bytearray(SIZE)
    struct.pack_into('<3s8sHBHBHHBHHHII', image, 0, b'\xeb\x3c\x90', b'NX769J  ', SECTOR,
                     CLUSTER // SECTOR, 1, 2, 512, SIZE // SECTOR, 0xf8, FAT_SECTORS, 32, 64, 0, 0)
    struct.pack_into('<BBBI11s8s', image, 36, 0x80, 0, 0x29, 0x769ad501, b'NXADSP     ', b'FAT16   ')
    image[510:512] = b'\x55\xaa'
    table = bytearray(FAT_SECTORS * SECTOR)
    struct.pack_into('<HHH', table, 0, 0xfff8, 0xffff, 0xffff)
    directory_entry(image, ROOT_SECTOR * SECTOR, b'IMAGE      ', 0x10, 2, 0)
    directory_entry(image, FIRST, b'.          ', 0x10, 2, 0)
    directory_entry(image, FIRST + 32, b'..         ', 0x10, 0, 0)
    next_cluster = 3
    for i, (name, data) in enumerate(sorted(files.items()), 2):
        stem, ext = name.upper().split('.')
        require(i < CLUSTER // 32 and len(stem) <= 8 and len(ext) == 3 and data, 'Invalid 8.3 file')
        offset = FIRST + (next_cluster - 2) * CLUSTER
        count = (len(data) + CLUSTER - 1) // CLUSTER
        require(offset + count * CLUSTER <= SIZE, 'ADSP exceeds RAM disk')
        directory_entry(image, FIRST + i * 32, (stem.ljust(8) + ext).encode(), 0x21, next_cluster, len(data))
        for n in range(count):
            struct.pack_into('<H', table, 2 * next_cluster, 0xffff if n + 1 == count else next_cluster + 1)
            next_cluster += 1
        image[offset:offset + len(data)] = data
    image[SECTOR:ROOT_SECTOR * SECTOR] = table * 2
    return image


def pack(image):
    # EDK II consumes LZMA-Alone with a known 64-bit decoded size.
    payload = lzma.compress(image, format=lzma.FORMAT_ALONE, preset=6)
    return payload[:5] + struct.pack('<Q', len(image)) + payload[13:]


def verify(payload):
    require(digest(payload) == PACKED_SHA, 'Unrecognized ADSP archive')
    require(payload[5:13] == struct.pack('<Q', SIZE), 'Incorrect decoded size')
    # EDK II reads the decoded size separately. liblzma's Alone wrapper
    # rejects the combination of a known size and the end-of-stream marker.
    require(payload[:5] == bytes.fromhex('5d00008000'), 'Wrong LZMA properties')
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_RAW,
                                   filters=[dict(id=lzma.FILTER_LZMA1, dict_size=8 << 20)])
    image = decoder.decompress(payload[13:], max_length=SIZE + 1)
    require(decoder.eof and not decoder.unused_data and len(image) == SIZE and digest(image) == RAW_SHA,
            'Invalid ADSP FAT16')
    return image


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--modem', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    args = parser.parse_args()
    archive = pack(make_volume(read_release(args.modem)))
    verify(archive)
    with args.out.open('xb') as out:
        out.write(archive)
    print(args.out, len(archive), digest(archive))
