#!/usr/bin/env python3
"""Build a matched AdrenoMetal and Turnip pair or update the R43 scanout kernel."""
from __future__ import annotations

import argparse
import hashlib
import json
import lzma
from pathlib import Path
import plistlib
import runpy
import shutil
import struct
import subprocess
import tempfile
import uuid
import zlib

HERE = Path(__file__).resolve().parent
GPU = runpy.run_path(str(HERE / "make-nx769j-gpu-addon.py"))
modules = runpy.run_path(str(HERE / "build-nx769j-storage-addon.py"))["modules"]
BASE = "0593507a30fddac246a06d437f1b8af42d57651c99c737c5e8a58380f6f341e1"
R43 = "0864d732ce639ab1a7438faf9e86e2ea71404ff8821f0345e595510c185028c2"
ADDON = "c1abba72ad9356fdeadbc34dd17b97d429decab68624b7d4777a271d06b31bd2"
TRUST = "224d1ac99e5de8e5b377199956778c852216e6ca6b7d562db0e4cbc389f9f4d3"
PREFIX = "/EFI/UniXNU/Payloads/kernel.macho."
BUNDLE = "addons/NativeAdrenoMetal.bundle/"
PLUGIN = BUNDLE + "NativeAdrenoMetal"
TURNIP = BUNDLE + "libvulkan_freedreno.dylib"
SEAL = BUNDLE + "_CodeSignature/CodeResources"
MANIFEST = "addons/NativeAdrenoMetal.manifest"
PUBLISH = "addons/NativeAdrenoMetal.publish"
BACKEND = b"AdrenoMetal+metal2vulkan+Turnip"
NAMER = "nx769j-namer-24A446/Info.plist"
NAMER_STOCK = "19f599345a35bfb2a941b6ef01efcc2241a6426e4f4e3a650fb1d8e64e0f3bef"
NAMER_TUNED = "ccb6045e93cabb3af556ff18947d16ca43c4af44eb4c3d704a846aa2e2047ec0"


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def tune_namer(stock):
    check(sha(stock) == NAMER_STOCK, "Expected stock 24A446 InterfaceNamer metadata")
    info = plistlib.loads(stock)
    info.update(WaitStackTimeout=8.0, WaitQuietTimeout=5.0)
    data = plistlib.dumps(info, fmt=plistlib.FMT_BINARY)
    check(sha(data) == NAMER_TUNED, "Unexpected InterfaceNamer encoding")
    return data


def entries(blob):
    check(24 <= len(blob) <= 64 << 20, "Invalid addon size")
    tag, count, reserved, size = struct.unpack_from("<8sIIQ", blob)
    check((tag, reserved, size) == (b"NGPUADD2", 0, len(blob)) and 0 < count <= 64,
          "Invalid addon header")
    files = {}
    pos = 24
    for _ in range(count):
        check(pos + 24 <= len(blob), "Truncated record")
        n, mode, raw, packed = struct.unpack_from("<IIQQ", blob, pos)
        pos += 24
        check(1 < n <= 160 and mode in (0o644, 0o755) and 0 < raw <= 64 << 20,
              "Invalid record size or mode")
        name = blob[pos:pos+n]
        pos += (n + 7) & ~7
        check(name.endswith(b"\0") and b"\0" not in name[:-1] and
              0 < packed <= len(blob) - pos, "Invalid addon record")
        path = name[:-1].decode("ascii")
        check(path not in files and not path.startswith("/") and ".." not in path and
              "\\" not in path, "Unexpected addon path")
        stream = zlib.decompressobj()
        data = stream.decompress(blob[pos:pos+packed], raw + 1)
        check(stream.eof and not stream.unused_data and len(data) == raw, "Invalid addon stream")
        pos += (packed + 7) & ~7
        files[path] = (mode, data)
    check(pos == len(blob), "Unexpected addon tail")
    return files


def update(old, plugin, turnip, seal):
    files = old.copy()
    files[PLUGIN] = (0o755, plugin)
    files[TURNIP] = (0o755, turnip)
    files[SEAL] = (0o644, seal)
    files[PUBLISH] = (0o644, BACKEND + b" iOS27\n")
    text = old[MANIFEST][1]
    check(text.count(b"backend " + BACKEND + b"\n") == 1, "Unexpected base renderer")
    return files


