"""Create and validate the private 24A446 XNUP member for the NX769J ADSP pair."""
import hashlib
from pathlib import Path
import struct

ENTRY = 'adsp-pair'
PROPERTY = 'AdspFirmware'
MAGIC = b'NXADSP01'
FAMILY = 2
BLOCK = 65536
DATA = 5 * 4096
MAX_BYTES = 22 << 20
MODEM = 'a3f18b690502a04df075116c495524714e40ea2dd3dbf74b725020d5783c149a'
SERVICE = 'be8c6fba330908e4683fb6282761cb08485a302d6a66e09721e102e342f27236'
# name, wire offset, MDT size, ELF prefix size, payload size, metadata SHA-256
IMAGES = (
    ('adsp_dtb', 4096, 4044, 148, 56464, '29146fc0eacba1b5985461a2e9deb55a89e17cbfbee7d757719fca4e9bbfdd99'),
    ('adsp', 8192, 8364, 1876, 24231064, 'f6100269d899d42e1868d426328003de878c0d8704747fe3d6f446dd1eb2f944'),
)
HEADER = struct.Struct('<8sII')


def require(condition, message):
    if not condition:
        raise ValueError(message)


def parts(mdt, info):
    name, _, size, prefix, expected, digest = info
    require(len(mdt) == size and hashlib.sha256(mdt).hexdigest() == digest, f'unmatched {name} metadata')
    count = (prefix - 52) // 32
    require(struct.unpack_from('<I', mdt, prefix + 4)[0] == 7 and
            struct.unpack_from('<I', mdt, prefix + 20)[0] == 48 * count, 'bad split digest table')
    start = prefix + 0x120
    total = 0
    for i in range(count):
        length, = struct.unpack_from('<I', mdt, 52 + 32*i + 16)
        slot = mdt[start + i*48:start + (i+1)*48]
        if not i:
            require(hashlib.sha384(mdt[:prefix]).digest() == slot, 'header digest mismatch')
        elif i == count-1 or not length:
            require(slot == bytes(48), 'nonempty sentinel or BSS digest')
        else:
            total += length
            yield i, length, slot
    require(total == expected, 'split file size mismatch')


def build(modem):
    import lz4.block
    from pyfatfs.PyFatFS import PyFatFS
    path = Path(modem)
    with path.open('rb') as f:
        require(hashlib.file_digest(f, 'sha256').hexdigest() == MODEM, 'expected NX769J HyperOS4 modem.img')
    blob = bytearray(DATA)
    with PyFatFS(str(path), read_only=True) as fs:
        require(hashlib.sha256(fs.readbytes('/image/battmgr.jsn')).hexdigest() == SERVICE,
                'unexpected charger service')
        for info in IMAGES:
            name, base, size, prefix, _, _ = info
            stem = '/image/' + name
            meta = fs.readbytes(stem + '.mdt')
            require(len(meta) == size and fs.readbytes(stem + '.b00') == meta[:prefix] and
                    fs.readbytes(stem + '.b%02d' % ((prefix - 52)//32 - 1)) == meta[prefix:],
                    'MDT and split metadata disagree')
            blob[base:base+size] = meta
            for i, length, digest in parts(meta, info):
                chunk = fs.readbytes(stem + '.b%02d' % i)
                require(len(chunk) == length and hashlib.sha384(chunk).digest() == digest,
                        f'wrong split image {name} program {i}')
                for pos in range(0, length, BLOCK):
                    raw = chunk[pos:pos+BLOCK]
                    compressed = lz4.block.compress(raw, store_size=False)
                    data = compressed if len(compressed) < len(raw) else raw
                    blob.extend(struct.pack('<I', len(data)))
                    blob.extend(data)
    HEADER.pack_into(blob, 0, MAGIC, FAMILY, len(blob))
    return bytes(blob)


def validate(blob):
    import lz4.block
    require(DATA < len(blob) <= MAX_BYTES and HEADER.unpack_from(blob) == (MAGIC, FAMILY, len(blob)),
            'bad resident ADSP member')
    start = HEADER.size
    pos = DATA
    blocks = loaded = files = 0
    for info in IMAGES:
        name, base, size, *_ = info
        require(not any(blob[start:base]), 'nonzero metadata padding')
        meta = blob[base:base+size]
        start = base+size
        for i, length, digest in parts(meta, info):
            sha = hashlib.sha384()
            for at in range(0, length, BLOCK):
                want = min(BLOCK, length-at)
                require(pos+4 <= len(blob), 'truncated ADSP block')
                n, = struct.unpack_from('<I', blob, pos)
                pos += 4
                require(0 < n <= want and pos+n <= len(blob), 'invalid ADSP block size')
                data = blob[pos:pos+n]
                if n != want:
                    try:
                        data = lz4.block.decompress(data, uncompressed_size=want)
                    except lz4.block.LZ4BlockError as exc:
                        raise ValueError('bad ADSP LZ4 block') from exc
                require(len(data) == want, 'short ADSP block')
                sha.update(data)
                blocks += 1
                loaded += want
                pos += n
            require(sha.digest() == digest, f'ADSP program digest mismatch {name} {i}')
            files += 1
    require(not any(blob[start:DATA]) and pos == len(blob), 'extra ADSP data')
    return dict(family=FAMILY, modem_sha256=MODEM, bytes=len(blob), sha256=hashlib.sha256(blob).hexdigest(),
                blocks=blocks, nonempty_loads=files, copied=loaded)


if __name__ == '__main__':
    import json
    import argparse
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('modem_img', type=Path)
    parser.add_argument('--out', type=Path)
    args = parser.parse_args()
    member = build(args.modem_img)
    print(json.dumps(validate(member),indent=2))
    if args.out:
        with args.out.open('xb') as f:
            f.write(member)
