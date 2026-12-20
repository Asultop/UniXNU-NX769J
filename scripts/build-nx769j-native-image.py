#!/usr/bin/env python3
"""Install a signed NativeMetal V2 build in the verified R54 boot envelope."""
from pathlib import Path
import argparse
import hashlib
import json
import lzma
import os
import plistlib
import runpy
import struct
import subprocess
import sys
import tempfile
import uuid
import zlib

HERE = Path(__file__).resolve().parent
inline = runpy.run_path(str(HERE / "make-nx769j-gpu-addon.py"))["inline"]
modules = runpy.run_path(str(HERE / "build-nx769j-storage-addon.py"))["modules"]
audit = runpy.run_path(str(HERE / "nx769j-metal-addon-manifest.py"))
R54 = "d535f9c9200e9421fd54bdd55c0c0adfc4221ee3b1a3489ad3d72498c2d50b6b"
BASE_ADDON = "b9bcab2677536bb9cb5c370eb1f781739c1603a7de5b0dc457dfea7981de5b75"
BASE_TRUST = "e823e7deb21df1bb248d12120b2b8871fe818cf4b24ff9f2bfc2e35e40fc4503"
R54_KERNEL = "c431c1f49f5484bb22e41c0cfc5583c2ffaae2783bc63d5bc8a814ca9bc9eb72"
PREFIX = "/EFI/UniXNU/Payloads/kernel.macho."
BUNDLE = "addons/NativeAdrenoMetal.bundle/"
PLUGIN = BUNDLE + "NativeAdrenoMetal"
SEAL = BUNDLE + "_CodeSignature/CodeResources"
MANIFEST = "addons/NativeAdrenoMetal.manifest"
PUBLISH = "addons/NativeAdrenoMetal.publish"
# The hash-pinned R54 envelope has one obsolete driver. Remove it before
# packing and require a native-only result in the addon audit.
R54_DRIVER = BUNDLE + "libvulkan_freedreno.dylib"
INFO = BUNDLE + "Info.plist"
PROBE = "bin/vktest"
REPLACEMENTS = {PLUGIN: "NativeAdrenoMetal.bundle/NativeAdrenoMetal",
                INFO: "NativeAdrenoMetal.bundle/Info.plist",
                SEAL: "NativeAdrenoMetal.bundle/_CodeSignature/CodeResources",
                PROBE: "vktest"}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def sha(data):
    return hashlib.sha256(data).hexdigest()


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


def replace_gpu_module(original, ids):
    check(sha(original) == BASE_TRUST, "Not the R54 trust bundle")
    parts = modules(original)
    hashes = sorted(bytes.fromhex(h) for h in ids)
    check(len(parts) == 4 and len(parts[2]) == 96 and len(hashes) == 2 and
          hashes[0] != hashes[1] and all(len(h) == 20 for h in hashes), "Invalid renderer identity")
    ident = uuid.uuid5(uuid.NAMESPACE_URL, "org.unixnu.nx769j.native:" + b"".join(hashes).hex())
    parts[2] = struct.pack("<I16sI", 2, ident.bytes, 2) + b"".join(h + bytes((2, 0, 0, 0)) for h in hashes)
    offsets = []
    cursor = 4 + len(parts) * 4
    for part in parts:
        offsets.append(cursor)
        cursor += len(part)
    result = struct.pack("<5I", 4, *offsets) + b"".join(parts)
    check(modules(result) == parts, "Trust module readback failed")
    return result


def signed_inputs(build):
    receipt = json.loads((build / "manifest.json").read_bytes())
    pins = json.loads((HERE / "data/nx769j-nativemetal.json").read_bytes())
    check(receipt["pins"] == pins and receipt["hardware_backend"] and receipt["pac_boundary"],
          "Missing native backend or arm64e audit")
    check(len(bytes.fromhex(receipt["scanout_shader"]["metallib_sha256"])) == 32, "No scanout AIR receipt")
    files, ids = {}, []
    for name, local in REPLACEMENTS.items():
        record = receipt["outputs"]["signed/" + local]
        body = (build / "signed" / local).read_bytes()
        check(sha(body) == record["sha256"] and len(body) == record["bytes"], "Changed signed file " + name)
        if name in (PLUGIN, PROBE):
            magic, arch, subtype, kind = struct.unpack_from("<4I", body)
            check((magic, arch, subtype & 0xffffff, kind) ==
                  (0xfeedfacf, 0x100000c, 2, 8 if name == PLUGIN else 2), "Wrong Mach-O " + name)
            ids.append(record["cdhash"])
        files[name] = (0o755 if name in (PLUGIN, PROBE) else 0o644, body)
    check(b"NX769J NATIVEPRESENT ready" in files[PLUGIN][1], "Missing native presentation worker")
    check(plistlib.loads(files[INFO][1])["NSPrincipalClass"] == "NativeAdrenoMetalDevice",
          "Missing system Metal factory")
    return files, ids


