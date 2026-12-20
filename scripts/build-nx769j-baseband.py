#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build isolated NX769J QRTR/QMI objects against a completed 24A446 XNU tree."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = (ROOT / "kits/nx769j/baseband" if (ROOT / "kits/nx769j/baseband").is_dir()
           else ROOT / "package/baseband")
PROFILE = "ios-27.0.1-24A446"
TRIPLE = "arm64e-apple-ios27.0"
EXPORTS = {
    "Nx769jBaseband": "nx769j_baseband_sm8650 nx769j_baseband_contract_valid "
                      "nx769j_baseband_stage_name nx769j_baseband_stage_follows "
                      "nx769j_mpss_inventory nx769j_mpss_stage nx769j_mpss_observe nx769j_mpss_snapshot",
    "Nx769jMpssLink": "nx769j_mpss_link_start nx769j_mpss_link_poll nx769j_mpss_link_stop",
    "redwood_qrtr": "redwood_qrtr_router_start redwood_qrtr_router_stop redwood_qrtr_router_active "
                    "redwood_qrtr_router_receive redwood_qrtr_router_transport redwood_qrtr_router_statistics",
    "redwood_qmi": "redwood_qmi_encode redwood_qmi_decode redwood_qmi_set_transport redwood_qmi_connect "
                   "qmi_handle_init qmi_handle_release qmi_add_lookup qmi_response_type_v01_ei "
                   "qmi_send_request qmi_txn_init qmi_txn_cancel redwood_qmi_txn_wait_ms",
}


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def compile_command(record, source, obj):
    args = record["arguments"]
    targets = {a for a in args if a.startswith("--target=")}
    allowed = {"--target=" + TRIPLE, "--target=" + TRIPLE + ".0"}
    if (not targets or targets - allowed or args.count("-o") != 1 or
            args.count(record["file"]) != 1 or not {"-c", "-mkernel", "KERNEL"} <= set(args)):
        raise SystemExit("Expected an arm64e iOS 27 XNU C compile record")
    # Run in the output directory. Preserve the original relative header search.
    command = [args[0], "-I", str(PACKAGE / "include")]
    remaining = iter(args[1:])
    for arg in remaining:
        if arg == record["file"]:
            command.append(str(source))
        elif arg == "-o":
            next(remaining)
            command.extend(["-o", str(obj)])
        elif arg == "-I":
            command.extend(["-I", str(Path(record["directory"]) / next(remaining))])
        elif arg in ("-MF", "-MJ", "-MT", "-MQ", "-serialize-diagnostics", "--serialize-diagnostics"):
            next(remaining)
        elif arg in ("-MD", "-MMD", "-MP") or arg.startswith((
                "-MF", "-MJ", "-MT", "-MQ", "-W", "--serialize-diagnostics=", "-serialize-diagnostics=")):
            continue
        elif arg == "-Xclang":
            value = next(remaining)
            if not value.startswith("-W"):
                raise SystemExit(f"Unsupported XNU compiler option: -Xclang {value}")
        else:
            command.append(arg)
    command += ["-mgeneral-regs-only", "-Wall", "-Wextra", "-Werror"]
    if "-Wno-missing-designated-field-initializers" in args:
        command.append("-Wno-missing-designated-field-initializers")
    return command


def symbols(path, *, undefined=False, external=True):
    flags = ["-j", "--undefined-only" if undefined else "--defined-only"]
    if external:
        flags.append("-g")
    return set(subprocess.check_output(
        [os.getenv("LLVM_NM", "llvm-nm"), *flags, path], text=True).splitlines())


def compile_objects(tree, work, check_object):
    recipe = tree / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/bsd/DEVELOPMENT/kern_exec.o.json"
    record = json.loads(recipe.read_text().strip().rstrip(","))
    if Path(record["directory"]).resolve() != recipe.parent:
        raise SystemExit("XNU compile record points outside this build")
    objects = []
    for stem in EXPORTS:
        obj = Path(work) / (stem + ".o")
        command = compile_command(record, PACKAGE / (stem + ".c"), obj)
        subprocess.run(command, cwd=work, env={**os.environ, "TMPDIR": str(work)}, check=True)
        check_object(obj.read_bytes(), stem)
        objects.append(obj)
    return objects


