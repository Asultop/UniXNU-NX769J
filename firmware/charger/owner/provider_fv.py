# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pack pinned PE32 sections as non-dispatched FV files for late LoadImage."""
import struct
import subprocess
import tempfile
from pathlib import Path
from uuid import UUID

from . import ram_providers as providers
from .ram_config import _wrap, require, sha


# Only the PE section encoding changes. Preserve DEPEX, UI, type and order.
REPACK = {
    "BdsDxe": "a0da3d717b28657be5b95b623326f378f4aaf1e2236181fcfbe90ec7c96aea30",
    "HiiDatabase": "0b6e0733fb645d6ba23fc863a89b2cdeb4c81582e4b982afb2832c8e466509d9",
    "PmicDxe": "49752fe9927b0fbc69fe4725fdc9aed728a1dc891384e922afc3b95cb47c7e71",
}
TOOL = "99c214206b54e3ceee53e63e9f40751e5585abcc17fc2517d5c43fabb1dee4c8"


def section(kind, data):
    return (len(data) + 4).to_bytes(3, "little") + bytes([kind]) + data


def encode(tool, pe):
    with tempfile.TemporaryDirectory() as folder:
        src, packed, check = (Path(folder) / f for f in ("pe", "encoded", "check"))
        src.write_bytes(pe)
        for op, source, dest in (("-e", src, packed), ("-d", packed, check)):
            subprocess.run([tool, op, "--uefi", "-o", dest, source], check=True)
        require(check.read_bytes() == pe, "EFI decompression mismatch")
        return section(1, struct.pack("<IB", len(pe), 1) + packed.read_bytes())


def file_with_sections(bt, header, parts):
    f = bytearray(header)
    require(len(f) == 24 and f[19] == 0 and f[17] == 0xaa, "Unexpected FFS attributes")
    for part in parts:
        f.extend(bytes(-len(f) % 4))
        f.extend(part)
    bt.put24(f, 20, len(f))
    bt.file_checksum(f)
    return bytes(f)


def include_providers(bt, base, stock, tool, compress):
    require(sha(tool.read_bytes()) == TOOL, "Unexpected Mu TianoCompress")
    raw = providers.assemble(providers.extract(stock))
    records = providers.audit(raw)
    source = bt.compressed_volume(base)[4]
    _, size, files = bt.fv_files(source, 8)
    require(len(files) == 43 and size <= 0x410000, "Unexpected PIL volume")
    result = bytearray(source[:files[0][0]])
    expected = []
    seen = set()

    def append(guid, f):
        result.extend(b"\xff" * (-len(result) % 8))
        expected.append((len(result), guid, f))
        result.extend(f)

    for _, guid, f in files:
        if f[18] == 7:
            parts = list(bt.sections(f, 24, len(f)))
            name = next((s[4:].decode("utf-16le").rstrip("\0") for _, t, s in parts if t == 21), "")
            if name in REPACK:
                require(sha(f) == REPACK[name] and name not in seen, "Changed base " + name)
                seen.add(name)
                require([t for _, t, _ in parts] == [19, 16, 21], "Unexpected driver sections")
                f = file_with_sections(bt, f[:24], [parts[0][2], encode(tool, parts[1][2]), parts[2][2]])
        append(guid, f)
    require(seen == REPACK.keys(), "Missing base driver")
    for r in records:
        off = r["offset"]
        pe = section(16, raw[off:off + r["size"]])
        ui = section(21, (r["name"] + "\0").encode("utf-16le"))
        # FREEFORM has no automatic DXE entry. The audited index owns dependency order.
        header = UUID(r["guid"]).bytes_le + bytes.fromhex("00aa0200000000f8")
        append(r["guid"], file_with_sections(bt, header, [encode(tool, pe), ui]))
    require(len(set(g for _, g, _ in expected)) == len(expected), "Duplicate FV file")
    require(len(result) <= len(source), "No room for late providers")
    used = len(result)
    result.extend(b"\xff" * (len(source) - used))
    fd = _wrap(bt, base, compress(bytes(result)))
    actual = bt.compressed_volume(fd)[4]
    require(actual == result and bt.fv_files(actual, 8)[2] == expected, "FV readback failed")
    return fd, dict(providers=len(records), free=len(source)-used, fd_sha256=sha(fd))
