#!/usr/bin/env python3
"""Assemble the offline 24A446 frame build on the original R136 carrier."""
import argparse
import json
import os
from pathlib import Path
import runpy
import shutil
import sys
import tempfile

HERE = Path(__file__).resolve().parent
BUILD = runpy.run_path(str(HERE / "build-nx769j-frame.py"))
GOP, CORE, LINK, ROOT, TREE, need, run, checked, sha, read = (
    BUILD[k] for k in ("GOP", "CORE", "LINK", "ROOT", "TREE", "need", "run", "checked", "sha", "read"))
DATA = Path("/mnt/d/Unixnu-build/out")
PARENT = DATA / "r429-prelink"
sys.path.insert(0, str(GOP / "scripts"))
sys.path.append(str(ROOT.parent / "r285-latch/test-deps"))
IMG = runpy.run_path(str(GOP / "scripts/build-nx769j-prelink-image.py"))
KEY = IMG["KERNEL"]
ARGS = "b586a4a06276ccc8e2d6676eb9ce28bda3e4e86779d1654b513f4adb4ce21222"


def firmware(work, release):
    release.mkdir(parents=True)
    for name in ("kernel.macho", "kernel.json", "frame.json", "frame-link.json"):
        shutil.copyfile(work / name, release / name)
    shutil.copyfile(checked(ROOT / "runtime429/boot50/bootargs.txt", ARGS), release / "bootargs.txt")
    os.environ["PYTHONPATH"] = os.pathsep.join([str(GOP / "scripts"), str(ROOT.parent / "r285-latch/test-deps")])
    run([sys.executable, "-B", "scripts/build-nx769j-prelink-uefi.py", "--core", CORE,
         "--mu", ROOT.parent / "r31-tools/Mu_Basecore", "--base", DATA / "prelink-revival/uefi/base136.fd",
         "--menu", DATA / "r197-final/Nx769jPowerOnMenu.efi", "--kernel", release / "kernel.macho",
         "--args-file", release / "bootargs.txt", "--mpss-pages", "--console", TREE / ".cache/xnu-work/osfmk/console",
         "--out", release / "uefi"], GOP)
    run([sys.executable, "-B", "scripts/test_nx769j_prelink_copy.py", "--core", CORE,
         "--kernel", release / "kernel.macho", "--uefi", release / "uefi"], GOP)


def verify_kernel(work, release, parent):
    meta = json.loads((work / "frame.json").read_bytes())
    checked(release / "frame.json", sha(work / "frame.json"))
    data = read(release / "kernel.json", sha(work / "kernel.json"))
    link = read(release / "frame-link.json", meta["link"])
    kernel = checked(release / "kernel.macho", meta["output"]).read_bytes()
    checked(work / "adapters.native", meta["native"])
    need(link["native"] == meta["native"] == data["inputs"]["native_sha256"] and
         link["parent"] == parent["native_link"]["native_sha256"] and
         meta["output"] == data["candidate_sha256"] == sha(work / "kernel.macho") and
         data["format"] == "MH_FILESET" and data["mapping_complete"] and
         data["candidate_written"] and len(kernel) == data["candidate_bytes"] and
         data["collection_slide"] == "0x0" and data["early_security_init"] ==
         {"com.apple.driver.AppleMobileFileIntegrity": "0xfffffff00921000c"} and
         data["inputs"]["kernelcache_sha256"] == "fa07057bf34f33af1ec26681ad0c87c13e5aaa548a300740eddb0e92876e5f95" and
         IMG["sha"](json.dumps(sorted(data["closure"])).encode()) == IMG["CLOSURE"] and
         not any(data[k] for k in ("allow_missing", "missing", "stubbed")), "Unverified fileset")
    frame08 = BUILD["verify_inputs"](work, link)
    for name, digest in link["members"].items():
        checked(work / name, digest)
    archives = {checked(path, digest).name: digest for path, digest in link["archives"].items()}
    prior = parent["native_link"]["archives"]
    changed = {BUILD["DLIB"], BUILD["GLIB"]}
    if frame08:
        changed.add(BUILD["ULIB"])
    need(archives.keys() == prior.keys() and {k for k in prior if archives[k] != prior[k]} == changed,
         "Unrelated kernel archive changed")
    overrides = read(LINK / "overrides.json", link["overrides"])
    listing = checked(LINK / "link.filelist", link["filelist"]).read_text().splitlines()
    need(len(set(listing)) == len(listing) == link["slots"], "XNU file list")
    for name, item in overrides.items():
        need(checked(listing[item["slot"]], item["sha256"]).name == name, "Changed XNU object")
    for marker in (b"ceiling=adaptive base_khz=1400000 cap_khz=1800000", b"NX769J L3 stop",
                   b"HOUJI-DPU10 meta pipe=", b"NX769J frame cap=", b"NX769J PLSTOP scanout=",
                   b"NX769J HFSX bv41 scoped=1 types=15,16", b"NX769J GT9916R", b"NX769J side keys",
                   b"_nx769j_prelink_hfs_shutdown\0", b"_nx769j_ufs_shutdown_state\0"):
        need(marker in kernel, "Missing interface " + repr(marker))
    IMG["ARGS"]["check_bcl_consumer"](kernel)
    need(IMG["COMMON"]["verify_root_inputs"](kernel) == parent["root_pins"], "Changed root inputs")
    address = IMG["address_space"](CORE, kernel, overrides, listing)
    sys.path.insert(0, str(GOP / "package/camera/tests"))
    from CheckUvcKernel import check_branches
    camera, = [Path(p) for p in link["archives"] if Path(p).name == "libNX769JCamera.a"]
    audit = json.loads((camera.parent / "binding-audit.json").read_text())
    need(audit["archive_sha256"] == sha(camera), "Camera mismatch")
    check_branches(data, audit)
    return kernel, dict(archives=archives, native_sha256=meta["native"],
                        overrides_sha256=link["overrides"], address_space=address)