def sheng_plugin(core, build, files):
    """Use the same flat iOS addon entry point as sheng's pack27-gpu.sh."""
    tool = core.resolve() / "scripts/make-gpu-addon.py"
    check(tool.is_file(), "Missing UniXNU addon builder")
    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "native.bin"
        subprocess.run([sys.executable, str(tool), "--publish", "--no-daemon", str(path)],
                       env=dict(os.environ, ADRENO_PLUGIN_DIR=str((build / "signed").resolve())),
                       check=True, stdout=subprocess.DEVNULL)
        result = entries(path.read_bytes())
    expected = {name: value for name, value in files.items() if name != PROBE}
    expected[PUBLISH] = (0o644, b"1\n")
    check(result == expected, "Unexpected native plugin layout or signature")
    return result


def replace_addon(original, files, plugin=None):
    check(sha(original) == BASE_ADDON and set(files) == set(REPLACEMENTS), "Wrong R54 or native inputs")
    members = entries(original)
    del members[R54_DRIVER]
    if plugin is None:
        members.update(files)
        members[PUBLISH] = (0o644, b"NativeMetalV2 iOS27\n")
    else:
        members.update(plugin)
        members[PROBE] = files[PROBE]
    manifest = members[MANIFEST][1]
    fields = manifest.splitlines(keepends=True)
    backend, = [row for row in fields if row.startswith(b"backend ")]
    members[MANIFEST] = (0o644, manifest.replace(backend, b"backend NativeMetalV2\n", 1))
    raw = b"".join(inline(name, mode, data) for name, (mode, data) in members.items())
    addon = struct.pack("<8sIIQ", b"NGPUADD2", len(members), 0, 24+len(raw)) + raw
    check(entries(addon) == members, "Addon readback failed")
    failed = [key for key, ok, _ in audit["judge"](*audit["parse"](addon), require_compositor=True) if not ok]
    check(not failed, f"Native addon validation failed {failed}")
    return addon


def add_boot_tokens(menu, tokens):
    """Append unique, conflict-free diagnostics within the menu argument limit."""
    lines = [line for line in menu.splitlines() if b'args = "' in line]
    check(len(lines) == 1 and lines[0].startswith(b'args = "') and lines[0].endswith(b'"'),
          "Diagnostic argument line")
    line = lines[0]
    additions = []
    for token in tokens:
        if token in line:
            continue
        key = token.lstrip().split(b'=', 1)[0] + b'='
        check(key not in line, f"Conflicting diagnostic token {key.decode()}")
        additions.append(token)
    if not additions:
        return menu
    replaced = line[:-1] + b''.join(additions) + b'"'
    check(len(replaced[8:-1]) < 1000, "Panel argument capacity")
    return menu.replace(line, replaced, 1)


def add_diagnostic_tokens(menu, kernel):
    """Add the lazy screenshot command, compacting a redundant EDL token."""
    diagnostics = []
    if b"nx769j-quiet" in kernel and b" nx769j-shot=1" not in menu:
        # panic-edl already enables the EDL request path in Nx769jCdc.c.
        if (b" nx769j-edl-request=1" in menu and b" nx769j-panic-edl=1" in menu):
            menu = menu.replace(b" nx769j-edl-request=1", b"", 1)
            check(b" nx769j-edl-request=1" not in menu and b" nx769j-panic-edl=1" in menu,
                  "EDL token compaction")
        diagnostics.append(b" nx769j-shot=1")
    return add_boot_tokens(menu, diagnostics)


def panel_menu(menu, hz, kernel):
    """Request a paired mode only on a kernel that verifies both windows."""
    check(hz in (60, 120), "Unsupported paired panel target")
    token = b" vsync=60 "
    check(menu.count(token) == 1 and menu.count(b" vsync=") == 1, "Unexpected base vsync")
    if hz == 60:
        return menu
    check(kernel and b"NX769J PANEL paired target=120 result=%s" in kernel,
          "Missing paired 120 Hz kernel")
    changed = menu.replace(token, b" vsync=120 ")
    lines = [line for line in changed.splitlines() if b" vsync=120 " in line]
    check(len(lines) == 1 and lines[0].startswith(b'args = "') and lines[0].endswith(b'"')
          and len(lines[0][8:-1]) < 1000, "Panel argument capacity")
    return add_diagnostic_tokens(changed, kernel)