def renderer_trust(base, digests):
    hashes = sorted(set(bytes.fromhex(h) for h in digests))
    check(len(hashes) == 2 and all(len(h) == 20 for h in hashes), "Expected two distinct CDHashes")
    parts = modules(base)
    ident = uuid.uuid5(uuid.NAMESPACE_URL, "org.unixnu.nx769j.m2v:" + b"".join(hashes).hex())
    # The independent benchmark shares this module with the renderer pair.
    probe = bytes.fromhex("6ac0c1eb2e41391af3023759349db76b6bf07dc7")
    previous = [bytes.fromhex("5d69e66b7a754ca0be01cd89243bbd65c7ec9575"),
                bytes.fromhex("b0e6d8016d765c8cc0df01ce09c54d5d96cc0763")]
    attrs = bytes([2, 0, 0, 0])
    check(len(parts) == 4 and parts[2][24:] == b"".join(h + attrs for h in sorted([probe, *previous])),
          "Unexpected R45 renderer trust module")
    check(probe not in hashes, "Probe cannot be a renderer")
    parts[2] = (struct.pack("<I16sI", 2, ident.bytes, 3) +
                b"".join(h + attrs for h in sorted([probe, *hashes])))
    offsets = []
    pos = 4 + len(parts) * 4
    for part in parts:
        offsets.append(pos)
        pos += len(part)
    return struct.pack(f"<{len(parts)+1}I", len(parts), *offsets) + b"".join(parts)


def check_binary(data, kind):
    check(len(data) >= 32, "Short Mach-O")
    magic, cpu, subtype, filetype = struct.unpack_from("<4I", data)
    check((magic, cpu, subtype & 0xffffff, filetype) == (0xfeedfacf, 0x100000c, 2, kind),
          "Expected arm64e iOS Mach-O with matching file type")
    if kind == 8:
        check(all(marker in data for marker in (b"NativeAdrenoMetalDevice", b"nx769j-m2v:",
                                               b"libvulkan_freedreno.dylib")), "Wrong Metal frontend")
    else:
        check(b"vkGetInstanceProcAddr" in data, "Turnip Vulkan entry point missing")


def sign(args):
    base = (args.base / "gpuaddon").read_bytes()
    trust = (args.base / "owner-trust.bundle").read_bytes()
    check(sha(base) == ADDON and sha(trust) == TRUST, "Expected the R45 GPU and storage pair")
    old = entries(base)
    info = old[BUNDLE + "Info.plist"][1]
    check(plistlib.loads(info)["MetalPluginClassName"] == "NativeAdrenoMetalDevice", "Wrong class")
    out = args.out
    out.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        bundle = root / BUNDLE
        bundle.mkdir(parents=True)
        (bundle / "Info.plist").write_bytes(info)
        for name, src, kind in ((TURNIP, args.turnip, 6), (PLUGIN, args.plugin, 8)):
            check_binary(src.read_bytes(), kind)
            target = root / name
            shutil.copyfile(src, target)
            target.chmod(0o755)
            subprocess.run(["codesign", "--force", "--sign", "-", "--pagesize", "4096",
                            "--timestamp=none", str(bundle if kind == 8 else target)], check=True)
        files = update(old, *((root / name).read_bytes() for name in (PLUGIN, TURNIP, SEAL)))
        if args.interface_namer:
            files[NAMER] = (0o644, tune_namer(args.interface_namer.read_bytes()))
        records = [(name, mode, data) for name, (mode, data) in files.items()]
        body = b"".join(GPU["inline"](*item) for item in records)
        GPU["verify_packed_files"](body, records)
        ids = {name: GPU["cdhash"](root / name) for name in (PLUGIN, TURNIP)}
        addon = struct.pack("<8sIIQ", b"NGPUADD2", len(files), 0, len(body)+24) + body
        owner = renderer_trust(trust, ids.values())
        check(entries(addon) == files and len(modules(owner)) == 4, "Round trip failed")
        (out / "gpuaddon").write_bytes(addon)
        (out / "owner-trust.bundle").write_bytes(owner)
        record = {"gpu_addon_sha256": sha(addon), "trust_cache_sha256": sha(owner), "cdhash": ids,
                  "unsigned": {PLUGIN: sha(args.plugin.read_bytes()), TURNIP: sha(args.turnip.read_bytes())}}
        (out / "signed.json").write_text(json.dumps(record, indent=2) + "\n")
        return record


