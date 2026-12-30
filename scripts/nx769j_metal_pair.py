#!/usr/bin/env python3
"""Pair a locally signed NativeMetal V2 plugin with the immutable 24A446 R245 carrier.

The existing builder must finish codesign --verify --strict before this step.
This host-side integrity check neither signs binaries nor changes kernel policy.
"""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import stat
import struct
import uuid
import zlib


HERE = Path(__file__).resolve().parent
INLINE = runpy.run_path(str(HERE / "make-nx769j-gpu-addon.py"))["inline"]
BASE_ADDON = "6afc595ac12d0431b587cfe29843fddf00ec348c5b9c9f531533b1d388667cf6"
BASE_TRUST = "c369ae600db725edb35d65186ca77b1f6f038b5b24e11bf501ecef3b07a7b631"
BASE_MANIFEST = "b0a38a69c97b552e44a1dd7f67233346d05388bd9e718a64a776add5fdb5df83"
PLUGIN = "NativeAdrenoMetal.bundle/NativeAdrenoMetal"
INFO = "NativeAdrenoMetal.bundle/Info.plist"
SEAL = "NativeAdrenoMetal.bundle/_CodeSignature/CodeResources"
FILES = (PLUGIN, INFO, SEAL, "nm-gpubench", "vktest")
ADDON_PATH = "addons/" + PLUGIN
OFFSETS = (20, 91748, 94892, 94964, 95012)


def require(ok, msg):
    if not ok:
        raise ValueError(msg)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def read_file(root, name, limit=64 << 20):
    path = root
    for part in Path(name).parts:
        path = path / part
        require(not path.is_symlink(), f"Unexpected symlink in {name}")
    st = path.stat()
    require(stat.S_ISREG(st.st_mode) and 0 < st.st_size <= limit, f"Unexpected input size or type for {name}")
    data = path.read_bytes()
    require(len(data) == st.st_size, f"Input changed while reading {name}")
    return data


def unique_object(pairs):
    values = dict(pairs)
    require(len(values) == len(pairs), "Duplicate manifest key")
    return values


def decode_addon(raw):
    require(len(raw) >= 24 and struct.unpack_from("<8sIIQ", raw) == (b"NGPUADD2", 17, 0, len(raw)),
            "Unexpected R245 addon header")
    entries = {}
    pos = 24
    for _ in range(17):
        start = pos
        require(pos + 24 <= len(raw), "Short addon record")
        n, mode, size, packed = struct.unpack_from("<IIQQ", raw, pos)
        pos += 24
        require(2 <= n <= 160 and size <= 64 << 20 and mode in (0o644, 0o755), "Invalid addon fields")
        name = raw[pos:pos+n]
        pos += (n + 7) & ~7
        require(name.endswith(b"\0") and b"\0" not in name[:-1] and
                not any(raw[start+24+n:pos]), "Bad addon path or padding")
        path = name[:-1].decode("ascii")
        require(path not in entries and all(p not in ("", ".", "..") for p in path.split("/")),
                "Duplicate or invalid addon name")
        end = pos + packed
        next_pos = pos + ((packed + 7) & ~7)
        require(packed and next_pos <= len(raw) and not any(raw[end:next_pos]), "Bad addon extent")
        inflater = zlib.decompressobj()
        data = inflater.decompress(raw[pos:end], size + 1)
        require(inflater.eof and not inflater.unused_data and len(data) == size, "Invalid compressed member")
        entries[path] = (mode, data, raw[start:next_pos])
        pos = next_pos
    require(pos == len(raw), "Trailing addon bytes")
    return entries


