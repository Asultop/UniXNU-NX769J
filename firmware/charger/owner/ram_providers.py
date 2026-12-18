#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pack or audit an inert NX769J HyperOS4 provider archive. No DXE dispatch.

The first decoded page holds a 64-byte little-endian header and 18 fixed
records. The remaining bytes in the page are zero. Unchanged PE files
follow at page boundaries. Record order identifies files, not dependencies.
DEPEX is copied verbatim, including absence. No FFS wrappers are generated.
"""
import argparse
import hashlib
import json
import lzma
from pathlib import Path
import runpy
import struct
from uuid import UUID

ROOT = Path(__file__).resolve().parents[3]
STOCK = "862c3c1af2a19364213d11070ee72b371e55d2f2d5c073859599273a1900e804"
INDEX_SHA = "e2723c71b640dc9e757bf66d9f865bc3f8b8a45055a1266e607decde07326a1b"
RAW_SHA = "a376d541d923218569e468cc400a9e94d75122c4e8fab0a1e28bf3e6a8b02902"
PACKED_SHA = "e54ecf335fc7b0770dce4dac3468789ebd20b853f9e06df14d742acd485da2a1"
PAGE, RAW_BYTES, PACKED_BYTES = 4096, 1515520, 234689
# Signature/version, index bytes, record bytes, count, total bytes, stock SHA-256.
HEADER = struct.Struct("<8sIIII32s8x")
# UI name, FFS GUID (EFI order), absolute decoded offset, PE bytes, PE
# SHA-256, DEPEX bytes, DEPEX. All unused bytes are zero.
RECORD = struct.Struct("<24s16sII32sI60s")
PINS = (
    ("SmemDxe",  40960, "9a731f2c613fb1245eaafd5d16c79c0d812d72930bea1feadebb0bc16a008468"),
    ("DALSys", 438272, "05822ffee40db1c9f1c858def111a8e0b309371ac975f776992028b0142e8d8f"),
    ("HWIODxeDriver",  32768, "5d242af9311b6668d688507bf8b17e4122e680f8af609ce1d9576a9ad199ebf9"),
    ("ChipInfo",  49152, "479e233b41fc07decc0240ada8ace16032d99ce9a4991a3d74e6a659ce6d71ec"),
    ("PlatformInfoDxeDriver",  32768, "f31390de29625cf264f8789d0d819288859d2689bcdf2479a618da3496eb4d7a"),
    ("ULogDxe",  77824, "ddd2746026f66c21aacdee2f40daaf64697c9ed803b727c97cdd2165613f3fde"),
    ("CmdDbDxe",  32768, "4678ec20dbcbe332cdb73c1f594d0825d6d6fa3e49241e2444db25e8c86d18bc"),
    ("PwrUtilsDxe",  32768, "a0f354ede4cede08a196cbe33f1acf31f764431723b4578d6ecb662c7c88aae8"),
    ("NpaDxe",  77824, "85077d7378ec02af622a70bae923ba95b544ec332842b3a615be35b61a0b629a"),
    ("RpmhDxe",  65536, "b9ad6b950fc20ba2a4eeba783b75d5162245e13db3216a2078ce57650096b573"),
    ("VcsDxe",  53248, "57657f5de2b79c1022f4093cf5604400e2718d2f3ee9fb5da6859a5af904c4e7"),
    ("ClockDxe", 229376, "fa78164f95fceccc2a07ccd9085d9f3579d916e8d5e312924f334022fddaed7d"),
    ("ICBDxe",  53248, "f34eda23114b0bfcd0d00e15dd1898847f3869de794ee43113d99a9443a46dd6"),
    ("ShmBridgeDxeLA",  36864, "d365ea3664ae960718bc70c434a3b303270a332e69787e27ce92675c6961c45a"),
    ("ScmDxeCompat",  53248, "193ff793eab9ec1be1c99986c973d0b4d026cb433748f4587ea715c70fefad98"),
    ("PILProxyDxe",  40960, "d5a8c86cf6f860d8092a7d57d2b8270dba2284952098cbad3082344dad86dc6d"),
    ("PILDxe", 126976, "22f621add8f144480157eb4edb541f21b3be54493fbda253ebb0b7e71340d40f"),
    ("RscDxe",  36864, "130fe1f8c7e45669ad1cdc682ebf4dffbb35c8e03f13932bdec1ebd4242972cb"),
)
PREFIX = HEADER.pack(b"NXPROV01", PAGE, RECORD.size, 18, RAW_BYTES, bytes.fromhex(STOCK))
LZMA_HEADER = bytes.fromhex("5d00008000") + struct.pack("<Q", RAW_BYTES)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def extract(stock):
    require(sha(stock) == STOCK, "Unexpected HyperOS4 uefi.img")
    ffs = runpy.run_path(str(ROOT / "scripts/extract-uefi-drivers.py"))
    names = {name for name, _, _ in PINS}
    found = {}
    for row in ffs["flatten"](ffs["collect"](stock)):
        name = row["name"]
        if name in names:
            require(name not in found, f"Duplicate stock driver {name}")
            found[name] = row
    require(found.keys() == names, "Missing stock providers")
    return [found[name] for name, _, _ in PINS]


def check_pe(pe, pin):
    name, size, digest = pin
    require(len(pe) == size and pe[:2] == b"MZ", f"{name} size or DOS header")
    off, = struct.unpack_from("<I", pe, 60)
    require(off <= size - 94 and pe[off:off+4] == b"PE\0\0", f"{name} PE header")
    machine, magic, subsystem = (struct.unpack_from("<H", pe, off + i)[0] for i in (4, 24, 92))
    require((machine, magic, subsystem) == (0xaa64, 0x20b, 11), f"{name} expected AArch64 PE32+ DXE driver")
    require(sha(pe) == digest, f"{name} PE digest")


def assemble(rows):
    require(len(rows) == len(PINS) == 18, "Unexpected provider count")
    index = bytearray(PREFIX)
    body = bytearray()
    for row, pin in zip(rows, PINS):
        name, size, digest = pin
        require(row["name"] == name and row["type"] == 7, f"Expected FFS driver {name}")
        pe, depex, guid = row["payload"], row["depex"], bytes.fromhex(row["guid"])
        check_pe(pe, pin)
        require(len(guid) == 16 and len(depex) <= 60, f"{name} metadata size")
        index.extend(RECORD.pack(name.encode("ascii"), guid, PAGE + len(body), size,
                                 bytes.fromhex(digest), len(depex), depex))
        body.extend(pe)
    index = index.ljust(PAGE, b"\0")
    require(sha(index) == INDEX_SHA, "Unreviewed GUID, DEPEX or layout")
    return bytes(index + body)


def audit(image):
    require(len(image) == RAW_BYTES and image.startswith(PREFIX), "Bad decoded header or length")
    require(sha(image[:PAGE]) == INDEX_SHA, "Unexpected provider index")
    records = []
    cursor = PAGE
    for i, pin in enumerate(PINS):
        name, size, digest = pin
        ui, guid, offset, length, hashed, count, depex = RECORD.unpack_from(image, HEADER.size + RECORD.size*i)
        require(ui == name.encode("ascii").ljust(24, b"\0") and hashed.hex() == digest and
                offset == cursor and offset % PAGE == 0 and length == size and count <= len(depex),
                f"{name} invalid index")
        cursor += length
        check_pe(image[offset:cursor], pin)
        records.append(dict(name=name, guid=str(UUID(bytes_le=guid)), offset=offset,
                            size=length, sha256=digest, depex=depex[:count].hex()))
    require(cursor == len(image) and sha(image) == RAW_SHA, "Unreviewed decoded archive")
    return records


def pack(image):
    audit(image)
    # Match scripts/nx769j_adsp_ram.py. EDK II needs the known 64-bit size.
    stream = lzma.compress(image, format=lzma.FORMAT_ALONE, preset=6)
    require(stream[:5] == LZMA_HEADER[:5], "Unexpected LZMA properties")
    result = LZMA_HEADER + stream[13:]
    require(len(result) == PACKED_BYTES and sha(result) == PACKED_SHA, "Unexpected encoder output")
    return result


def verify(blob):
    require(len(blob) == PACKED_BYTES and blob.startswith(LZMA_HEADER) and sha(blob) == PACKED_SHA,
            "Unexpected compressed archive")
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_RAW,
                                   filters=[dict(id=lzma.FILTER_LZMA1, dict_size=8 << 20)])
    image = decoder.decompress(blob[13:], max_length=RAW_BYTES + 1)
    require(decoder.eof and not decoder.unused_data, "Incomplete or trailing LZMA data")
    return audit(image)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--uefi", type=Path, required=True)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--out", type=Path, help="Create a new archive")
    mode.add_argument("--verify", type=Path, help="Compare an existing archive to a fresh extraction")
    args = parser.parse_args()
    blob = pack(assemble(extract(args.uefi.read_bytes())))
    records = verify(blob)
    if args.out:
        with args.out.open("xb") as stream:
            stream.write(blob)
    else:
        require(args.verify.read_bytes() == blob, "Archive differs from HyperOS4 extraction")
    print(json.dumps(dict(stock_sha256=STOCK, index_sha256=INDEX_SHA, decoded_bytes=RAW_BYTES,
                          decoded_sha256=RAW_SHA, packed_bytes=len(blob), packed_sha256=sha(blob),
                          providers=records), indent=2))


if __name__ == "__main__":
    main()
