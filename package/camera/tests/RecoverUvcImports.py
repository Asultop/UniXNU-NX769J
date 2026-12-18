"""Extend the R22 symbol seed for the isolated D94AP camera prelink only."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import shutil
import struct
import sys
import tempfile
import tomllib

sys.dont_write_bytecode = True
from CheckUvcKernel import HOST, OUT, ROOT, WORK, KC_HASH, check_branches, digest, require

FIXTURE = Path(__file__).with_name("D94apUvcImports.json")
SEED = ROOT / "scripts/data/nx769j-24A446-prelink-name-seed.json"
R22 = "16219e17d409103261d88087ce6cfdffebdc2e61fe1f22df0fa320664c48a100"
INTERNAL_LOG = 0xfffffff00b2966e8


def checked_seed(r22):
    require(digest(r22) == R22 and digest(SEED) ==
            "917b157586477ddda56634db905366ff66961c1c2011e488a4209863e0409965", "R22 provenance changed")
    seed, source = json.loads(SEED.read_text()), json.loads(r22.read_text())
    provenance = seed["provenance"]
    require(source["inputs"]["kernelcache_sha256"] == KC_HASH and
            all(provenance[key] == value for key, value in source["inputs"].items()) and
            provenance["reference_sha256"] == source["reference_sha256"], "Different R22 kernel")
    for group in ("functions", "data"):
        require(all(source[group][key]["name"] == name for key, name in seed[group].items()),
                f"R22 {group} mismatch")
    return seed


def check_log_abi(cache, original, fixups, closure):
    from kc_image import Image
    # The public seven-argument wrapper shifts x0..x6 and adds a zero
    # channel. The second wrapper takes a channel pointer and seven arguments.
    require(struct.unpack("<10I", original.read(0xfffffff00b2966c0, 40)) ==
            (0xd503245f, 0xaa0603e7, 0xaa0503e6, 0xaa0403e5, 0xaa0303e4, 0xaa0203e3,
             0xaa0103e2, 0xaa0003e1, 0x52800000, 0x14000001), "Changed channel-zero wrapper")
    require(fixups[0xfffffff0083bd080][0] == 0xfffffff00b2966c0 and
            fixups[0xfffffff0083bd090][0] == 0xfffffff00b2968f4 and
            not any(t[0] == INTERNAL_LOG for t in fixups.values()), "Unexpected log import")
    for owner in closure:
        if owner not in cache.entries:
            continue
        for segment in Image(cache.data, cache.entries[owner][1]).segments:
            if not segment["filesize"] or segment["name"] not in ("__TEXT_EXEC", "__KLD", "__LAST", "__TEXT_BOOT_EXEC"):
                continue
            code = cache.read(segment["va"], segment["filesize"] & ~3)
            for index, (op,) in enumerate(struct.iter_unpack("<I", code)):
                if op & 0x7c000000 == 0x14000000:
                    delta = ((op & 0x3ffffff) ^ 0x2000000) - 0x2000000
                    require(segment["va"] + (index + delta) * 4 != INTERNAL_LOG, f"Direct eight-argument call by {owner}")


def recover(records, seed, report, cache, native, reference):
    from kc_image import Image
    from fileset_names import external_definitions
    original = Image(cache.data, cache.entries["com.apple.kernel"][1])
    starts = sorted(original.function_starts())
    ends = dict(zip(starts, starts[1:]))
    fixups = cache.fixups()
    check_log_abi(cache, original, fixups, report["closure"])
    definitions = {}
    for image in (native, reference):
        names = external_definitions(image)
        definitions[image] = (names, set(image.function_starts()))
    require(report["collection_slide"] == "0x0" and not report["stubbed"], "Unexpected baseline")
    resolved = {}
    sites = set()
    for row in records:
        key, name = row["original"], row["native_symbol"]
        target = int(key, 16)
        require(key not in seed["functions"] and key not in seed["data"] and row["evidence"] and
                row["sites"] and name not in resolved.values(), f"Duplicate or unsupported record {key}")
        group = "data" if name == "_ecc_panic_physical_address" else "functions"
        if group == "functions":
            size = row["original_size"]
            require(ends.get(target) == target + size and
                    hashlib.sha256(original.read(target, size)).hexdigest() == row["original_sha256"],
                    f"Original function mismatch {key}")
        else:
            require(original.section(target)["name"] == "__common", "ECC address is not common data")
        for image, (names, functions) in definitions.items():
            require(name in names and ((names[name] in functions) if group == "functions" else
                    image.section(names[name])["name"] == "__common"), f"Missing definition {name}")
        for site, owner in row["sites"].items():
            at = int(site, 16)
            slot = Image(cache.data, cache.entries[owner][1])
            require(at not in sites and any(lo <= at < hi for lo, hi in slot.mapped()) and
                    fixups[at][0] == target and report["missing"].get(owner, {}).get(key) == 1,
                    f"Wrong import site {site}")
            sites.add(at)
        # R22 named the internal callee behind two public wrappers. The
        # board matcher selects the unique imported wrapper for each name.
        for old, symbol in seed[group].items():
            if symbol == name:
                require((key, old) in {("0xfffffff00b2474f0", "0xfffffff00b246be4"),
                                       ("0xfffffff00b2966c0", "0xfffffff00b2966e8")} and
                        not any(v[0] == int(old, 16) for v in fixups.values()), f"Ambiguous name {name}")
        seed[group][key] = name
        resolved[key] = name
    require(len(resolved) == 47 and len(sites) == 55, "Incomplete reviewed import set")
    return resolved, definitions[native][0]


def verify_map(mapping, names, addresses):
    require(hex(INTERNAL_LOG) not in mapping["functions"], "Internal eight-argument log target was rebound")
    for key, name in names.items():
        item = mapping["functions"].get(key) or mapping["data"].get(key)
        require(item and int(item["native"], 16) == addresses[name] and not item.get("addend", 0),
                f"Matcher changed {name}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", required=True, type=Path)
    parser.add_argument("--r22", type=Path, default=ROOT / "out/ufs-r20/r22/kernel.map.json")
    parser.add_argument("--verify-only", action="store_true", help="recheck the saved import proof without prelinking")
    args = parser.parse_args()
    tree = args.tree.resolve()
    require("NX769J_CAMERA_WORKSPACE" in os.environ and not WORK.is_relative_to(tree), "Use a private workspace")
    dest = WORK / "recovery"
    dest.mkdir(exist_ok=True)
    baseline = json.loads((WORK / "kernel/camera.json").read_text())
    kernel = WORK / "kernel/camera.native"
    donor = Path(baseline["kernelcache"])
    profile = ROOT / "os-profiles/ios-27.0.1-24A446/profile.toml"
    config = tomllib.loads(profile.read_text())["kernel"]["prelink"]
    reference = tree / config["extra_args"][1]
    require(digest(donor) == KC_HASH and digest(kernel) == baseline["inputs"]["native_sha256"] and
            digest(reference) == baseline["reference_sha256"] and
            digest(profile) == json.loads((WORK / "kernel/link-audit.json").read_text())["profile_sha256"],
            "Run CheckUvcKernel.py with these inputs first")
    seed = checked_seed(args.r22)
    records = json.loads(FIXTURE.read_text())
    tool = runpy.run_path(str(ROOT / config["tool"]))
    pairing = dest / "recovered.map.json"
    extended = dest / "checked-seed.json"
    output = dest / "recovered.macho"
    audit = dest / "recovery-audit.json"
    if args.verify_only:
        sys.path.insert(0, str(tree / "kits/XnuPrelink"))
        from kc_image import Image
        names, addresses = recover(records, seed, baseline, Image(donor.read_bytes()),
                                   Image(kernel.read_bytes()), Image(reference.read_bytes()))
        mapping = json.loads(pairing.read_text())
        require(mapping["inputs"] == baseline["inputs"] and mapping["reference_sha256"] == digest(reference) and
                json.loads(extended.read_text()) == seed, "Saved input drift")
        verify_map(mapping, names, addresses)
        print(f"Verified {len(names)} target addresses, 55 donor slots and the coprocessor log ABI")
        return
    with tempfile.TemporaryDirectory(dir=dest) as folder:
        stage = Path(folder)
        (stage / "build").mkdir()
        for part in ("kits", "patches"):
            (stage / part).symlink_to(tree / part, target_is_directory=True)
        kit = stage / "XnuPrelink"
        shutil.copytree(tree / "kits/XnuPrelink", kit, ignore=shutil.ignore_patterns(".git", "__pycache__"))
        tool["stage_layout"](kit)
        fixture = tool["FIXTURE"]
        shutil.copyfile(tree / "patches/xnuprelink" / fixture, kit / "fixtures" / fixture)
        sys.path.insert(0, str(kit))
        from kc_image import Image
        names, addresses = recover(records, seed, baseline, Image(donor.read_bytes()),
                                   Image(kernel.read_bytes()), Image(reference.read_bytes()))
        for path in (output, output.with_suffix(".json"), audit):
            path.unlink(missing_ok=True)
        extended.write_text(json.dumps(seed, sort_keys=True, indent=1) + "\n")
        mapping = tool["create_seeded_map"](kit, kernel, donor, reference, extended, pairing)
        verify_map(mapping, names, addresses)
        options = ["--kernel", str(kernel), "--prelinked", str(donor), "--fileset-map", str(pairing),
                   "--fileset-reference", str(reference), "--output", str(output), "--slide=" + config["slide"],
                   "--early-security-init", config["early_security_init"]]
        for root in dict.fromkeys([*config["roots"], HOST]):
            options += ["--root", root]
        rc = tool["run"](stage, options)
    result = json.loads(output.with_suffix(".json").read_text())
    require(result["closure"] == baseline["closure"] and result["inputs"] == baseline["inputs"] and
            not result["stubbed"], "Unexpected prelink changes")
    check_branches(result, json.loads((OUT / "binding-audit.json").read_text()))
    expected = {owner: {k: n for k, n in refs.items() if k not in names}
                for owner, refs in baseline["missing"].items()}
    require(result["missing"] == {k: v for k, v in expected.items() if v}, "Unexpected reference changes")
    summary = dict(inputs=result["inputs"], closure=result["closure"], r22_sha256=R22,
                   seed_sha256=digest(SEED), extended_sha256=digest(extended), fixture_sha256=digest(FIXTURE),
                   map_sha256=digest(pairing), recovered=names, remaining=result["missing"],
                   candidate_written=result["candidate_written"], mapping_complete=result["mapping_complete"])
    audit.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"Verified {len(names)} targets across 55 imports. See {audit}")
    require(not rc and result["mapping_complete"] and result["candidate_written"], "Strict camera prelink incomplete")


if __name__ == "__main__":
    main()
