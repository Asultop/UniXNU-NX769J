"""Check D94AP IOUSBHostFamily bindings and assemble a relocatable camera archive."""

import argparse
from collections import Counter
import hashlib
import json
import os
from pathlib import Path
import struct
import subprocess
import sys

sys.dont_write_bytecode = True
from CheckUvcLayout import DRIVER, LAYOUT, WORK, KC_HASH, REFERENCE, digest, require

BASE = LAYOUT
OUT = WORK / "r25-camera-uvc"
HOST = "com.apple.iokit.IOUSBHostFamily"
LATE = "_nx769j_camera_late"


def checked_targets(kernel, audit, layout):
    from kc_image import Image, scan
    raw = kernel.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == KC_HASH, "Expected D94AP 24A446")
    root = Image(raw)
    host = Image(raw, root.entries[HOST][1])
    fixes = root.fixups()
    starts = set(host.function_starts())
    bindings = {}
    evidence = {}
    data = set()

    def add(name, target, why, is_data=False):
        require(name in audit["external_imports"] and name not in bindings, f"Unexpected import {name}")
        if is_data:
            data.add(name)
            require(host.section(target)["name"] in ("__common", "__const"), "Expected class data")
        else:
            require(target in starts and host.read(target, 4) == bytes.fromhex("5f2403d5"), f"Not BTI c {name}")
        bindings[name] = target
        evidence[name] = why

    for name, target in audit["usb_vtable_targets"].items():
        add(name, int(target, 16), "Authenticated base dispatch slot in the checked 24A446 layout")
    for key, ctor, meta in (("controller", 0xfffffff00a60bb50, 0xfffffff00b97cbf0),
                            ("port", 0xfffffff00a62123c, 0xfffffff00b97cca8)):
        cls = layout[key]
        vt = int(cls["vtable"], 16)
        tag = str(len(cls["class"])) + cls["class"]
        for i, (address, diversity) in enumerate(cls["slots"]):
            require(fixes[vt + i * 8] == (int(address, 16), 1, 0, int(diversity, 16), 1), "Vtable drift")
        pc = int(cls["registration_name_pc"], 16)
        _, refs, _ = scan(host.read(pc - 12, 16), pc - 12)
        require(refs[0][1] == meta and host.cstring(refs[1][1]) == cls["class"], "Class registration")
        getter = fixes[vt + 7 * 8][0]
        require(scan(host.read(getter, 16), getter)[1][0][1] == meta, "getMetaClass reference")
        add("__ZN" + tag + "10gMetaClassE", meta, "OSMetaClass registration and slot 7 getter", True)
        if key == "controller":
            add("__ZTV" + tag, vt - 16, "Constructor vtable reference and 16-byte header", True)
        calls, refs, _ = scan(host.read(ctor, 64), ctor)
        require([x[1] for x in calls] == [0xfffffff00a68f9e8, 0xfffffff00a68f9f8]
                and refs[0][1] == vt - 16 and ctor + 64 == getter, "Base constructor and destructor")
        add("__ZN" + tag + "C2EPK11OSMetaClass", ctor, "Base constructor sets the signed class vtable")
        add("__ZN" + tag + "D2Ev", ctor + 56, "Base destructor tail call between C2 and getMetaClass")

    def helper(token):
        names = [n for n in audit["usb_other_imports"] if token in n]
        require(len(names) == 1, f"Helper selection {token}")
        return names[0]

    for token, at, diversity in (("21getEndpointDescriptor", 0xfffffff00836eda8, 0xd37e),
                                 ("5resetE", 0xfffffff00836b758, 0xad7b),
                                 ("10getAddressEv", 0xfffffff00836d468, 0x6ea7)):
        target, *signing = fixes[at]
        require(signing == [1, 0, diversity, 1], "Selector authentication mismatch")
        add(helper(token), target, f"Original authenticated selector {diversity:#x} at {at:#x}")

    def check_strings(addr, length, *required):
        _, refs, _ = scan(host.read(addr, length), addr)
        strings = {host.cstring(t) for _, t, _ in refs}
        require(set(required) <= strings, f"Method identity at {addr:#x}")

    factory = 0xfffffff00a66b620
    # Seven incoming arguments are preserved through allocation and passed to
    # slot 0x128 in the IOUSBHostPipe vtable at 0xfffffff00836ec78.
    require(hashlib.sha256(host.read(factory, 296)).hexdigest() ==
            "4db4dd9a83db9a1d155aae4436e400fb4ef382f88ce32e70425d0ec97a632ba4", "Pipe factory body")
    require(fixes[0xfffffff00836ec78 + 0x128] == (0xfffffff00a66b748, 1, 0, 0x668f, 1), "Pipe init")
    check_strings(0xfffffff00a66b748, 1540, "IOUSBHostPipe", "initWithDescriptorsAndOwners")
    add(helper("24withDescriptorsAndOwners"), factory, "Pipe allocation and seven-argument init dispatch")
    complete = 0xfffffff00a679960
    check_strings(complete, 6052, "AppleUSBIORequest", "complete")
    add(helper("8completeEv"), complete, "AppleUSBIORequest and complete literals in one function")

    # These leaf methods are stripped. Check the whole contiguous pattern, including
    # access direction, width, member offset and spacing in the reviewed donor.
    fixture = REFERENCE / "usb-uvc-26C5035r.json"
    require(digest(fixture) == "731da1fd563191568033d5540f77043d832e46ec721580d133163db0a70c83a5", "Donor drift")
    donor = json.loads(fixture.read_text())["helpers"]
    leaves = (
        ("9getDeviceEv", 0xf9403000, "load x0, +0x60"),
        ("7getPipeEv", 0xf9402c00, "load x0, +0x58"),
        ("9getBufferEv", 0xf9403400, "load x0, +0x68"),
        ("11getIOLengthEv", 0xf9410400, "load x0, +0x208, UVC caller consumes low 32 bits"),
        ("10getRequestEv", 0x91084000, "address of +0x210"),
        ("9setStatusEi", 0xb9027801, "store w1, +0x278"),
        ("19setBytesTransferredEj", 0xb9027c01, "store w1, +0x27c"),
        ("12setTimeStampEy", 0xf9014001, "store x1, +0x280"),
    )
    origin = int(donor[helper(leaves[0][0])], 16)
    offsets = {helper(tok): (int(donor[helper(tok)], 16) - origin, op, why) for tok, op, why in leaves}
    candidates = [a for a in starts if all(a + delta in starts and
                  host.read(a + delta, 12) == struct.pack("<III", 0xd503245f, op, 0xd65f03c0)
                  for delta, op, _ in offsets.values())]
    require(candidates == [0xfffffff00a67b504], "Ambiguous request field accessor sequence")
    check_strings(0xfffffff00a67b104, 1000, "AppleUSBIORequest", "cancel")
    for name, (delta, _, why) in offsets.items():
        add(name, candidates[0] + delta, "Unique eight-accessor sequence following request cancel, " + why)
    require(set(bindings) == {name for name in audit["external_imports"] if "USB" in name}, "USB import coverage")
    return bindings, data, evidence


