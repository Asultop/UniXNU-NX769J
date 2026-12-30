#!/usr/bin/env python3
"""Offline D94AP frame policy build against the R429 archive receipts."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shlex
import subprocess as sp
import sys
import tempfile

BOARD = Path(__file__).resolve().parents[1]
GOP = BOARD.parent / "UniXNU-NX769J-GopV2"
ROOT = Path.home() / "unixnu-out/prelink-revival"
TREE = ROOT.parent / "r87-stream-round1/nx769j/ios-27.0.1-24A446/nx769j_ios27_ram/tree"
HISTORY = ROOT.parent / "r136-r103-ufs"
CORE = ROOT / "core30"
GPU = ROOT / "perf426/gpu-c"
DISP = ROOT / "runtime429/scan-c"
PANEL = ROOT / "runtime432/scan-c"
LINK = ROOT / "link50"
BIN = Path("/opt/unixnu-linux/CommandLineTools/usr/bin")
DLIB = "libNativeLegacyDisplay.late.a"
GLIB = "libNX769JGpu.a"
PARTS = "libNX769JGpu.parts.a"
DPU = "HoujiDpu10Backend.cpp"
UFS = ROOT / "radio_native424"
CADENCE = ROOT / "cadence21"
ULIB = "libShengUfs.a"
PUBLISH = "NativeAdrenoPublish.cpp"
OVERLAYS = {"ObserverEpss.cpp": "cpu/FrameObserver.patch",
            DPU: "display/FrameScanout.patch",
            "NativeAdrenoVm.cpp": "gpu/FrameLookup.patch"}
SOURCES = {
    "ObserverEpss.cpp": (ROOT / "epss18", "cpu/AdaptiveEpss",
                         "881e35a4c600a23fd9e193a1ff304b4955b0f6bbbf8215b00f64c962885353ad"),
    DPU: (DISP.parent / "display-c", "display/FrameRecovery",
          "ffde052442e91245ed7fb41da482376b1d4443449d8c8bc81d6cb034a5184e25"),
    "NativeAdrenoVm.cpp": (GPU / "adreno740", "gpu/FrameManifest",
                           "6c28b5b431f762c887400dd6bee4335bee3032a1b63f736380d1ad74f7cbb038"),
    "GpuPower.cpp": (GPU, "gpu/FrameBandwidth",
                     "e95da30458a36f2959fad444e5ce0f5c971c4711641d96e197b97e476f16ef9f"),
}


def need(test, message):
    if not test:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def checked(path, digest):
    need(sha(path) == digest, "Changed input " + str(path))
    return Path(path)


def read(path, digest):
    return json.loads(checked(path, digest).read_bytes())


def record(path, data):
    path.write_text(json.dumps(data, indent=2, default=str) + "\n")


def run(cmd, cwd):
    sp.run(cmd, cwd=cwd, check=True)


def patch(src, delta):
    with tempfile.TemporaryDirectory() as tmp:
        unit = Path(tmp) / "unit"
        unit.write_bytes(src)
        run(["patch", "--batch", "--forward", "--fuzz=0", "--silent", unit, delta], tmp)
        return unit.read_bytes()


def units(frame08):
    if not frame08:
        return SOURCES
    return {**SOURCES, PUBLISH: (GPU / "adreno740", "gpu",
            "ed5623e637012f964fa93caa584a5ba8d24442985b676526196ddedcba9ebe42")}


def handoff(src):
    # Apply the paired writer and handoff to the original CDP view. The
    # board delta then integrates metadata receipts and pin withdrawal.
    display = GOP / "package/display/gopv2"
    for relative, digest in (
        ("producer429/writer.patch", "02cef7521af1457f36b93373d5b9138a39febf98c5e944b3d3fee299e917acbc"),
        ("decoder431/handoff.patch", "80aff44248dfe86ccf165a5d853ec97038d414801c313118b7e2c3f779f5388f"),
    ):
        src = patch(src, checked(display / relative, digest))
    need(hashlib.sha256(src).hexdigest() ==
         "0e78e3dece188f201af7b8cdf6fd7469df20bd8265479e4e8af1dd7530f82a0d", "Handoff mismatch")
    return patch(src, BOARD / "package/display/FrameHandoff.patch")


def stage(unit, frame08=False, *, wide=False, frame10=False):
    need(not frame10 or (frame08 and wide), "Frame 10 needs the wider VM and publisher")
    folder, part, digest = units(frame08)[unit]
    src = checked(folder / unit, digest).read_bytes()
    if unit == PUBLISH:
        proof = GOP / "package/display/gopv2/timing430/proof.patch"
        return patch(src, checked(proof, "a3e368b2f576d849def5a2d6fb19edbd87b02c9fd1eff1d98811a46162781fe7"))
    if unit == DPU:
        # Apply the board's two-pipe CDP programming before recovery.
        cdp = GOP / "package/display/gopv2/producer429/cdp.patch"
        src = patch(src, checked(cdp, "b5be74a3ec818c9a56e3584789cc3230e8d836aee32b8b941e48a12d5ddec762"))
        need(hashlib.sha256(src).hexdigest() ==
             "69f989017729328a7c9c1360e93e8f16c4e1eb6f4999dc6aec4cb7bf38e0b107", "CDP mismatch")
        if frame10:
            return handoff(src)
    src = patch(src, BOARD / "package" / (part + ".patch"))
    if frame08 and unit in OVERLAYS:
        src = patch(src, BOARD / "package" / OVERLAYS[unit])
    if wide and unit == "NativeAdrenoVm.cpp":
        need(src.count(b"FrameLookup") == 5, "Unexpected Method 21 call sites")
        src = src.replace(b"FrameLookup", b"FrameProbe")
    if frame10 and unit in ("ObserverEpss.cpp", "GpuPower.cpp"):
        delta = "cpu/FrameReadDemand.patch" if unit == "ObserverEpss.cpp" else "gpu/FrameWork.patch"
        src = patch(src, BOARD / "package" / delta)
    return src


def storage_inputs(frame10=False):
    spec = read(CADENCE / "root-read.json", "14db878e2fc48272a194402b6d1ce30e1a4f955a545adf9e74cd6eccc967f668")
    files = {name: checked(CADENCE / "work" / name, digest)
             for name, digest in spec["pair"]["generated"].items()}
    header = "FrameReadCadence.h" if frame10 else "FrameCadence.h"
    files["Nx769jRootCadence.h"] = BOARD / "package/storage" / header
    return files, spec["compiler"]


def compile_storage(out, cwd, frame10=False):
    files, cmd = storage_inputs(frame10)
    folder = out / "ufs"
    folder.mkdir()
    for name, path in files.items():
        (folder / name).write_bytes(path.read_bytes())
    # Keep the original include roots for the unchanged transport headers.
    for name in ("NativeUfs.cpp", "NativeUfs.o", "NativeUfs.d"):
        cmd[cmd.index(str(CADENCE / "work" / name))] = str(folder / name)
    run(cmd, cwd)
    obj = folder / "NativeUfs.o"
    late = out / "NativeUfs.late.o"
    run([sys.executable, "-B", TREE / "scripts/macho-object-edit.py",
         "--empty-section=__DATA,__mod_init_func", "--globalize-symbol=__GLOBAL__sub_I_NativeUfs.cpp",
         obj, late], out)
    prior = checked(CADENCE / "work" / late.name,
                    "ec60e99c9a7153ae5bfa46619b8a7c1e84fad8c321f8ac43bfb70f2a10429b9d")
    for mode in ("-jgU", "-ju"):
        def symbols(path):
            return set(sp.check_output(["llvm-nm", mode, path]).splitlines())
        need(symbols(late) == symbols(prior), "Storage ABI changed")
    return cmd


def dependencies(recipes, cwd):
    # Capture the files chosen by clang, including nested quoted includes.
    hashes, inputs = {}, {}
    for obj, cmd in recipes.items():
        dep = Path(cmd[cmd.index("-MF") + 1])
        paths = shlex.split(dep.read_text().replace("\\\n", " ").split(":", 1)[1])
        inputs[obj] = sorted(set(str(Path(cwd) / p) for p in paths))
        for name in inputs[obj]:
            if name not in hashes:
                hashes[name] = sha(name)
    validate_headers(inputs)
    return dict(inputs=inputs, sha256=hashes)


def validate_headers(inputs):
    # Both trees have files of this name and use different IRQ interfaces.
    drains = [Path(p) for p in inputs["NativeAdrenoPublish.o"] if Path(p).name == "Nx769jGpuDrain.inc"]
    need(drains == [GPU / "Nx769jGpuDrain.inc"], "Expected the perf426 GPU drain")


def panel_inputs():
    # The handoff receipt is paired with the DSI retirement worker and
    # its slider drain. Both objects consume the same Panel.h.
    spec = read(PANEL / "official.json", "e3170a1f5fdf1427d45f6d8160019af140b2f19c1b7adbec92e5df644b5c462f")
    checked(PANEL / DLIB, spec["archive"])
    need((spec["apple_slots"], spec["backlight_slots"]) == (379, 169), "Panel ABI")
    for name in ("Dsi.inc", "Brightness.inc", "Level.inc", "DisplayProperties.inc",
                 "Panel.h", "NativeLegacyDisplay.cpp", "Nx769jPanelRefresh.cpp", DPU):
        checked(PANEL.parent / "display-c" / name, spec["generated"][name])
    return {"NativeLegacyDisplay.late.o": "8004c3f8fbb99e77573f5841ea04cb2c13171c74043935779b4b56b01b385e17",
            "Nx769jPanelRefresh.o": "edc01304ac2c5657ff358164ac24ad67b5475bdfda02df687d2435e176cc2749"}


def verify_inputs(work, link):
    variant = link.get("variant", "frame-07")
    need(variant in ("frame-07", "frame-08", "frame-09", "frame-10"), "Unknown Frame variant")
    frame08 = variant != "frame-07"
    frame10 = variant == "frame-10"
    if frame10:
        for name, digest in panel_inputs().items():
            need(link["members"][name] == digest, "Wrong panel member " + name)
            checked(work / name, digest)
    need(set(link["sources"]) == set(units(frame08)), "Unexpected Frame source inventory")
    for name, digest in link["sources"].items():
        expected = stage(name, frame08, wide=frame10 or variant == "frame-09", frame10=frame10)
        need(checked(work / name, digest).read_bytes() == expected,
             "Source changed " + name)
    if frame08:
        for name, path in storage_inputs(frame10)[0].items():
            checked(work / "ufs" / name, sha(path))
        ledger = link["dependencies"]
        need(set(ledger["inputs"]) == {Path(p).stem + ".o" for p in units(True)} | {"NativeUfs.o"},
             "Incomplete dependency inventory")
        validate_headers(ledger["inputs"])
        need({p for paths in ledger["inputs"].values() for p in paths} == set(ledger["sha256"]),
             "Unbound compiler dependency")
        for path, digest in ledger["sha256"].items():
            checked(path, digest)
    return frame08


def compile_objects(out, frame08=False, *, wide=False, frame10=False):
    epss = read(DISP / "epss.json", "994334abf0e03e2c4f9aa1703ed204b59c396845fdbaef342a4220a36ee77891")
    display = read(DISP / "official.json", "cd1c6580d78be34aa503f10ff52d85fd5ad13c0872d6e1001376b52ed61a262d")
    gpu = read(GPU / "commands.json", "7285c992f8853f9483cbeb9372cad8a31a3de8b262526cf6b1689dc8c5ed5753")
    for h, digest in epss["headers"].items():
        checked(BOARD / "package/cpu" / h, digest)
    recipes = {}
    for unit, (folder, part, _) in units(frame08).items():
        obj = Path(unit).stem + ".o"
        if unit == DPU:
            cmd = display["commands"][Path(unit).stem]
        elif unit == "ObserverEpss.cpp":
            cmd = epss["cmd"]
        else:
            cmd = gpu[obj]["arguments"]
        need(Path(cmd[2]).name == unit and cmd[3] == "-o" and Path(cmd[4]).name == obj and
             cmd[5] == "--target=arm64e-apple-ios27.0" and "-mkernel" in cmd, "Unexpected recipe")
        (out / unit).write_bytes(stage(unit, frame08, wide=wide, frame10=frame10))
        cmd[2], cmd[4] = str(out / unit), str(out / obj)
        if "-MF" in cmd:
            cmd[cmd.index("-MF") + 1] = str(out / (Path(unit).stem + ".d"))
        elif frame08:
            cmd += ["-MD", "-MF", str(out / (Path(unit).stem + ".d"))]
        # The publisher must keep perf426's own drain and IRQ headers.
        if unit != PUBLISH:
            cmd[6:6] = ["-iquote", str(BOARD / "package" / part.split("/")[0]), "-iquote", str(folder)]
        recipes[obj] = cmd
        print("Compiling", unit, flush=True)
        run(cmd, epss["cwd"])
        runpy.run_path(str(TREE / "scripts/kernel_target.py"))["check_object"]((out / obj).read_bytes(), obj)
    if frame08:
        recipes["NativeUfs.o"] = compile_storage(out, epss["cwd"], frame10)
    record(out / "commands.json", recipes)
    return dependencies(recipes, epss["cwd"]) if frame08 else None


def archive(out, base, name, changes):
    names = sp.check_output(["llvm-ar", "t", base / name], text=True).splitlines()
    need(len(names) == len(set(names)) == {DLIB: 27, PARTS: 39, ULIB: 13}[name] and
         changes <= set(names) and all(Path(n).name == n for n in names), "Archive inventory")
    # Extract the pinned members, including their original order.
    with tempfile.TemporaryDirectory(dir=out) as temp:
        run(["llvm-ar", "x", base / name], temp)
        for n in names:
            p = Path(temp) / n
            need((out / n).exists() == (n in changes), "Unexpected object " + n)
            if n in changes:
                need(sha(out / n) != sha(p), "Unchanged object " + n)
            else:
                (out / n).write_bytes(p.read_bytes())
    run(["llvm-ar", "--format=darwin", "rcsD", name, *names], out)
    need(sp.check_output(["llvm-ar", "t", out / name], text=True).splitlines() == names, "Member order")
    with tempfile.TemporaryDirectory(dir=out) as temp:
        run(["llvm-ar", "x", out / name], temp)
        for n in names:
            data = (out / n).read_bytes()
            need((Path(temp) / n).read_bytes() == data + b"\n" * (-len(data) % 8), "Member readback " + n)
    return {n: sha(out / n) for n in names}


def link(out, ledger=None, *, wide=False, frame10=False):
    frame08 = ledger is not None
    inputs = read(LINK / "link-inputs.json", "590ebc7cf100245806b19fc9fbf9a315464f84fed092df5498d1a40d376b1b5a")
    base = read(LINK / "native.json", "c61a9bf7880a1cccbceca9e1e07223f5e3d3809607dd4a155018e6cff366f851")
    for path, digest in inputs["archives"].items():
        checked(path, digest)
    checked(LINK / "link.filelist", inputs["filelist"])
    checked(LINK / "adapters.native", base["native"])
    checked(GPU / PARTS, "87b6b31b18f0dd85e91515c21128b30f7f8e15ad89906d0e68791779f5cc41e8")
    display_units = {"ObserverEpss.o", "HoujiDpu10Backend.o"}
    if frame10:
        for name, digest in panel_inputs().items():
            member = out / name
            member.write_bytes(sp.check_output(["llvm-ar", "p", PANEL / DLIB, name]))
            checked(member, digest)
            display_units.add(name)
    members = archive(out, DISP, DLIB, display_units)
    changes = {"NativeAdrenoVm.o", "GpuPower.o"}
    replacements = [(DISP, DLIB), (GPU, GLIB)]
    if frame08:
        changes.add("NativeAdrenoPublish.o")
        members.update(archive(out, UFS, ULIB, {"NativeUfs.late.o"}))
        replacements.append((UFS, ULIB))
        inputs.update(variant="frame-10" if frame10 else "frame-09" if wide else "frame-08", dependencies=ledger)
    members.update(archive(out, GPU, PARTS, changes))
    combined = "NX769JGpu.combined.o"
    run([BIN / "ld", "-r", "-arch", "arm64e", "-platform_version", "ios", "27.0", "27.0",
         "-all_load", "-rename_section", "__DATA", "__const", "__DATA", "__gpu_const",
         "-o", combined, PARTS], out)
    run(["llvm-ar", "--format=darwin", "rcsD", GLIB, combined], out)
    cmd = inputs["command"]
    for folder, name in replacements:
        before = str(folder / name)
        prefix = "-Wl,-force_load,"
        cmd[cmd.index(prefix + before)] = prefix + str(out / name)
        del inputs["archives"][before]
        inputs["archives"][str(out / name)] = sha(out / name)
    native = out / "adapters.native"
    need(cmd[cmd.index("-o") + 1] == str(LINK / native.name), "Bad output")
    cmd[cmd.index("-o") + 1] = str(native)
    run(cmd, out)
    for name in ("patch-macho-kernel-subtype.py", "seal-source-crypto-kernel.py"):
        run([sys.executable, TREE / "scripts" / name, native], out)
    need(not sp.check_output(["llvm-nm", "-ju", native]).strip(), "Unresolved native symbol")
    symbols = set(sp.check_output(["llvm-nm", "-j", native], text=True).splitlines())
    need(len(base["required"]) == 213 and set(base["required"]) <= symbols, "Lost native symbol")
    image = native.read_bytes()
    for tag in (b"ceiling=adaptive", b"NX769J frame cap=", b"HOUJI-DPU10 meta pipe="):
        need(image.count(tag) == 1, "Missing code " + repr(tag))
    if frame10:
        for tag in (b"scan_mid=", b"NX769J GPU work route=", b"HOUJI-DPU10 handoff fc=",
                    b"NX769J DSI0 incomplete ack_sent=", b"NX769J DBV range echo=", b"NX769J DBV slider valid="):
            need(image.count(tag) == 1, "Missing Frame 10 code " + repr(tag))
    # Keep inherited provenance separate from the new archive receipts.
    parent = inputs.pop("peripherals")
    record(out / "frame-link.json", dict(inputs, members=members, native=sha(native),
           parent=base["native"], parent_peripherals=parent, required=base["required"],
           sources={s: sha(out / s) for s in units(frame08)}, hardware_tested=False))
    print("PASS native", sha(native), len(symbols), "symbols", flush=True)
    return native


def fileset(out, native):
    sys.path.insert(0, str(GOP / "scripts"))
    rev = runpy.run_path(str(GOP / "scripts/nx769j_prelink_revival.py"))
    rev["verify_core"](CORE)
    old, cfg = rev["verify_baseline"](TREE, HISTORY)
    parent = read(ROOT / "strict50/lineage.json", "8b49c0891de3b40411f954e93969fead7276f20e64d8700adc906c49f6c4148d")
    need(parent["native"] == sha(LINK / "adapters.native") and
         parent["core"] == rev["rev"](CORE), "Parent core or kernel changed")
    mapper = runpy.run_path(str(GOP / cfg["tool"]))
    dest = out / "kernel.macho"
    with tempfile.TemporaryDirectory(dir=out) as tmp:
        root = Path(tmp)
        (root / "build").mkdir()
        (root / "kits").symlink_to(CORE / "kits")
        (root / "patches").symlink_to(GOP / "patches")
        args = ["--kernel", str(native), "--prelinked", old["kernelcache"], "--output", str(dest),
                "--slide=" + cfg["slide"], "--early-security-init", cfg["early_security_init"],
                "--fileset-reference", str(TREE / cfg["extra_args"][1]),
                "--seed-map", str(HISTORY / "kernel/seed.json")]
        for resource in dict.fromkeys([*cfg["roots"], "com.apple.iokit.IOUSBHostFamily"]):
            args += ["--root", resource]
        need(mapper["run"](root, args, board_hid=True) == 0, "Strict prelink failed")
    data = json.loads((out / "kernel.json").read_text())
    need(data["format"] == "MH_FILESET" and data["candidate_written"] and
         data["inputs"]["native_sha256"] == sha(native) and data["candidate_sha256"] == sha(dest) and
         data["collection_slide"] == "0x0" and data["early_security_init"] == old["early_security_init"] and
         sorted(data["closure"]) == sorted(old["closure"]) and not data["missing"] and
         not data["stubbed"] and not data["allow_missing"], "Incomplete fileset")
    record(out / "frame.json", dict(profile=rev["PROFILE"], core=parent["core"], components=parent["components"],
           client_pair=parent["client_pair"], native=sha(native), output=sha(dest),
           link=sha(out / "frame-link.json"), hardware_tested=False))
    print("PASS strict fileset", sha(dest), len(data["closure"]), "entries")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    version = parser.add_mutually_exclusive_group()
    version.add_argument("--frame08", action="store_true", help="Include the CPU, VM, scanout and UFS changes")
    version.add_argument("--frame09", action="store_true", help="Frame 08 with a 128-bucket Method 21 index")
    version.add_argument("--frame10", action="store_true", help="Frame 09 with scan demand, busy intervals and VIG handoff")
    options = parser.parse_args()
    target = options.out.resolve()
    target.mkdir(parents=True, exist_ok=False)
    os.environ.update(XNU_TOOLCHAIN_BIN=str(BIN), TMPDIR=str(target), DARWIN_TRIPLE="arm64e-apple-ios27.0",
                      PATH=str(BIN) + os.pathsep + os.environ["PATH"],
                      UNIXNU_XNU_ARCH="arm64e", UNIXNU_IOS_VERSION="27.0")
    wide = options.frame09 or options.frame10
    ledger = compile_objects(target, options.frame08 or wide, wide=wide, frame10=options.frame10)
    fileset(target, link(target, ledger, wide=wide, frame10=options.frame10))