def verify_pair(base, trust, addon, owner, record):
    check(sha(base) == ADDON and sha(trust) == TRUST, "Wrong embedded control pair")
    check(sha(addon) == record["gpu_addon_sha256"] and sha(owner) == record["trust_cache_sha256"],
          "Signed build receipt mismatch")
    files = entries(addon)
    expected = update(entries(base), *(files[name][1] for name in (PLUGIN, TURNIP, SEAL)))
    if NAMER in files:
        check(sha(files[NAMER][1]) == NAMER_TUNED, "Wrong InterfaceNamer metadata")
        expected[NAMER] = (0o644, files[NAMER][1])
    check(files == expected, "Non-renderer addon content changed")
    check_binary(files[PLUGIN][1], 8)
    check_binary(files[TURNIP][1], 6)
    ids = record["cdhash"]
    check(set(ids) == {PLUGIN, TURNIP} and owner == renderer_trust(trust, ids.values()),
          "Wrong GPU trust module")


def paired_fd(directory, digest):
    fd = (directory / "normal.fd").read_bytes()
    loader = (directory / "DarwinBoot.efi").read_bytes()
    encoded = (directory / "encoded.bin").read_bytes()
    check(len(fd) == 3 << 20 and len(encoded) >= 13 and fd.find(encoded) == 69680,
          "Firmware lacks the expected compressed volume")
    volume = lzma.decompress(encoded, format=lzma.FORMAT_ALONE, memlimit=64 << 20)
    check(volume.count(loader) == 1 and loader.startswith(b"MZ") and
          "NX769J sparse kernel verified".encode("utf-16le") in loader and
          loader.count(bytes.fromhex(digest)) == 1, "DarwinBoot does not pin this kernel")
    return fd


def scanout_files(fs, kernel):
    wifi = runpy.run_path(str(HERE / "nx769j_wifi_payload.py"))
    raw = kernel.read_bytes()
    proof = json.loads(kernel.with_suffix(".json").read_text())
    check(proof["candidate_written"] and proof["candidate_sha256"] == sha(raw),
          "Kernel prelink receipt mismatch")
    for marker in (b"NX769J DPU direct slots=", b"NX769J DPU slices mask=",
                   b"NX769J backboardd SDR environment", b"NX769J DPU latch confirmed="):
        check(marker in raw, f"Missing kernel marker {marker!r}")
    sparse = wifi["pack"](raw)
    check(wifi["expand"](sparse) == raw, "Sparse kernel failed round trip")
    menu = "/EFI/UniXNU/unixnu.toml"
    text = fs.readbytes(menu)
    changes = {PREFIX.removesuffix("."): sparse}
    if b"dpu-scanout=" in text:
        check(sha(text) == "374e468cd446efd90ca0e6521601976769610523e01c75af921f8b9a5c7d3b57",
              "Unexpected R45 menu")
    else:
        check(text.count(b" nx769j-fb-timing=1") == 1, "Unexpected R43 menu arguments")
        changes[menu] = text.replace(b" nx769j-fb-timing=1", b" dpu-scanout=2")
    return changes


def presenter_menu(text, kernel, plugin, paired60=False):
    check(sha(text) == "374e468cd446efd90ca0e6521601976769610523e01c75af921f8b9a5c7d3b57",
          "Use the paired R45 scanout control menu")
    check(b"NX769J GC worker ready" in kernel and b"NX769J FLOW end=" in kernel and
          b"NX769J TOUCH latency" in kernel and b"NX769J M2VPRESENT" in plugin,
          "Missing GPU conversion producer, consumer or timing markers")
    changed = text.replace(b" dpu-scanout=2", b" dpu-scanout=2 fb-gpu=1")
    if paired60:
        check(text.count(b" vsync=120") == 1 and b"NX769J DPU cadence target=60" in kernel,
              "Missing the measured command-mode cadence path")
        changed = changed.replace(b" vsync=120", b" vsync=60")
    check(changed.count(b" fb-gpu=1") == 1 and len(changed.split(b'args = "')[1].split(b'"')[0]) <= 1000,
          "Invalid GPU conversion arguments")
    return changed