def assemble(targets, data, compiler, tree):
    from kernel_target import check_object, TRIPLE
    text = [".text", ".p2align 2"]
    absolute = []
    for sym, addr in sorted(targets.items()):
        label = sym
        if sym not in data:
            label += ".original"
            text += [f".globl {sym}", f"{sym}:", " bti c", f" b {label}"]
        absolute += [f".globl {label}", f".set {label}, {addr:#x}"]
    objects = []
    for name, body in (("bindings", text), ("addresses", absolute)):
        path = OUT / (name + ".S")
        path.write_text("\n".join(body) + "\n")
        obj = path.with_suffix(".o")
        subprocess.run([compiler, "-target", TRIPLE, "-isysroot", tree / ".cache/fakeroot", "-c", path, "-o", obj],
                       check=True, env={**os.environ, "TMPDIR": str(OUT)})
        check_object(obj.read_bytes(), name)
        require(obj.read_bytes()[8:12] == (BASE / "PadVirtualUvc.late.o").read_bytes()[8:12], "Subtype mismatch")
        objects.append(obj)
    return objects


def inspect_object(obj):
    raw = obj.read_bytes()
    pos = 32
    commands = []
    for _ in range(struct.unpack_from("<I", raw, 16)[0]):
        cmd, length = struct.unpack_from("<II", raw, pos)
        commands.append((cmd, pos))
        pos += length
    symoff, count, strings, _ = struct.unpack_from("<4I", raw, next(p for c, p in commands if c == 2) + 8)
    names, defined, absolute = [], {}, {}
    for i in range(count):
        idx, kind, value = struct.unpack_from("<IB3xQ", raw, symoff + 16 * i)
        idx += strings
        names.append(raw[idx:raw.index(b"\0", idx)].decode())
        if kind == 0xf:
            defined[value] = names[-1]
        if kind == 3:
            absolute[names[-1]] = value
    relocs = []
    for cmd, pos in commands:
        if cmd != 0x19:
            continue
        for index in range(struct.unpack_from("<I", raw, pos + 64)[0]):
            sec = pos + 72 + 80 * index
            addr, _, off, _, table, size = struct.unpack_from("<QQIIII", raw, sec + 32)
            for i in range(size):
                site, bits = struct.unpack_from("<II", raw, table + i * 8)
                if bits >> 27 & 1:
                    relocs.append((addr + site, bits >> 28, names[bits & 0xffffff], off + site))
    return defined, absolute, relocs