def audit(objects, kernel):
    exports, imports = set(), set()
    for obj in objects:
        defined = symbols(obj)
        missing = {"_" + name for name in EXPORTS[obj.stem].split()} - defined
        if missing or defined & exports:
            raise SystemExit(f"{obj.name}: missing {sorted(missing)}, duplicate {sorted(defined & exports)}")
        exports.update(defined)
        imports.update(symbols(obj, undefined=True))
    imports -= exports
    if not {"_msleep", "_wakeup", "_lck_mtx_lock", "_lck_mtx_unlock"} <= imports:
        raise SystemExit("Missing XNU QMI synchronization calls")
    globals_ = symbols(kernel)
    # The RAM configuration already force-loads this exact component.
    # An isolated rebuild is never linked back into the existing kernel.
    integrated = exports <= globals_ and '__ZN7nx_mpss5startEv' in globals_
    if exports & globals_ and not integrated:
        raise SystemExit(f"Duplicate kernel globals: {sorted(exports & globals_)}")
    # The final XNU link localizes some startup and sanitizer helpers. Verify
    # them both in the executable and as external definitions in link inputs.
    private = imports - globals_
    providers = {}
    linked = set((kernel.parent / "link.filelist").read_text().splitlines())
    for name in ("osfmk/DEVELOPMENT/lock_group.o", "osfmk/DEVELOPMENT/zalloc.o",
                 "san/DEVELOPMENT/ubsan_minimal.o"):
        path = kernel.parent / name
        if str(path) in linked:
            for symbol in private & symbols(path):
                providers[symbol] = name
    missing = private - (providers.keys() & symbols(kernel, external=False))
    if missing:
        raise SystemExit(f"Unresolved XNU imports: {sorted(missing)}")
    return {"exports": sorted(exports), "kernel_globals": sorted(imports & globals_), "integrated": integrated,
            "localized_providers": providers}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    tree, out = args.tree.resolve(), args.out.resolve()
    if PROFILE not in tree.parts or out.is_relative_to(tree) or tree.is_relative_to(out):
        raise SystemExit("Supply a built 24A446 tree and a separate output directory")
    profile = tomllib.loads((ROOT / "os-profiles" / PROFILE / "profile.toml").read_text())
    inputs = tree.parent / "xnu-inputs.json"
    revision = json.loads(inputs.read_text())["commit"]
    if revision != profile["os"]["xnu_revision"]:
        raise SystemExit("XNU revision differs from the NX769J profile")
    kernel = tree / profile["kernel"]["prelink"]["kernel"]
    recipe = kernel.parent / "bsd/DEVELOPMENT/kern_exec.o.json"
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(tree / "scripts"))
    os.environ.update(UNIXNU_XNU_ARCH="arm64e", UNIXNU_IOS_VERSION="27.0")
    from kernel_target import check_object

    out.mkdir(parents=True, exist_ok=True)
    report = out / "baseband-build.json"
    report.unlink(missing_ok=True)
    with tempfile.TemporaryDirectory(dir=out) as work:
        objects = compile_objects(tree, work, check_object)
        result = audit(objects, kernel)
        archive = Path(work) / "libNX769JBaseband.a"
        subprocess.run([os.getenv("LLVM_AR", "llvm-ar"), "rcs", archive, *objects], check=True)
        sources = [PACKAGE / (stem + ".c") for stem in EXPORTS]
        sources.extend(PACKAGE.rglob("*.h"))
        result.update(profile=PROFILE, target=TRIPLE, xnu_revision=revision, tree=str(tree),
                      xnu_inputs_sha256=digest(inputs), recipe_sha256=digest(recipe),
                      kernel_sha256=digest(kernel),
                      source_sha256={str(p.relative_to(PACKAGE)): digest(p) for p in sources},
                      output_sha256={p.name: digest(p) for p in [*objects, archive]})
        for path in [*objects, archive]:
            path.replace(out / path.name)
        report.write_text(json.dumps(result, indent=2, sort_keys=True) + "\n")
    print(f"{TRIPLE}: {len(objects)} objects, {len(result['exports'])} exports, "
          f"{len(result['kernel_globals'])} kernel globals, "
          f"{len(result['localized_providers'])} localized providers. {report}")


if __name__ == "__main__":
    main()
