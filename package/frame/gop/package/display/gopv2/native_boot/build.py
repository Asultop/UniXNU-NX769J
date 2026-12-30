#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage the unmodified 24A446 PExpert object with the native D94AP display profile."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import subprocess
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
PROFILE = runpy.run_path(str(HERE / "boot.py"))
PE = PROFILE["PE"]
PREVIOUS = runpy.run_path(str(HERE.parent / "boot/build.py"))
BOARD = PROFILE["BOARD"]
need, read, args, diff = (PE[k] for k in ("require", "read", "args", "difference"))
LINE = PROFILE["LINE"]
PAIR = "f6dafc13605e3a275830f6e52cbb7496189c0b6a3154199b1918a909600792c6"
PLUGIN = "1a3da7c1b8930d9a57e45ff9bd6d89d0557ff48580ea7c0e34b7ca885a7d3379"
PARENT = "5c5ad3939c8398da58b79c27020c69b2b2d0427b736bed8912969c5168ca20fd"
REFERENCE = "abed92c5ca33144ad2eec098fc40997f8ecec2fc5f0456397ae122982158a8f3"
SCAN = "63f0dda0ddc4d047cccaebe4f2161bfb9c8d878e80a34e3a5ab7bd0eab6a5170"
ENV = tuple(k.encode() + b"=" for k in (
    "CA_DISABLE_FRAMEBUFFER_COMPRESSION", "CA_DISPLAY_EDR_HEADROOM", "CA_FRAMEBUFFER_EDR_HEADROOM",
    "CA_FP16_MIN_HEADROOM", "CA_ALLOW_EDR_MIRRORING", "CA_USE_IOMFB_EDRFACTOR", "CA_FORCE_FP16_FRAMEBUFFER",
    "FORCE_SOFTWARE_RENDERER", "CI_ENABLE_METAL_GPU", "CI_ENABLE_MPS"))


def generate(original_line):
    return PROFILE["generate"](PREVIOUS["generate"](original_line))


def check_line(command, original_line):
    need(command == generate(original_line), "Wrong D94AP menu or command")
    return PROFILE["verify"](command)


def check_plugin(plugin):
    need(sha256(plugin).hexdigest() == PLUGIN, "Wrong signed NativeMetal client")
    PREVIOUS["no_aop"](plugin, "plugin")
    # The stock client recognizes ca-free-wakeup. The boot line leaves it absent.
    for name in ("kern.bootargs", "backboardd", "ca-free-wakeup=1",
                 "beginExternalUpdate:usingSoftwareRenderer:", "finishExternalUpdate:withFlags:debugInfo:",
                 "nextWakeupTime", "hw.unixnu_dpu_ubwc_scanout", "NM_DISABLE_UBWC_SCANOUT",
                 "NativeAdrenoMetal.publish"):
        need(name.encode() + b"\0" in plugin, "Missing NativeMetal consumer " + name)
    need(not any(k in plugin for k in (b"fb-bgra=1", b"CA_FORCE_FP16_FRAMEBUFFER",
             b"CA_FP16_MIN_HEADROOM", b"nx-ub=1", b"nx-j=1", b"nx-writer=1")),
         "Non-native framebuffer policy")


def check_consumers(kernel_bytes, plugin_bytes):
    """Inspect the final uncompressed kernel and signed Mach-O during image packing."""
    check_plugin(plugin_bytes)
    PREVIOUS["check_consumers"](kernel_bytes, plugin_bytes)
    PE["check_bcl_consumer"](kernel_bytes)
    for key in (*PROFILE["LOCAL"], "offline-legacy-register", "offline-legacy-phase",
                "fb-gpu", "nx-dpu", "gop-hw-vblank", "nx-clock"):
        need(key.encode() + b"\0" in kernel_bytes, "Missing native display input " + key)
    for marker in (b"NX769J GOP31 active=", b"NX769J GOP31 latch=", b"NX769J GOP parked blank=",
                   b"NX769J PLSTOP scanout=", b"NX769J A750 ArmCpu intid=", b"HOUJI-DPU10 native MDSS intid="):
        need(marker in kernel_bytes, "Missing native path " + repr(marker))
    for marker in (*ENV, b"NX769J backboardd SDR environment requested", b"NX769J iconservicesagent %s %s",
                   b"nx769j_prelink_display_default", b"ca-free-wakeup\0", b"fb-bgra\0",
                   b"nx-ub\0", b"nx-writer\0", b"nx-j\0"):
        need(marker not in kernel_bytes, "Forced policy or stale presenter " + repr(marker))