def verify_stubs(obj, functions):
    symbols, _, relocs = inspect_object(obj)
    code = obj.read_bytes()
    branches = {site: (kind, name, off) for site, kind, name, off in relocs}
    found = set()
    for addr, sym in symbols.items():
        if sym not in functions:
            continue
        kind, name, off = branches.get(addr + 4, (None, None, None))
        require((kind, name) == (2, sym + ".original"), f"Wrong branch relocation {sym} -> {name}")
        require(code[off-4:off+4] == bytes.fromhex("5f2403d500000014"), f"Branch stub {name}")
        found.add(sym)
    require(found == functions, "Missing branch stub")
    require(Counter(name for _, _, name, _ in relocs if name.endswith(".original")) ==
            Counter(s + ".original" for s in functions), "Unexpected original relocation")


def usb_relocations(obj, targets):
    raw = obj.read_bytes()
    # Include addends and PAC fields as well as the per-symbol relocation type.
    return Counter((kind, name, raw[off:off + (8 if kind in (0, 11) else 4)])
                   for _, kind, name, off in inspect_object(obj)[2] if name in targets)


def nm(path, flags):
    return set(subprocess.check_output(["llvm-nm", flags, path], text=True).splitlines())


def check_late_hook(obj):
    labels, _, relocs = inspect_object(obj)
    raw = obj.read_bytes()
    refs = [(kind, name, struct.unpack_from("<Q", raw, off)[0])
            for site, kind, name, off in relocs if labels.get(site) == LATE]
    # The arm64e kernel ABI signs void (*)(void) with IA and type 0x4a27.
    require(refs == [(11, "_opd2404_camera_start", 0x80004a2700000000)], "Changed camera callback relocation")
    require(any(line.endswith(") external " + LATE) for line in nm(obj, "-m")),
            "Camera callback must be a strong definition")