def macho(data, plugin):
    """Accept the exact R245 thin arm64e platform and signing layout."""
    require(len(data) >= 32, "Short Mach-O")
    magic, cpu, subtype, kind, count, size = struct.unpack_from("<6I", data)
    require((magic, cpu, subtype, kind) == (0xfeedfacf, 0x100000c, 0x80000002, 8 if plugin else 2),
            "Expected a thin arm64e iOS bundle or probe")
    end = 32 + size
    require(0 < count <= 256 and end <= len(data), "Mach-O command table")
    pos = 32
    sig = text = platform = None
    deps = []
    for _ in range(count):
        require(pos + 8 <= end, "Truncated Mach-O command")
        cmd, n = struct.unpack_from("<II", data, pos)
        require(n >= 8 and n % 8 == 0 and pos + n <= end, "Bad Mach-O command length")
        if cmd == 29:
            require(sig is None and n == 16, "Invalid code signature command")
            sig = struct.unpack_from("<II", data, pos + 8)
        elif cmd == 50:
            require(platform is None and n >= 24, "Invalid build version command")
            platform = struct.unpack_from("<III", data, pos + 8)
        elif cmd == 25:
            require(n >= 72, "Invalid segment command")
            if data[pos+8:pos+24] == b"__TEXT".ljust(16, b"\0"):
                require(text is None, "Duplicate text segment")
                text = struct.unpack_from("<QQ", data, pos + 40)
        elif cmd in (12, 0x80000018, 0x8000001c, 0x8000001f, 0x20, 0x80000023):
            deps.append(data[pos:pos+n])
        pos += n
    require(pos == end and platform == (2, 0x1a0500, 0x1a0500), "Expected iPhoneOS 26.5")
    require(sig and sig[0] >= end and sum(sig) == len(data) and sig[1] >= 12, "Invalid signature extent")
    require(text and text[0] == 0 and end <= text[1] <= sig[0], "Invalid executable segment")
    return sig[0], text[1], deps


def signature(data, plugin, external):
    offset, text_size, deps = macho(data, plugin)
    superblob = data[offset:]
    magic, total, count = struct.unpack_from(">III", superblob)
    slots = (0, 2, 65536) if plugin else (0, 2, 5, 7, 65536)
    require(magic == 0xfade0cc0 and count == len(slots) and 12 + 8*count <= total <= len(superblob)
            and not any(superblob[total:]), "Invalid embedded signature")
    blobs = {}
    pos = 12 + 8*count
    for i, expected in enumerate(slots):
        slot, start = struct.unpack_from(">II", superblob, 12 + i*8)
        require(slot == expected and start == pos and pos + 8 <= total, "Unexpected signature slot")
        length = struct.unpack_from(">I", superblob, pos + 4)[0]
        require(8 <= length <= total - pos, "Invalid signature blob")
        blobs[slot] = superblob[pos:pos+length]
        pos += length
    require(pos == total and blobs.pop(65536) == struct.pack(">II", 0xfade0b01, 8),
            "Expected the original ad hoc signing format")
    cd = blobs.pop(0)
    require(len(cd) >= 88, "Short CodeDirectory")
    magic, length, ver, flags, hashes, ident, special, pages, limit = struct.unpack_from(">9I", cd)
    require((magic, length, ver, flags, ident, special, limit) ==
            (0xfade0c02, len(cd), 0x20400, 2, 88, 3 if plugin else 7, offset), "CodeDirectory layout")
    require(cd[36:40] == bytes([32, 2, 0, 12]) and not any(cd[40:64]) and
            struct.unpack_from(">QQQ", cd, 64) == (0, text_size, 0 if plugin else 1),
            "Expected SHA-256, 4096-byte code pages and matching executable rights")
    require(pages == (limit + 4095)//4096 and hashes + pages*32 == length and
            hashes > ident + special*32, "CodeDirectory page count")
    identifier = cd[ident:hashes-special*32]
    require(identifier.endswith(b"\0") and b"\0" not in identifier[:-1], "Invalid signing identifier")
    if plugin:
        require(identifier == b"com.unixnu.nx769j.NativeAdrenoMetal\0", "Plugin signing identity")
    else:
        require(identifier.startswith(b"nm-gpubench-"), "Probe signing identity")
    for i in range(1, special+1):
        body = blobs.get(i, external.get(i))
        digest = hashlib.sha256(body).digest() if body is not None else bytes(32)
        require(cd[hashes-32*i:hashes-32*(i-1)] == digest, f"CodeDirectory special slot {i}")
    for i in range(pages):
        digest = hashlib.sha256(data[4096*i:min(4096*(i+1), limit)]).digest()
        require(cd[hashes+32*i:hashes+32*(i+1)] == digest, f"CodeDirectory page {i}")
    return sha(cd)[:40], pages, (deps, blobs)


