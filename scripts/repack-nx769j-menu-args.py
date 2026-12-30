#!/usr/bin/env python3
"""Edit one XNU argument line inside a packed NX769J boot image."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import struct
import subprocess
import sys
import tempfile
import tomllib
import zlib
from pathlib import Path

FAT_OFFSET = 0x2B21000
LARGE_SIZE = 128 << 20
PARTITION_SIZE = 100663296
SALT = "5934e1c72fdf76a24cf6ebf85ba3bdfde0584e8bbd27c0e02b0eb7a4170d5110"
MEMBER = "/EFI/UniXNU/unixnu.toml"


def require(value: bool, message: str) -> None:
    if not value:
        raise ValueError(message)


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def padded(data: bytes) -> bytes:
    return data + bytes(-len(data) % 4096)


def unpack_boot(image: bytes) -> tuple[bytes, bytes, bytes]:
    require(len(image) == PARTITION_SIZE and image[:8] == b"ANDROID!", "Expected a 96 MiB Android v4 boot image")
    hsize = struct.unpack_from("<I", image, 20)[0]
    version = struct.unpack_from("<I", image, 40)[0]
    require(hsize == 1584 and version == 4, "Expected Android boot v4 header 1584")
    compressed_size = struct.unpack_from("<I", image, 8)[0]
    require(4096 + compressed_size <= len(image), "Compressed bundle exceeds image")
    stream = zlib.decompressobj(31)
    bundle = stream.decompress(image[4096:4096 + compressed_size])
    require(stream.eof and len(bundle) == FAT_OFFSET + LARGE_SIZE, "Unexpected packed bundle layout")
    require(stream.unused_data, "Missing transport DTB after boot bundle")
    return image[:4096], bundle, stream.unused_data


def edit_args(text: str, remove: list[str], add: list[str]) -> tuple[str, list[str]]:
    if not remove and not add:
        raise ValueError("At least one argument edit is required")
    old = tomllib.loads(text)
    pattern = re.compile(r'^args = "([^"\n]*)"$', re.MULTILINE)
    matches = list(pattern.finditer(text))
    require(len(matches) == 1, "Expected exactly one XNU args line")
    tokens = matches[0].group(1).split()
    removed = []
    for name in remove:
        require(name and "=" not in name and '"' not in name, "Remove arguments by name")
        hits = [token for token in tokens if token.partition("=")[0] == name]
        require(len(hits) == 1, f"Expected one {name} argument, found {len(hits)}")
        tokens = [token for token in tokens if token.partition("=")[0] != name]
        removed.extend(hits)
    for value in add:
        require(value and "=" in value and '"' not in value and "\\" not in value,
                "Added arguments must be unquoted NAME=VALUE tokens")
        name = value.partition("=")[0]
        require(not any(token.partition("=")[0] == name for token in tokens), f"Duplicate added argument {name}")
        tokens.append(value)
    changed = text[:matches[0].start()] + 'args = "' + " ".join(tokens) + '"' + text[matches[0].end():]
    new = tomllib.loads(changed)
    require(new.get("boot") == old.get("boot") and len(new.get("entry", [])) == len(old.get("entry", [])),
            "Menu structure changed")
    return changed, removed


def tree_digest(volume) -> dict[str, tuple[int, str]]:
    result = {}
    def walk(path: str) -> None:
        for name in volume.listdir(path):
            full = (path.rstrip("/") + "/" + name) if path != "/" else "/" + name
            info = volume.getinfo(full)
            if info.is_dir:
                walk(full)
            else:
                data = volume.readbytes(full)
                result[full] = (len(data), sha256(data))
    walk("/")
    return result


def patch_fat(fat: bytes, work: Path, remove: list[str], add: list[str]) -> tuple[bytes, dict]:
    from pyfatfs.PyFatFS import PyFatFS
    source = work / "source.fat"
    changed = work / "changed.fat"
    source.write_bytes(fat)
    changed.write_bytes(fat)
    with PyFatFS(str(source), read_only=True) as volume:
        original = volume.readbytes(MEMBER)
        before = tree_digest(volume)
    changed_text, removed = edit_args(original.decode("utf-8"), remove, add)
    encoded = changed_text.encode("utf-8")
    with PyFatFS(str(changed)) as volume:
        volume.remove(MEMBER)
        volume.writebytes(MEMBER, encoded)
    with PyFatFS(str(changed), read_only=True) as volume:
        require(volume.readbytes(MEMBER) == encoded, "Menu TOML readback mismatch")
        after = tree_digest(volume)
    require(set(before) == set(after), "Menu edit changed FAT membership")
    files = sorted(path for path in before if before[path] != after[path])
    require(files == [MEMBER], "Menu edit changed another FAT file")
    result = changed.read_bytes()
    require(len(result) == LARGE_SIZE, "Patched FAT changed size")
    return result, {"removed": removed, "added": add, "changed_files": files,
                    "toml_sha256": sha256(encoded)}


def build(source: Path, output: Path, avbtool: Path, remove: list[str], add: list[str],
          report_path: Path | None) -> dict:
    require(source.is_file() and avbtool.is_file(), "Missing source image or avbtool")
    require(not output.exists(), "Output must be a new file")
    image = source.read_bytes()
    header, bundle, tail = unpack_boot(image)
    before_bundle = sha256(bundle)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp_name:
        work = Path(tmp_name)
        fat, edit = patch_fat(bundle[FAT_OFFSET:], work, remove, add)
        changed_bundle = bundle[:FAT_OFFSET] + fat
        compressed = zlib.compress(changed_bundle, 9, wbits=31) + tail
        preimage = bytearray(header + padded(compressed))
        struct.pack_into("<I", preimage, 8, len(compressed))
        staged = work / "boot.img"
        staged.write_bytes(preimage)
        command = [sys.executable, str(avbtool), "add_hash_footer", "--image", str(staged),
                   "--partition_name", "boot", "--partition_size", str(PARTITION_SIZE),
                   "--algorithm", "NONE", "--salt", SALT,
                   "--prop", "com.android.build.boot.os_version:14",
                   "--prop", "com.android.build.boot.security_patch:2025-03-01",
                   "--prop", "com.android.build.boot.fingerprint:nubia/NX769J/NX769J:14/UKQ1.230917.001/20250331.162825:user/release-keys"]
        subprocess.run(command, check=True)
        subprocess.run([sys.executable, str(avbtool), "verify_image", "--image", str(staged)], check=True)
        result = staged.read_bytes()
    require(len(result) == PARTITION_SIZE, "Repacked image size changed")
    out_header, out_bundle, out_tail = unpack_boot(result)
    require(out_header[:8] == header[:8] and out_header[12:] == header[12:] and out_tail == tail,
            "Boot header or transport DTB changed")
    require(out_bundle[:FAT_OFFSET] == bundle[:FAT_OFFSET], "Entry or firmware changed")
    output.write_bytes(result)
    report = {"source": str(source.resolve()), "source_sha256": sha256(image),
              "output": str(output.resolve()), "output_sha256": sha256(result),
              "bundle_sha256_before": before_bundle, "bundle_sha256_after": sha256(out_bundle),
              "member": MEMBER, **edit}
    if report_path:
        require(not report_path.exists(), "Report must be a new file")
        report_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--avbtool", type=Path, required=True)
    parser.add_argument("--remove-arg", action="append", default=[])
    parser.add_argument("--add-arg", action="append", default=[])
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    print(json.dumps(build(args.source, args.output, args.avbtool,
                           args.remove_arg, args.add_arg, args.report), indent=2))


if __name__ == "__main__":
    main()