def link_board(tree, inputs, stubs, constants, targets, data, remaining, pack):
    from kernel_target import check_object
    from kc_image import Image
    metadata = json.loads((tree.parent / "kernel/kernel.json").read_text())
    native, fileset = Path(metadata["native"]), Path(metadata["output"])
    require(metadata["inputs"]["kernelcache_sha256"] == KC_HASH, "Wrong prelink input")
    raw = fileset.read_bytes()
    require(hashlib.sha256(raw).hexdigest() == metadata["candidate_sha256"], "Fileset changed")
    require(digest(native) == metadata["inputs"]["native_sha256"], "Native image changed")
    host_present = HOST in Image(raw).entries
    require(host_present == (HOST in metadata["closure"]), "USB host closure mismatch")
    public = nm(native, "-gjU")
    private = remaining - public
    require(private <= {f"___ubsan_handle_{op}_overflow_minimal" for op in ("add", "sub", "mul")},
            f"Unexpected nonpublic imports {sorted(private)}")
    flags = subprocess.check_output(["llvm-nm", "-m", native], text=True)
    require(private <= {line.split()[-1] for line in flags.splitlines() if "(was a private external)" in line},
            "Missing private UBSan definition")
    rpmh, camera, uvc = inputs
    duplicate = nm(rpmh, "-gjU")
    require(len(duplicate) == 5 and duplicate <= public, "Missing shared RPMh provider")
    # ld64 -r with absolute definitions can silently retarget branches to symbol
    # zero. Keep addresses.o separate through the final native kernel link.
    obj = OUT / "NX769JCamera.staged.o"
    # Isolate these sections before the board link. The default data section
    # otherwise crosses the next 16 KiB __percpu alignment boundary.
    placement = ["-rename_section", "__DATA", "__data", "__DATA", "__cam_state",
                 "-rename_section", "__TEXT", "__const", "__DATA_CONST", "__cam_tables"] if pack else []
    subprocess.run(["xcrun", "ld", "-r", "-arch", "arm64e", "-platform_version", "ios", "27.0", "27.0",
                    *placement, "-o", obj, camera, uvc, stubs], check=True, env={**os.environ, "TMPDIR": str(OUT)})
    check_object(obj.read_bytes(), obj.name)
    verify_stubs(obj, targets.keys() - data)
    require(usb_relocations(obj, targets) == usb_relocations(uvc, targets), "USB relocations changed")
    require(nm(obj, "-gju") == remaining | duplicate | nm(constants, "-gjU"), "Staged imports changed")
    # The display-only kernel has one weak, null callback. The force-loaded
    # camera archive supplies its authenticated definition in the new link.
    display = tree / "build/native-legacy-display/libNativeLegacyDisplay.late.a"
    require(any(line.endswith(") weak external " + LATE) for line in nm(display, "-m")),
            "Missing weak camera callback in the display archive")
    slots = [int(line.split()[0], 16) for line in flags.splitlines() if line.endswith(" " + LATE)]
    require(len(slots) == 1 and Image(native.read_bytes()).read(slots[0], 8) == bytes(8),
            "Expected a null camera callback in the native baseline")
    check_late_hook(camera)
    check_late_hook(obj)
    require(((nm(obj, "-gjU") | nm(constants, "-gjU")) & public) == {LATE}, "Duplicate native exports")
    require(digest(native) == metadata["inputs"]["native_sha256"], "Native image changed during inspection")
    archive = OUT / "libNX769JCamera.board.a"
    archive.unlink(missing_ok=True)
    subprocess.run(["llvm-ar", "rcs", archive, obj, constants], check=True)
    require(subprocess.check_output(["llvm-ar", "t", archive], text=True).splitlines() ==
            [obj.name, constants.name], "Unexpected board members")
    print(f"Board: {len(remaining & public)} public imports, {len(private)} private externals, "
          f"{len(duplicate)} reused RPMh providers, IOUSBHostFamily retained={host_present}")
    return dict(native_sha256=metadata["inputs"]["native_sha256"], fileset_sha256=metadata["candidate_sha256"],
                host_retained=host_present, public_imports=sorted(remaining & public),
                private_externals=sorted(private), reused_rpmh=sorted(duplicate),
                object_sha256=digest(obj), archive_sha256=digest(archive), packed=pack)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--kernel", required=True, type=Path)
    parser.add_argument("--tree", required=True, type=Path)
    parser.add_argument("--pack", action="store_true", help="place camera sections for the isolated D94AP link")
    args = parser.parse_args()
    tree = args.tree.resolve()
    sys.path[:0] = [str(tree / "kits/XnuPrelink"), str(tree / "scripts")]
    from kernel_target import TRIPLE, check_object
    require(TRIPLE == "arm64e-apple-ios27.0", "Expected arm64e iOS 27")
    OUT.mkdir(exist_ok=True)
    report = OUT / "binding-audit.json"
    report.unlink(missing_ok=True)
    audit = json.loads((BASE / "audit.json").read_text())
    # Rebuilding in a private directory changes object and archive hashes.
    # Pin the reviewed ABI independently, then verify all local binaries.
    abi = {k: v for k, v in audit.items() if k not in ("objects", "archive_sha256")}
    # R34 adds exactly one public import, the board SPMI window shared
    # with the keys worker. Keep the previously reviewed USB and PAC ABI.
    spmi = "_nx769j_spmi_window"
    require(abi["external_imports"].count(spmi) == 1, "Missing or duplicated SPMI window")
    previous = {**abi, "external_imports": [s for s in abi["external_imports"] if s != spmi]}
    require(hashlib.sha256(json.dumps(previous, sort_keys=True).encode()).hexdigest() ==
            "45bb80acf1d6d4f14cfea7d81d8971e3ce2d63043558beeb6f86ef61eece4757", "Changed D94AP camera ABI")
    require(list(audit["objects"]) == ["QcomRpmh.c.o", "PadCamera.cpp.o", "PadVirtualUvc.late.o"] and
            digest(BASE / "libNX769JCamera.a") == audit["archive_sha256"], "Changed unbound archive")
    require(digest(BASE / "uvc-layout.json") == "b6e1c4d43981e3d8d5597006898bc80f51ded520275bc3f63cb5e7ad98228ae5",
            "Expected reviewed D94AP layout")
    layout = json.loads((BASE / "uvc-layout.json").read_text())
    targets, data, evidence = checked_targets(args.kernel, audit, layout)
    inputs = []
    for member, sha in audit["objects"].items():
        obj = (BASE if member == "PadVirtualUvc.late.o" else DRIVER) / member
        require(digest(obj) == sha, f"Changed input {member}")
        check_object(obj.read_bytes(), member)
        inputs.append(obj)
    compiler = json.loads((BASE / "PadVirtualUvc-compile-command.json").read_text())[0]
    stubs, constants = assemble(targets, data, compiler, tree)
    functions = targets.keys() - data
    verify_stubs(stubs, functions)
    actual = inspect_object(constants)[1]
    require(actual == {(k if k in data else k + ".original"): v for k, v in targets.items()}, "Absolute values")
    _, _, relocs = inspect_object(inputs[-1])
    uses = Counter()
    referenced = set()
    for _, kind, sym, _ in relocs:
        if sym in targets:
            require(kind in ((0, 5, 6) if sym in data else (2, 11)), f"Unexpected relocation {sym}")
            uses[kind] += 1
            referenced.add(sym)
    require(referenced == set(targets), "Missing USB relocation")
    archive = OUT / "libNX769JCamera.a"
    archive.unlink(missing_ok=True)
    subprocess.run(["llvm-ar", "rcs", archive, *inputs, stubs, constants], check=True)
    table = subprocess.check_output(["llvm-nm", "-g", archive], text=True)
    imports, exports = set(), set()
    for row in table.splitlines():
        fields = row.split()
        if len(fields) >= 2:
            (imports if fields[-2] == "U" else exports).add(fields[-1])
    remaining = imports - exports
    require(remaining == set(audit["external_imports"]) - set(targets), "Archive import mismatch")
    result = dict(kernelcache_sha256=KC_HASH, target=TRIPLE, archive_sha256=digest(archive),
                  targets={k: hex(v) for k, v in targets.items()}, evidence=evidence, relocation_types=dict(uses),
                  branch_stubs=len(functions), class_data=sorted(data), remaining=sorted(remaining), kernel_linked=False,
                  board=link_board(tree, inputs, stubs, constants, targets, data, remaining, args.pack))
    report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"{len(targets)} bindings, {len(functions)} stubs, {sum(uses.values())} USB relocations, "
          f"{len(remaining)} external imports, SHA-256 {digest(archive)}")


if __name__ == "__main__":
    main()
