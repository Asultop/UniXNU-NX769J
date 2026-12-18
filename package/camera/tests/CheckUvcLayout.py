"""Build an unbound UVC static archive and check the D94AP virtual dispatch layout."""

import argparse
import ast
import hashlib
import json
import os
from pathlib import Path
import runpy
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[3]
SOURCE = ROOT / "package/camera"
KC_HASH = "fa07057bf34f33af1ec26681ad0c87c13e5aaa548a300740eddb0e92876e5f95"
REFERENCE = ROOT / "3rds/UniXNU-caihong-breezeczz/scripts"
WORK = Path(os.environ.get("NX769J_CAMERA_WORKSPACE", ROOT / "out")).resolve()
DRIVER = WORK / "r24-camera"
LAYOUT = WORK / "r24-camera-uvc"
TARGET = {
    "controller": (0xfffffff008369f08, 0xfffffff00a61f394, 0x600),
    "port": (0xfffffff00836b210, 0xfffffff00a639278, 0x3f0),
}


def require(condition, message):
    if not condition:
        raise SystemExit(message)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def generate(kernel, out):
    from kc_image import Image, scan

    fixture = REFERENCE / "usb-uvc-26C5035r.json"
    generator = REFERENCE / "pad_uvc_build.py"
    require(digest(fixture) == "731da1fd563191568033d5540f77043d832e46ec721580d133163db0a70c83a5", "Reference fixture changed")
    require(digest(generator) == "0a6b42eec87d32cc6f5a53c6d5fca2777ffffa8310148b85055d7bc8f5f671e1", "Reference emitter changed")
    raw = kernel.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == KC_HASH, "Expected D94AP 24A446")
    image = Image(raw)
    host = Image(raw, image.entries["com.apple.iokit.IOUSBHostFamily"][1])
    fix = image.fixups()
    reference = json.loads(fixture.read_text())
    emit = runpy.run_path(str(generator))
    header = ["// D94AP 24A446 virtual layout. External helpers require separate bindings.",
              "#pragma once", "#include <IOKit/IOService.h>", "#include <IOKit/IOMemoryDescriptor.h>",
              "#include <stdint.h>"]
    layout = {}
    # D94AP omits four reserved ranges of the reference IOService vtable.
    inherited = [*range(13), 21, 22, *range(39, 45), *range(77, 139), *range(187, 272)]
    for key, (vt, name_pc, size) in TARGET.items():
        ref = reference[key]
        # OSMetaClass registration loads the class name into x1 and size into w3.
        refs = scan(host.read(name_pc - 4, 8), name_pc - 4)[1]
        require(len(refs) == 1 and host.cstring(refs[0][1]) == ref["class"], "Class registration mismatch")
        require(int.from_bytes(host.read(name_pc + 12, 4), "little") == 0x52800003 | size << 5,
                "Instance size mismatch")
        order = inherited + list(range(ref["base_slots"], len(ref["slots"])))
        slots = []
        for i, old in enumerate(order):
            ptr = fix[vt + 8 * i]
            require(ptr[1:] == (1, 0, int(ref["slots"][old][1], 16), 1), f"{key} slot {i}")
            slots.append([hex(ptr[0]), hex(ptr[3])])
        require(fix.get(vt + len(slots) * 8, (0, 0))[1] == 0, "Unexpected trailing virtual slot")
        pure = [order.index(i) for i in ref["pure_slots"]]
        require(pure == [i for i, (t, _) in enumerate(slots) if t == "0xfffffff00b41c76c"], "Pure slot mismatch")
        overrides = [order.index(i) for i, _ in ref["ioservice_overrides"]]
        require(overrides == [i for i in range(len(inherited)) if host.section(int(slots[i][0], 16))],
                "IOService overrides differ")
        cls = dict(instance_size=hex(size), vtable=hex(vt), slots=slots, base_slots=len(inherited),
                   pure_slots=pure, overrides=overrides, registration_name_pc=hex(name_pc))
        cls["class"] = ref["class"]
        for field in ("methods", "macros"):
            cls[field] = {order.index(int(i)): value for i, value in ref[field].items()}
        layout[key] = cls
        declarations = emit["_HC_IOSVC_DECLS" if key == "controller" else "_PORT_IOSVC_DECLS"]
        header.append(emit["_emit_class_header"](cls, declarations))
    # Import declarations only. Neither addresses nor slide are portable.
    helpers = generator.read_text().split('// Direct verified helper bindings')[1].split('extern "C" {')[1].split('"""')[0]
    header.append('extern "C" {' + helpers)
    (out / "OriginalUsbUvcABI.h").write_text("\n".join(header))
    (out / "uvc-layout.json").write_text(json.dumps(layout, indent=2) + "\n")
    return layout


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", type=Path, required=True)
    parser.add_argument("--kernel", type=Path, required=True)
    args = parser.parse_args()
    tree = args.tree.resolve()
    sys.path[:0] = [str(tree / "kits/XnuPrelink"), str(tree / "scripts")]
    from kernel_target import TRIPLE, check_object
    require(TRIPLE == "arm64e-apple-ios27.0", "Set UNIXNU_XNU_ARCH=arm64e and UNIXNU_IOS_VERSION=27.0")
    out = LAYOUT
    out.mkdir(exist_ok=True)
    (out / "audit.json").unlink(missing_ok=True)
    driver = DRIVER
    build = runpy.run_path(str(ROOT / "scripts/build-nx769j-camera.py"))
    metadata = json.loads((driver / "camera-build.json").read_text())
    require(metadata["tree"] == str(tree) and metadata["driver_only"], "Driver tree mismatch")
    for folder, group in [(SOURCE, "source_sha256"), (ROOT, "driver_inputs"), (driver, "object_sha256")]:
        for name, sha in metadata[group].items():
            require(digest(folder / name) == sha, f"Changed driver input {name}")
    layout = generate(args.kernel, out)
    recipe = tree / build["RECIPES"] / "iokit/DEVELOPMENT/IOPlatformExpert.cpo.json"
    require(digest(recipe) == metadata["recipe_sha256"][recipe.name], "Recipe mismatch")
    record = json.loads(recipe.read_text().strip().rstrip(","))
    obj = out / "PadVirtualUvc.cpp.o"
    includes = [out, SOURCE, ROOT / "package", tree / ".cache/xnu-work/osfmk", tree / ".cache/fakeroot/usr/include"]
    command = build["compile_command"](record, SOURCE / "PadVirtualUvc.cpp", obj, includes)
    (out / "PadVirtualUvc-compile-command.json").write_text(json.dumps(command, indent=2) + "\n")
    subprocess.run(command, check=True, cwd=record["directory"], env={**os.environ, "TMPDIR": str(out)})
    check_object(obj.read_bytes(), obj.name)
    late = out / "PadVirtualUvc.late.o"
    edit = runpy.run_path(str(ROOT / "scripts/macho-object-edit.py"))["edit_object"]
    late.write_bytes(edit(obj.read_bytes(), ("__DATA", "__mod_init_func"), "__GLOBAL__sub_I_PadVirtualUvc.cpp"))
    check_object(late.read_bytes(), late.name)
    finish(out, driver, metadata, layout, late)


