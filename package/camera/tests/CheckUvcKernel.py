"""Replay a 24A446 native link and request strict UVC prelink in a private workspace."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shlex
import struct
import subprocess
import sys
import tempfile
import tomllib

sys.dont_write_bytecode = True
from BindUvcArchive import HOST, OUT
from CheckUvcLayout import KC_HASH, ROOT, WORK, digest, require


def check_branches(report, bindings):
    expected = {name: int(addr, 16) for name, addr in bindings["targets"].items()
                if name not in bindings["class_data"]}
    actual = [item for item in report["native_original_branches"] if item["symbol"] in expected]
    require(len(actual) == len(expected) == 215 and
            {item["symbol"]: int(item["target"], 16) for item in actual if item["owner"] == HOST} == expected,
            "Missing or misdirected UVC branch")


def check_native(tree, baseline, native, bindings):
    # Do not cache kc_image under the name used by the private prelink kit.
    Image = runpy.run_path(str(tree / "kits/XnuPrelink/kc_image.py"))["Image"]

    def descriptors(image, segment):
        section, = [s for s in image.sections if s["name"] == "__assert" and s["segment"] == segment]
        header, = [s for s in image.segments if s["name"] == segment]
        require(struct.unpack_from("<i", image.data, header["command_offset"] + 60)[0] == 1,
                "Assertion segment is not read-only")
        start = section["va"]
        raw = bytearray(image.read(start, section["size"]))
        refs = {}
        for site, (target, *auth) in image.fixups().items():
            if start <= site < start + len(raw):
                offset = site - start
                require(offset + 8 <= len(raw) and image.section(target)["name"] == "__cstring",
                        "Unexpected assertion pointer")
                at = image.offset(target)
                refs[offset] = (image.data[at:image.data.index(b"\0", at)], auth)
                raw[offset:offset + 8] = bytes(8)
        return raw, refs

    current = Image(native.read_bytes())
    raw, refs = descriptors(current, "__TEXT")
    require(refs and (raw, refs) == descriptors(Image(baseline.read_bytes()), "__DATA_CONST"),
            "Changed assertion descriptors or strings")
    absolute = current.absolute_symbols()
    for symbol in bindings["class_data"]:
        require(absolute.get(symbol) == int(bindings["targets"][symbol], 16), f"Changed class address {symbol}")
    return {"assert_bytes": len(raw), "assert_fixups": len(refs), "class_addresses": len(bindings["class_data"])}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, type=Path)
    args = parser.parse_args()
    tree = args.tree.resolve()
    require("NX769J_CAMERA_WORKSPACE" in os.environ and not WORK.is_relative_to(tree),
            "Set NX769J_CAMERA_WORKSPACE outside the staged tree")
    dest = WORK / "kernel"
    dest.mkdir(exist_ok=True)
    native = dest / "camera.native"
    candidate = dest / "camera.macho"
    report = candidate.with_suffix(".json")
    audit = dest / "link-audit.json"
    profile = ROOT / "os-profiles/ios-27.0.1-24A446/profile.toml"
    config = tomllib.loads(profile.read_text())["kernel"]["prelink"]
    base = json.loads((tree.parent / "kernel/kernel.json").read_text())
    bindings = json.loads((OUT / "binding-audit.json").read_text())
    archive = OUT / "libNX769JCamera.board.a"
    require(digest(archive) == bindings["board"]["archive_sha256"] and bindings["board"]["packed"],
            "Build the board archive with --pack first")
    require(digest(tree / config["kernel"]) == bindings["board"]["native_sha256"] ==
            base["inputs"]["native_sha256"] and digest(Path(base["kernelcache"])) == KC_HASH,
            "Staged kernel inputs changed")

    # MakeInc.kernel records these arguments and archives separately. Keep
    # the native file list, version and final constructor in the same order.
    obj = (tree / config["kernel"]).parent
    flags = shlex.split((obj / ".LDFLAGS").read_text().rstrip("\0"))
    libs = shlex.split(next(obj.glob("*.link/*.linkarchives")).read_text())
    require("-Wl,-kernel" in flags and "-Wl,-add_split_seg_info" in flags and
            "-miphoneos-version-min=27.0" in flags and "-o" not in flags + libs, "Unexpected link recipe")
    for path in (native, candidate, report, audit):
        path.unlink(missing_ok=True)
    # __assert contains read-only descriptors referenced directly from traps.
    # Preserve all descriptors and fixups in read-only __TEXT. This leaves
    # room for AppleA7IOP at __DATA_CONST+0x1077e0 in this D94AP collection.
    command = [*flags, "-Wl,-rename_section,__DATA_CONST,__assert,__TEXT,__assert",
               "-filelist", obj / "link.filelist", obj / "version.o", obj / "lastkerneldataconst.o",
               obj / "lastkernelconstructor.o", "-o", native, *libs, f"-Wl,-force_load,{archive}"]
    env = {**os.environ, "DARWIN_TRIPLE": "arm64e-apple-ios27.0", "TMPDIR": str(dest),
           "UNIXNU_SDKROOT": str(tree / ".cache/fakeroot"), "PYTHONDONTWRITEBYTECODE": "1"}
    (dest / "link-command.json").write_text(json.dumps(list(map(str, command)), indent=2) + "\n")
    subprocess.run(command, check=True, cwd=dest, env=env)
    for tool in ("patch-macho-kernel-subtype.py", "seal-source-crypto-kernel.py"):
        subprocess.run([sys.executable, tree / "scripts" / tool, native], check=True, cwd=dest, env=env)
    inspection = check_native(tree, tree / config["kernel"], native, bindings)

    roots = list(dict.fromkeys([*config["roots"], HOST]))
    options = ["--kernel", str(native), "--prelinked", base["kernelcache"], "--output", str(candidate),
               "--slide=" + config["slide"], "--early-security-init", config["early_security_init"]]
    for root in roots:
        options += ["--root", root]
    with tempfile.TemporaryDirectory(dir=dest) as name:
        stage = Path(name)
        (stage / "build").mkdir()
        for part in ("kits", "patches", "scripts", "build/xnu"):
            (stage / part).symlink_to(tree / part, target_is_directory=True)
        rc = runpy.run_path(str(ROOT / config["tool"]))["run"](stage, options + config["extra_args"])
    require(report.is_file(), "Prelink stopped before emitting its mapping report")
    result = json.loads(report.read_text())
    require(HOST in result["closure"] and result["inputs"]["native_sha256"] == digest(native)
            and result["inputs"]["kernelcache_sha256"] == KC_HASH and not result["stubbed"],
            "Prelink did not use the requested UVC inputs")
    check_branches(result, bindings)
    missing = {owner: sum(refs.values()) for owner, refs in result["missing"].items()}
    summary = dict(**inspection, native_sha256=digest(native), archive_sha256=digest(archive), profile_sha256=digest(profile),
                   new_dependencies=sorted(set(result["closure"]) - set(base["closure"])),
                   uvc_branches=215, unresolved=missing, candidate_written=result["candidate_written"],
                   mapping_complete=result["mapping_complete"], runtime_qualified=False)
    audit.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"215 verified UVC branches, {sum(missing.values())} unresolved references, report {audit}")
    require(not rc and not missing and result["mapping_complete"] and result["candidate_written"] and
            digest(candidate) == result["candidate_sha256"], "Strict camera prelink failed")


if __name__ == "__main__":
    main()
