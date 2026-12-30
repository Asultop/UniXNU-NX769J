#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage stock D94AP PExpert with the compositor31 BGRA selector only."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tomllib

HERE = Path(__file__).resolve().parent
V2 = HERE.parent
NATIVE = runpy.run_path(str(V2 / "native_boot/build.py"))
CLIENT = runpy.run_path(str(V2 / "upstream_boot/build.py"))
PE, BOARD, ENV = (NATIVE[key] for key in ("PE", "BOARD", "ENV"))
need, read, args, diff = (NATIVE[key] for key in ("need", "read", "args", "diff"))
PARENT = "0d9ad52a4fd0c7c907371362e0ce73dc74d9120649e821c9f18a3f46c6c7aef9"
PARENT_LINE = "d6ad66a79dd76b6d0ff6e52a079ad1c771229cf13bbcf91cafd520355fbff48f"
LINE = "b586a4a06276ccc8e2d6676eb9ce28bda3e4e86779d1654b513f4adb4ce21222"
PAIR = "e69c22adf4658d9d480fbeac6215066a1ecd303d9423f46c97590d4149b82882"
PLUGIN = "9a0f9295ab308d5950927ce736d69aa40f46f4ff62afe03f17be69a920923331"
SUFFIX = " fb-bgra=1"

# Keep the original R415 parser harness and policy usable as an independent control.
read(HERE / "boot.py", "19bd577b475036f9d99fa8883819467e1472556a1ed9ca5c49bff609b3e5115f")
PARSER = runpy.run_path(str(HERE / "boot.py"))
read(V2 / "native_boot/build.py", "1ba4acad89ba945a1f386dd444b64fc8755c86553f85bd7ab9a43a9bbc056f9b")
read(V2 / "native_boot/boot.py", "19c6a766881316ba33d8de119d17a5ce8ec2dd94865c1005047caa64c00e6e9f")
need((CLIENT["PAIR"], CLIENT["PLUGIN"], CLIENT["ADDED"]) == (PAIR, PLUGIN, SUFFIX[1:]),
     "Different D94AP selector or signed build")


def verify(line):
    need(line.endswith(SUFFIX) and sha256(line.encode("ascii")).hexdigest() == LINE,
         "Wrong BGRA command")
    parent = NATIVE["PROFILE"]["verify"](line[:-len(SUFFIX)])
    parsed = args(line)
    need(parsed == parent | {"fb-bgra": "1"} and len(line) + len(PE["SUFFIX"]) <= PE["CAPACITY"],
         "Unexpected wire argument or DarwinBoot overflow")
    need(tomllib.loads(PE["LOADER"]["configuration"](line).decode())["entry"][0]["args"] == line,
         "UEFI menu mismatch")
    return parsed


def extend(parent):
    NATIVE["PROFILE"]["verify"](parent)
    line = parent + SUFFIX
    verify(line)
    return line


def generate(original_line):
    return extend(NATIVE["generate"](original_line))


def check_line(command, original_line):
    need(command == generate(original_line), "Wrong D94AP menu or command")
    return verify(command)


def check_plugin(plugin):
    CLIENT["check_plugin"](plugin)
    need(sha256(plugin).hexdigest() == PLUGIN, "Wrong signed compositor31 selector")


def replay(tree, line):
    return PARSER["replay"](tree, line, verify=verify, line_sha256=LINE,
                            local=NATIVE["PROFILE"]["LOCAL"], pe=PE)



PROFILE = NATIVE["PROFILE"] | dict(ORIGINAL=PARENT_LINE, LINE=LINE, verify=verify, generate=extend,
                                  replay=replay, ADD=(SUFFIX[1:],), REMOVE=())


def check_kernel_consumers(kernel_bytes):
    """Require the normal D94AP path without a kernel framebuffer or environment override."""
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