def validate(files, manifest):
    outputs = manifest["outputs"]
    require(set(outputs) == {"signed/" + name for name in FILES}, "Signed output inventory")
    require(files["nm-gpubench"] == files["vktest"], "Probe and vktest must be identical")
    evidence = {}
    for name in FILES:
        data = files[name]
        expected = {"bytes": len(data), "sha256": sha(data)}
        if name in (PLUGIN, "nm-gpubench", "vktest"):
            external = {1: files[INFO], 3: files[SEAL]} if name == PLUGIN else {}
            cdhash, pages, rights = signature(data, name == PLUGIN, external)
            expected["cdhash"] = cdhash
            evidence[name] = (cdhash, pages, rights)
        require(expected == outputs["signed/" + name], f"Manifest mismatch for {name}")
    plugin = files[PLUGIN]
    for symbols in manifest["hardware_backend"].values():
        require(all(x.encode("ascii") + b"\0" in plugin for x in symbols), "Missing NativeMetal ABI")
    shader = manifest["scanout_shader"]["metallib_sha256"]
    pos = plugin.find(b"MTLB")
    while 0 <= pos <= len(plugin) - 24:
        size = struct.unpack_from("<Q", plugin, pos + 16)[0]
        if 24 <= size <= len(plugin)-pos and sha(plugin[pos:pos+size]) == shader:
            break
        pos = plugin.find(b"MTLB", pos+4)
    require(0 <= pos <= len(plugin)-24, "Missing pinned scanout shader")
    return evidence


def gpu_module(plugin_cd, probe_cd):
    keys = sorted((plugin_cd, probe_cd))
    require(keys[0] != keys[1], "Duplicate GPU CDHash")
    ident = uuid.uuid5(uuid.NAMESPACE_URL, "org.unixnu.nx769j.gpu:" + "".join(keys)).bytes
    return struct.pack("<I16sI", 2, ident, 2) + b"".join(bytes.fromhex(k) + b"\2\0\0\0" for k in keys)