def consumers(stage, stock, tree, workspace, audit):
    link = stage / "link35c"
    ref = json.loads(read(link / "native.json", REFERENCE))
    files = list(map(Path, read(link / "link.filelist", ref["filelist"]).decode().splitlines()))
    need(len(files) == ref["slots"] == 1067 and files[1030].name == "bootargs.o"
         and sum(f.name == "bootargs.o" for f in files) == 1, "Unpaired PExpert slot")
    files[1030] = stock
    display = stage / "direct35/display-c"
    selected = stage / "direct35/scan-c"
    scan = json.loads(read(selected / "official.json", SCAN))
    gpu = stage / "direct35/gpu-c/libNX769JGpu.a"
    archive = selected / "libNativeLegacyDisplay.late.a"
    need(ref["archives"][str(gpu)] == scan["gpu"] and ref["archives"][str(archive)] == scan["archive"]
         and scan["native_mdss"] and not scan["linear_control"] and scan["apple_slots"] == 379,
         "Mixed GPU and scanout profile")
    for f, h in ref["archives"].items():
        read(Path(f), h)
    for member in ("NativeLegacyDisplay.late.o", "LegacyDisplayProbe.o"):
        need(read(display / member, scan["members"][member]) ==
             subprocess.check_output(["llvm-ar", "p", archive, member]), "Different consumer " + member)
    files += list(map(Path, ref["archives"]))
    files += [Path(a) for a in ref["command"] if a.endswith(".o") and not a.startswith("-")]
    found = PROFILE["consumers"](files, display)
    if audit:
        # Compile the optional observer deletion in a throwaway workspace.
        # The R415 archive selection remains identical to the R414 receipt.
        test = runpy.run_path(str(HERE / "archive.py"))
        with tempfile.TemporaryDirectory(prefix="native36-observers-") as tmp:
            delta = test["prepare"](link, tree, Path(tmp), workspace, ref["archives"])
            for before, change in delta.items():
                read(Path(before), ref["archives"][before])
                print("Offline archive only", Path(before).name, change["replaced"])
    return found


def build(base, stage, out, check=False, check_archives=False):
    need(out == stage / "boot36" and not out.is_relative_to(BOARD) and not out.is_relative_to(base)
         and not out.is_symlink() and (out.is_dir() if check else not out.exists()),
         "Use the isolated boot36 directory or --check")
    workspace = base / "prelink-revival"
    previous = stage / "boot30"
    parent = json.loads(read(previous / "bootargs.json", PARENT))
    prior = read(previous / "bootargs.txt", PROFILE["ORIGINAL"]).decode("ascii")
    original = tomllib.loads(read(workspace / "uefi/menu136.toml", PE["MENU"]).decode())["entry"][0]["args"]
    line = PROFILE["generate"](prior)
    wire = check_line(line, original)
    stock = Path(parent["stock"])
    tree = stock.parents[6]
    obj, replay = PROFILE["replay"](tree, line)
    need(stock == obj and parent["slot"] == 1030 and parent["stock_sha256"] == PE["STOCK"]
         and parent["line_sha256"] == PROFILE["ORIGINAL"], "Mismatched PExpert parent")
    owners = consumers(stage, stock, tree, workspace, check_archives)
    pair = runpy.run_path(str(HERE.parent / "native_client/pair.py"))
    root = workspace / "compositor36"
    payload = root / "pair"
    signed = json.loads(read(payload / "pair.json", PAIR))
    need(signed == pair["verify_pair"](workspace / "compositor25/pair", root, payload),
         "Unpaired native plugin")
    addon = pair["decode_addon"](read(payload / "gpuaddon", signed["gpuaddon_sha256"]))
    check_plugin(addon["addons/" + pair["PLUGIN"]][1])
    report = dict(profile=parent["profile"], format="MH_FILESET", hardware_tested=False,
                  slot=1030, stock=str(stock), stock_sha256=PE["STOCK"], object_sha256=PE["STOCK"],
                  source_sha256=PE["ORIGINAL"], recipe_sha256=PE["RECIPE"],
                  bytes=len(line), line_sha256=LINE, capacity=PE["CAPACITY"], free=replay["free"],
                  reserved_suffix_nul=len(PE["SUFFIX"]), r136_menu_sha256=PE["MENU"],
                  r136_cmd_sha256=PE["R136"], r136_wire_diff=diff(args(original), wire),
                  parser_replay=replay, consumers=owners, defaults=[], gates=[],
                  prelink_bcl=True, prelink_ubwc=False, board_smmu=True, joint=False,
                  free_wakeup=False, stock_pexpert=True,
                  upstream_gop=dict(parent=PARENT, prior_command=PROFILE["ORIGINAL"],
                                    pair=PAIR, plugin=PLUGIN, delta=diff(args(prior), wire),
                                    scan=SCAN, profile_source=sha256(read(HERE / "boot.py")).hexdigest(),
                                    ubwc_mode_source="NativeAdreno QUERY", a2d_mini=False,
                                    framebuffer_env_override=False, icon_env_override=False,
                                    requires_linked_consumer_check=True))
    products = {"bootargs.o": read(stock, PE["STOCK"]), "bootargs.txt": line.encode("ascii"),
                "bootargs.json": (json.dumps(report, indent=2, sort_keys=True) + "\n").encode()}
    if not check:
        out.mkdir()
    for name, data in products.items():
        if not check:
            with (out / name).open("xb") as f:
                f.write(data)
        need(read(out / name) == data, "Changed boot input " + name)
        print(name, sha256(data).hexdigest())
    print("PASS stock PExpert", replay, owners)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "stage", "out"):
        cli.add_argument("--" + key, required=True, type=Path)
    cli.add_argument("--check", action="store_true")
    cli.add_argument("--check-archives", action="store_true")
    options = cli.parse_args()
    build(options.base.resolve(), options.stage.resolve(), options.out.absolute(),
          options.check, options.check_archives)