def finish(out, driver, metadata, layout, obj):
    # Reuse the board's Mach-O authenticated relocation reader without running the display build.
    source = ROOT / "scripts/build-gop-legacy-display-27.py"
    reader = {"require": require, "struct": struct}
    for node in ast.parse(source.read_text()).body:
        if isinstance(node, ast.FunctionDef) and node.name in ("macho", "object_vtable"):
            exec(compile(ast.Module([node], []), str(source), "exec"), reader)
    virtual_targets = {}
    for key, cls in layout.items():
        sub = "PadVirtualUvc" + key.title()
        symbol = f"__ZTV{len(sub)}{sub}"
        _, entries = reader["object_vtable"](obj.read_bytes(), symbol, len(cls["slots"]))
        for i, (name, word) in enumerate(entries):
            require(word >> 63 and word >> 48 & 7 == 1 and word >> 32 & 65535 == int(cls["slots"][i][1], 16),
                    f"{symbol} PAC slot {i}")
            if i in cls["pure_slots"]:
                require(sub in name, f"{symbol} pure slot {i} lacks override")
            if i in cls["overrides"]:
                require(sub in name or cls["class"] in name, f"{symbol} missing override {i}")
            if cls["class"] in name and sub not in name:
                address = cls["slots"][i][0]
                require(virtual_targets.setdefault(name, address) == address, "Ambiguous dispatch target")
    archive = out / "libNX769JCamera.a"
    archive.unlink(missing_ok=True)
    objects = [driver / n for n in metadata["objects"]] + [obj]
    subprocess.run(["llvm-ar", "rcs", archive, *objects], check=True)
    members = subprocess.check_output(["llvm-ar", "t", archive], text=True).splitlines()
    require(members == [o.name for o in objects], "Archive member mismatch")
    table = subprocess.check_output(["llvm-nm", "-g", archive], text=True).splitlines()
    imports, providers = set(), set()
    for line in table:
        fields = line.split()
        if len(fields) >= 2:
            (imports if fields[-2] == "U" else providers).add(fields[-1])
    remaining = imports - providers
    required = set(metadata["rpmh_providers"]) | {
        "_opd2404_uvc_report", "_opd2404_uvc_start", "_opd2404_camera_stream_grab_yuy2",
        "_opd2404_camera_stream_open", "_opd2404_camera_stream_close", "_opd2404_camera_is_present"}
    require(required <= imports & providers, "Incomplete camera/UVC/RPMh interface")
    require("__GLOBAL__sub_I_PadVirtualUvc.cpp" in providers, "Missing late initializer")
    usb = sorted(name for name in remaining if "USB" in name)
    report = dict(kernelcache_sha256=KC_HASH, target=metadata["target"], objects={p.name: digest(p) for p in objects},
                  archive_sha256=digest(archive), header_sha256=digest(out / "OriginalUsbUvcABI.h"),
                  resolved_internal=sorted(imports & providers), external_imports=sorted(remaining),
                  usb_external_count=len(usb), usb_vtable_targets=virtual_targets,
                  usb_other_imports=sorted(set(usb) - set(virtual_targets)),
                  pac_slots={k: len(v["slots"]) for k, v in layout.items()}, kernel_linked=False)
    (out / "audit.json").write_text(json.dumps(report, indent=2) + "\n")
    print(f"{archive}: {report['archive_sha256']}, PAC {report['pac_slots']}, "
          f"{len(required)} internal interfaces, {len(usb)} USB imports ({len(virtual_targets)} virtual targets)")


if __name__ == "__main__":
    main()