def pack(work, out, verify):
    release = out / "release"
    if not verify and not release.exists():
        firmware(work, release)
    parent = read(PARENT / "candidate/repack.json",
                  "276be1d92d1f97007975cf5739af3337a15a3f585a60db3e5b2c9dfe346ca01d")
    kernel, native = verify_kernel(work, release, parent)
    source = DATA / "r136-r103-ufs/candidate/boot.img"
    avb = DATA / "a-probe-20261211-002813/tools/avbtool.py"
    header, bundle, tail, original = IMG["original"](source)
    IMG["avb"](avb, source)
    fw = IMG["FD_OFFSET"]
    offset = IMG["FAT_OFFSET"]
    tree = IMG["add_clock"](original[IMG["TREE"]], kernel, parent["clock_reference"])
    fd, menu = IMG["firmware"](CORE, release, bundle[fw:fw+(3 << 20)], kernel,
                              tree, parent["clock_reference"])
    checked(release / "bootargs.txt", ARGS)
    # Resolve the inherited compositor by the pinned R429 archive and plugin.
    profile = IMG["lineage"].payload_profile(parent)
    addon, trust, metadata = IMG["pair"](DATA / "prelink-revival/compositor48/pair")
    entries = profile["api"]("upstream_client/pair.py")["decode_addon"](addon)
    profile["check_consumers"](kernel, entries["addons/NativeAdrenoMetal.bundle/NativeAdrenoMetal"][1])
    need(metadata == parent["graphics"], "Wrong signed Metal pair")
    for field in ("gpuaddon_sha256", "plugin_sha256", "vktest_sha256", "plugin_cdhash", "vktest_cdhash"):
        need(kernel.count(bytes.fromhex(metadata["pair"][field])) == 1, "Wrong Metal binding " + field)
    sparse = IMG["sparse"].pack(kernel)
    need(IMG["sparse"].expand(sparse) == kernel, "Sparse kernel readback")
    changes = {KEY: sparse, IMG["ADDON"]: addon, IMG["CACHE"]: trust, IMG["MENU"]: menu,
               IMG["TREE"]: tree, IMG["SEED"]: IMG["EMPTY"]}
    fat = IMG["replace_files"](bundle[offset:], changes)
    members = IMG["hashes"](IMG["files"](fat))
    need(members == {**parent["members"], KEY: IMG["sha"](sparse)} and
         sorted(changes) == parent["changed_members"], "Payload changed outside kernel")
    report = {k: parent[k] for k in ("target", "os_profile", "target_partition", "header_version",
        "kernel_args", "clock_reference", "rtc_slot_bytes", "graphics", "root_pins", "data_blocks",
        "data_first", "initrd", "changed_members", "required_vendor_boot_a_sha256", "vendor_boot_included")}
    report.update(native_link=native, payload_kernel_sha256=IMG["sha"](kernel), members=members,
                  kernel_sparse_sha256=members[KEY], offline_only=True, hardware_tested=False,
                  fd_sha256=IMG["sha"](fd), fat_sha256=IMG["sha"](fat), source_sha256=IMG["SOURCE"],
                  bundle_sha256_before=IMG["sha"](bundle), frame_sha256=sha(work / "frame.json"))
    dest = out / "candidate"
    def validate(p):
        result = IMG["verify_image"](p, avb, (header,bundle,tail), changes, fd, report)
        need(result["bytes"] == 96 << 20 and result["avb_verified"], "Invalid boot v4")
        return {**report, **result}
    if verify:
        need(validate(dest / "boot.img") == json.loads((dest / "repack.json").read_bytes()), "Receipt changed")
    else:
        need(not dest.exists(), "Use a fresh output")
        with tempfile.TemporaryDirectory(dir=out) as tmp:
            p = Path(tmp) / "candidate"
            p.mkdir()
            def edit(prior, _):
                need(prior == bundle, "Carrier changed")
                return bundle[:offset] + fat, {}
            IMG["BOOT"]["repack"](source, p / "boot.img", avb, None, edit, firmware=fd)
            BUILD["record"](p / "repack.json", validate(p / "boot.img"))
            p.rename(dest)
    print("PASS boot v4", sha(dest / "boot.img"), "offline", dest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--build", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--verify-only", action="store_true")
    args = parser.parse_args()
    pack(args.build.resolve(), args.out.resolve(), args.verify_only)