def image(args):
    from pyfatfs.PyFatFS import PyFatFS
    boot = runpy.run_path(str(HERE / "repack-nx769j-boot-adt.py"))
    kernel = getattr(args, "kernel", None)
    renderer = getattr(args, "signed", None)
    check(bool(kernel) == bool(getattr(args, "loader", None)), "Supply both kernel and loader")
    check(sha(args.source.read_bytes()) == (BASE if renderer else R43), "Unexpected control image")
    digest = sha(kernel.read_bytes()) if kernel else None
    firmware = paired_fd(args.loader, digest) if kernel else None

    def edit(bundle, work):
        offset = boot["FAT_OFFSET"]
        path = work / "payload.fat"
        path.write_bytes(bundle[offset:])
        with PyFatFS(str(path), read_only=True) as fs:
            changes = {}
            details = {"control": "R45" if renderer else "R43"}
            if renderer:
                record = json.loads((args.signed / "signed.json").read_text())
                addon = (args.signed / "gpuaddon").read_bytes()
                owner = (args.signed / "owner-trust.bundle").read_bytes()
                verify_pair(fs.readbytes(PREFIX + "gpuaddon"), fs.readbytes(PREFIX + "trustcache"),
                            addon, owner, record)
                changes = {PREFIX + "gpuaddon": addon, PREFIX + "trustcache": owner}
                details["signed"] = record
            if kernel:
                changes.update(scanout_files(fs, kernel))
                check(sha(kernel.read_bytes()) == digest, "Kernel changed during repack")
                if renderer:
                    check((bytes.fromhex(NAMER_TUNED) in kernel.read_bytes()) == (NAMER in entries(addon)),
                          "The kernel and InterfaceNamer metadata must match")
                details["kernel_sha256"] = digest
            if getattr(args, "gpu_convert", False):
                check(kernel and renderer, "GPU conversion needs matched kernel and plugin")
                menu = "/EFI/UniXNU/unixnu.toml"
                changes[menu] = presenter_menu(fs.readbytes(menu), kernel.read_bytes(), entries(addon)[PLUGIN][1],
                                               args.paired60)
            wanted = {p: sha(fs.readbytes(p)) for p in fs.walk.files()}
            cluster = fs.fs.bytes_per_cluster
            bpb = fs.fs.bpb_header
            clusters = (bpb["BPB_TotSec32"] - fs.fs.first_data_sector) // bpb["BPB_SecPerClus"]
            available = fs.fs.fat[2:clusters + 2].count(0)
            for p, blob in changes.items():
                available += (fs.getsize(p) + cluster - 1) // cluster
                available -= (len(blob) + cluster - 1) // cluster
            check(available >= 0, f"Payload exceeds FAT capacity by {-available * cluster} bytes")
        with PyFatFS(str(path)) as fs:
            for p, blob in changes.items():
                fs.remove(p)
                fs.writebytes(p, blob)
                wanted[p] = sha(blob)
        with PyFatFS(str(path), read_only=True) as fs:
            check(wanted == {p: sha(fs.readbytes(p)) for p in fs.walk.files()}, "FAT readback failed")
        return bundle[:offset] + path.read_bytes(), {
            "changed_files": sorted(changes), **details, "members": wanted}

    return boot["repack"](args.source, args.output, args.avbtool, args.report, edit, firmware=firmware)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(required=True)
    for name, func, flags in (("sign", sign, ("base", "plugin", "turnip", "out")),
                              ("scanout", image, ("source", "kernel", "loader", "output", "avbtool", "report")),
                              ("image", image, ("source", "signed", "output", "avbtool", "report"))):
        cmd = commands.add_parser(name)
        cmd.set_defaults(func=func)
        if name == "sign":
            cmd.add_argument("--interface-namer", type=Path)
        if name == "image":
            cmd.add_argument("--gpu-convert", action="store_true")
            cmd.add_argument("--paired60", action="store_true")
            cmd.add_argument("--kernel", type=Path)
            cmd.add_argument("--loader", type=Path)
        for flag in flags:
            cmd.add_argument("--" + flag, required=True, type=Path)
    args = parser.parse_args()
    if getattr(args, "paired60", False) and not args.gpu_convert:
        parser.error("--paired60 requires --gpu-convert")
    print(json.dumps(args.func(args), indent=2))


if __name__ == "__main__":
    main()