def assemble(base, build):
    """Read one immutable R245 input and one signed build. Return the two members and audit."""
    base, build = Path(base), Path(build)
    raw = read_file(base, "gpuaddon")
    trust = read_file(base, "trustcache")
    old_json = read_file(base, "mac-build/build/manifest.json", 1 << 20)
    require((sha(raw), sha(trust), sha(old_json)) == (BASE_ADDON, BASE_TRUST, BASE_MANIFEST),
            "R245 originals do not match")
    entries = decode_addon(raw)
    prior = json.loads(old_json, object_pairs_hook=unique_object)
    old_files = {k: entries["addons/" + k][1] for k in (PLUGIN, INFO, SEAL)}
    old_files["nm-gpubench"] = old_files["vktest"] = entries["bin/vktest"][1]
    old = validate(old_files, prior)
    candidate_json = read_file(build, "manifest.json", 1 << 20)
    candidate = json.loads(candidate_json, object_pairs_hook=unique_object)
    require(isinstance(candidate, dict) and candidate.keys() == prior.keys(), "Bad build manifest")
    for key in ("pins", "hardware_backend", "scanout_shader", "sdk"):
        require(candidate[key] == prior[key], f"Changed NativeMetal {key}")
    pac = candidate["pac_boundary"]
    require(isinstance(pac, dict) and pac.keys() == prior["pac_boundary"].keys() and
            all(pac[k] == prior["pac_boundary"][k] for k in ("archive", "rewriter_sha256")) and
            Path(pac["link_map"]).name == "NativeAdrenoMetal.map", "PAC build mismatch")
    files = {k: read_file(build, "signed/" + k) for k in FILES}
    require(all(files[k] == old_files[k] for k in (INFO, SEAL)), "Changed bundle metadata or resources")
    new = validate(files, candidate)
    require(all(new[k][2] == old[k][2] for k in new), "Changed dependencies, requirements or entitlements")

    mode, old_binary, record = entries[ADDON_PATH]
    if files[PLUGIN] != old_binary:
        record = INLINE(ADDON_PATH, mode, files[PLUGIN])
    body = b"".join(record if path == ADDON_PATH else entry[2] for path, entry in entries.items())
    addon = raw[:16] + struct.pack("<Q", 24 + len(body)) + body
    packed = decode_addon(addon)
    require(list(packed) == list(entries) and packed[ADDON_PATH][:2] == (mode, files[PLUGIN]) and
            all(packed[k] == entries[k] for k in entries if k != ADDON_PATH), "Addon round-trip failed")

    start, end = OFFSETS[2:4]
    require(len(trust) == OFFSETS[-1] and struct.unpack_from("<5I", trust) == (4, *OFFSETS[:-1])
            and trust[start:end] == gpu_module(old[PLUGIN][0], old["vktest"][0]), "R245 cache layout")
    cd = new[PLUGIN][0]
    require(bytes.fromhex(cd) not in trust[:start] + trust[end:], "Plugin already in another module")
    cache = trust[:start] + gpu_module(cd, old["vktest"][0]) + trust[end:]
    report = dict(build="24A446", backend="NativeMetalV2", architecture="arm64e",
                  base_gpuaddon_sha256=BASE_ADDON, base_trustcache_sha256=BASE_TRUST,
                  base_manifest_sha256=BASE_MANIFEST, build_manifest_sha256=sha(candidate_json),
                  gpuaddon_sha256=sha(addon), trustcache_sha256=sha(cache),
                  plugin_sha256=sha(files[PLUGIN]), plugin_cdhash=cd, plugin_pages=new[PLUGIN][1],
                  vktest_sha256=sha(old_files["vktest"]), vktest_cdhash=old["vktest"][0],
                  build_vktest_changed=files["vktest"] != old_files["vktest"],
                  build_vktest_sha256=sha(files["vktest"]), build_vktest_cdhash=new["vktest"][0],
                  plugin_changed=files[PLUGIN] != old_binary, entries=len(packed),
                  gpuaddon_bytes=len(addon), trustcache_bytes=len(cache), hardware_tested=False)
    return addon, cache, report


def verify_pair(base, build, out):
    addon, cache, report = assemble(base, build)
    out = Path(out)
    require(read_file(out, "gpuaddon") == addon and read_file(out, "trustcache") == cache and
            json.loads(read_file(out, "pair.json", 1 << 20), object_pairs_hook=unique_object) == report,
            "Pair differs from verified inputs")
    return report


def create_pair(base, build, out):
    out = Path(out)
    require(not out.exists() and not out.is_symlink(), "Expected a fresh output directory")
    require(not any(out.resolve().is_relative_to(Path(p).resolve()) for p in (base, build)),
            "Keep the output separate from both inputs")
    addon, cache, report = assemble(base, build)
    out.mkdir(exist_ok=False)
    for name, data in (("gpuaddon", addon), ("trustcache", cache),
                       ("pair.json", (json.dumps(report, indent=2) + "\n").encode())):
        with (out / name).open("xb") as stream:
            stream.write(data)
        require(read_file(out, name) == data, f"Readback failed for {name}")
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("base", "build", "out"):
        parser.add_argument("--" + name, type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    try:
        action = verify_pair if args.verify_only else create_pair
        print(json.dumps(action(args.base, args.build, args.out), indent=2))
    except (ValueError, OSError, KeyError, TypeError, zlib.error) as exc:
        parser.error(str(exc))
