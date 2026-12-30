#!/usr/bin/env python3
"""Validate a local Frame release and boot its extracted menu in Windows QEMU."""
import argparse
import os
from pathlib import Path
import runpy
import sys
import tempfile

HERE = Path(__file__).resolve().parent
KIT = runpy.run_path(str(HERE / "nx769j-frame.py"))
digest, check = KIT["digest"], KIT["check"]


def bind(build):
    release = build / "release"
    boot = build / "candidate/boot.img"
    report = KIT["read"](boot.with_name("repack.json"))
    frame = KIT["read"](release / "frame.json")
    link = KIT["read"](release / "frame-link.json")
    check(boot.stat().st_size == 96 << 20 and digest(boot) == report["output_sha256"], "Wrong boot image")
    check(report["frame_sha256"] == digest(release / "frame.json")
          and frame["link"] == digest(release / "frame-link.json"), "Wrong release records")
    check(frame["profile"] == report["os_profile"] == KIT["PROFILE"]
          and frame["native"] == link["native"] == report["native_link"]["native_sha256"]
          and frame["output"] == report["payload_kernel_sha256"] == digest(release / "kernel.macho"),
          "Unpaired release kernel")
    names = {Path(k).name: value for k, value in link["archives"].items()}
    check(len(names) == len(link["archives"]) == 15 and names == report["native_link"]["archives"],
          "Wrong native archive set")
    check(link["variant"] in ("frame-09", "frame-10"), "Unexpected Frame variant")
    return names["libNativeLegacyDisplay.late.a"], report["graphics"]["pair"]["plugin_sha256"]


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ("kit", "build", "qemu", "out"):
        cli.add_argument("--" + name, required=True, type=Path)
    cli.add_argument("--fixture", type=Path)
    args = cli.parse_args()
    fixture = args.fixture or args.kit / "data/ios27/volume/Test.efi"
    display, plugin = bind(args.build)
    spec = KIT["read"](KIT["MANIFEST"])
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        for key, src in spec["sources"].items():
            if key.startswith("gop/"):
                KIT["copy"](KIT["BOARD"] / src, root / key)
        scripts = root / "gop/scripts"
        os.environ["UNIXNU_ROOT"] = str(args.kit.resolve() / "core")
        sys.path.insert(0, str(scripts))
        import nx769j_prelink_revival as lineage
        check(plugin == lineage.RELEASES["runtime429"]["plugin"], "Wrong compositor")
        check(lineage.BY_PAYLOAD.setdefault((display, plugin), "runtime429") == "runtime429",
              "Conflicting display owner")
        test = scripts / "test_nx769j_power_menu.py"
        inputs = args.build.resolve() / "candidate"
        sys.argv = [str(test), "--boot", str(inputs / "boot.img"), "--report", str(inputs / "repack.json"),
                    "--fixture", str(fixture.resolve()), "--qemu", str(args.qemu.resolve()),
                    "--out", str(args.out.resolve()), "--kit", str(args.kit.resolve()),
                    "--gib", "14", "--require-posters"]
        runpy.run_path(str(test), run_name="__main__")


if __name__ == "__main__":
    main()