def check_consumers(kernel_bytes, plugin_bytes):
    check_plugin(plugin_bytes)
    NATIVE["PREVIOUS"]["check_consumers"](kernel_bytes, plugin_bytes)
    check_kernel_consumers(kernel_bytes)


def paired_plugin(workspace):
    pair = runpy.run_path(str(V2 / "upstream_client/pair.py"))
    root = workspace / "compositor31"
    payload = root / "pair"
    signed = json.loads(read(payload / "pair.json", PAIR))
    need(signed == pair["verify_pair"](workspace / "compositor25/pair", root, payload)
         and signed["plugin_sha256"] == PLUGIN, "Wrong signed NativeMetal pair")
    addon = pair["decode_addon"](read(payload / "gpuaddon", signed["gpuaddon_sha256"]))
    plugin = addon["addons/" + pair["PLUGIN"]][1]
    check_plugin(plugin)
    return plugin


def build(base, stage, out, check=False, check_archives=False):
    folder = stage / "sdr37"
    need(not folder.is_symlink() and out == folder / "boot37"
         and not out.is_relative_to(BOARD) and not out.is_relative_to(base)
         and not out.is_symlink() and (out.is_dir() if check else not out.exists()),
         "Use the isolated sdr37/boot37 directory or --check")
    workspace = base / "prelink-revival"
    previous = stage / "boot36"
    report = json.loads(read(previous / "bootargs.json", PARENT))
    prior = read(previous / "bootargs.txt", PARENT_LINE).decode("ascii")
    original = tomllib.loads(read(workspace / "uefi/menu136.toml", PE["MENU"]).decode())["entry"][0]["args"]
    line = extend(prior)
    wire = check_line(line, original)
    delta = diff(args(prior), wire)
    need(delta == dict(added=[SUFFIX[1:]], changed={}, omitted=[]), "Non-selector delta")
    stock = Path(report["stock"])
    tree = stock.parents[6]
    obj, result = replay(tree, line)
    expected = report["parser_replay"]
    need(result == expected | dict(positive=expected["positive"] + 1, bytes=len(line),
                                  free=expected["free"] - len(SUFFIX), line_sha256=LINE),
         "Different PExpert parser coverage")
    raw = read(previous / "bootargs.o", PE["STOCK"])
    need(obj == stock and read(obj, PE["STOCK"]) == raw and report["slot"] == 1030
         and report["stock_pexpert"] and not report["free_wakeup"], "PExpert parent mismatch")
    owners = NATIVE["consumers"](stage, stock, tree, workspace, check_archives)
    need(owners == report["consumers"], "Different kernel argument ownership")
    paired_plugin(workspace)
    report.update(bytes=len(line), free=result["free"], parser_replay=result, line_sha256=LINE,
                  r136_wire_diff=diff(args(original), wire), hardware_tested=False)
    report["upstream_gop"].update(parent=PARENT, prior_command=PARENT_LINE, pair=PAIR, plugin=PLUGIN,
                                  delta=delta, profile_source=sha256(read(HERE / "build.py")).hexdigest(),
                                  selector="fb-bgra=1", framebuffer_env_override=False,
                                  icon_env_override=False, a2d_mini=False)
    products = {"bootargs.o": raw, "bootargs.txt": line.encode("ascii"),
                "bootargs.json": (json.dumps(report, indent=2, sort_keys=True) + "\n").encode()}
    if not check:
        out.mkdir(parents=True)
    for name, data in products.items():
        if not check:
            with (out / name).open("xb") as f:
                f.write(data)
        need(read(out / name) == data, "Changed boot input " + name)
        print(name, sha256(data).hexdigest())
    print("PASS stock PExpert", result, delta)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    for key in ("base", "stage", "out"):
        cli.add_argument("--" + key, required=True, type=Path)
    cli.add_argument("--check", action="store_true")
    cli.add_argument("--check-archives", action="store_true")
    options = cli.parse_args()
    build(options.base.resolve(), options.stage.resolve(), options.out.absolute(),
          options.check, options.check_archives)