def image(args):
    from pyfatfs.PyFatFS import PyFatFS
    boot = runpy.run_path(str(HERE / "repack-nx769j-boot-adt.py"))
    check(sha(args.source.read_bytes()) == R54, "Use the verified R54 boot image")
    files, ids = signed_inputs(args.build)
    core = getattr(args, "core", None)
    plugin = sheng_plugin(core, args.build, files) if core else None
    direct = b"NX769J NATIVEPRESENT frames=%u seq=%llu slot=%u" in files[PLUGIN][1]
    check(not direct or args.kernel, "Direct scanout needs the matching kernel")
    firmware = None
    panel_hz = getattr(args, "panel_hz", 60)
    binary = None
    kernel_digest = R54_KERNEL
    if args.kernel:
        check(args.watchdog_loader, "Use the matching loader for a replacement kernel")
        binary = args.kernel.read_bytes()
        check(direct == (b"NX769J DIRECT n=" in binary), "Display lease ABI mismatch")
        if direct:
            check(b"NX769J GPU splash import" in binary and b"coh NC dirty=" in binary,
                  "Incomplete R64 GPU memory policy")
        if b"stamp_kind=" in files[PLUGIN][1]:
            check(all(x in binary for x in (b"NX769J WAKE n=", b"CP timing enabled=",
                                            b"NX769J OWNED phase=", b"NX769J TL l n=")),
                  "Missing R71 fence, timing or BO support")
            check(all(x in files[PLUGIN][1] for x in (b"nm_v2_batch_mark_nx_scanout",
                                                      b"nm_air_cache_prewarm")),
                  "Incomplete R71 graphics plugin")
        check(all(x in binary for x in (b"NX769J GC worker ready", b"NX769J InterfaceNamer stage=",
                                        b"NX769J WD kernel beat=", b"NX769J ACCESS n=")),
              "Missing R54 display, network or watchdog components")
        kernel_digest = sha(binary)
    if args.watchdog_loader:
        firmware = paired_fd(args.watchdog_loader, kernel_digest)
        loader = (args.watchdog_loader / "DarwinBoot.efi").read_bytes()
        if b"stamp_kind=" in files[PLUGIN][1]:
            check(b"left360" in loader and b"right360" in loader, "Missing R71 gesture pair")
        check(all(marker in loader for marker in (b"NX769J WD RESET ", b"NX769J WD CPU1 seen=")),
              "Missing CPU1 expiry and sampling diagnostics")

    def edit(bundle, work):
        offset = boot["FAT_OFFSET"]
        fat = work / "payload.fat"
        fat.write_bytes(bundle[offset:])
        prefix = PREFIX
        with PyFatFS(str(fat), read_only=True) as fs:
            original = {p: sha(fs.readbytes(p)) for p in fs.walk.files()}
            addon = replace_addon(fs.readbytes(prefix+"gpuaddon"), files, plugin)
            trust = replace_gpu_module(fs.readbytes(prefix+"trustcache"), ids)
            menu = fs.readbytes("/EFI/UniXNU/unixnu.toml")
            for token in (b" fb-gpu=1", b" dpu-scanout=2", b" vsync=60",
                          b" armcpu-diagnostics=1", b" nx769j-kick=1", b" nx769j-epss=1"):
                check(menu.count(token) == 1, "Missing R54 scanout option")
            changes = {prefix+"gpuaddon": addon, prefix+"trustcache": trust}
            requested = panel_menu(menu, panel_hz, binary)
            if requested != menu:
                changes["/EFI/UniXNU/unixnu.toml"] = requested
            if args.kernel:
                proof = json.loads(args.kernel.with_suffix(".json").read_bytes())
                check(proof["candidate_written"] and proof["mapping_complete"] and
                      not proof["missing"] and not proof["stubbed"] and proof["candidate_sha256"] == kernel_digest,
                      "Kernel does not match strict prelink proof")
                wifi = runpy.run_path(str(HERE / "nx769j_wifi_payload.py"))
                sparse = wifi["pack"](binary)
                check(wifi["expand"](sparse) == binary, "Sparse kernel readback failed")
                changes[prefix.rstrip(".")] = sparse
        with PyFatFS(str(fat)) as fs:
            for name, data in changes.items():
                fs.remove(name)
                fs.writebytes(name, data)
        with PyFatFS(str(fat), read_only=True) as fs:
            after = {p: sha(fs.readbytes(p)) for p in fs.walk.files()}
        check(after == {**original, **{p: sha(data) for p, data in changes.items()}}, "FAT member mismatch")
        return bundle[:offset] + fat.read_bytes(), dict(control="R54", backend="NativeMetalV2",
              changed_files=sorted(changes), members=after, cdhash=ids, kernel_sha256=kernel_digest,
              requested_panel_hz=panel_hz,
              native_packer_sha256=sha((core / "scripts/make-gpu-addon.py").read_bytes()) if core else None)
    return boot["repack"](args.source, args.output, args.avbtool, args.report, edit, firmware=firmware)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--panel-hz", type=int, choices=(60, 120), default=60)
    parser.add_argument("--core", type=Path, default=os.environ.get("UNIXNU_ROOT"),
                        help="UniXNU checkout for the native --publish --no-daemon addon")
    parser.add_argument("--watchdog-loader", type=Path, help="kernel-pinned FD with CPU1 reset reports")
    parser.add_argument("--kernel", type=Path, help="strictly linked 24A446 image and sibling JSON report")
    for flag in ("source", "build", "output", "avbtool", "report"):
        parser.add_argument("--" + flag, type=Path, required=True)
    print(json.dumps(image(parser.parse_args()), indent=2))
