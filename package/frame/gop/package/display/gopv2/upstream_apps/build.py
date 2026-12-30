#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Derive an additive signed graphics generation from the reviewed R408 application sources."""
from argparse import ArgumentParser
from hashlib import sha256
import json
from pathlib import Path
import runpy
import struct
import tempfile

HERE = Path(__file__).resolve().parent
BOARD = HERE.parents[3]
PARENT = "890d057f6fd419480be3abaa2294501d33c92c3087c3aaea16bb46f1a08ac9d6"
PAIR = "e69c22adf4658d9d480fbeac6215066a1ecd303d9423f46c97590d4149b82882"
OLD = "87e558068b922a696931bb2444e322bc3bd14f93a9a2862bb1aec98353f9286c"
MANIFEST = "addons/NativeAdrenoMetal.bundle/gpu-build.json"
HEADER = "Nx769jPrelinkPair.inc"
ADDON = "Nx769jPrelinkAddon.inc"
GEN = "Nx769jPrelinkGeneration.inc"
AIR = "Nx769jPrelinkAirWarm.inc"
KERN = "bsd/kern/"
CLIENT = runpy.run_path(str(HERE.parent / "upstream_client/pair.py"))
need, read = CLIENT["need"], CLIENT["read"]


def digest(data):
    return sha256(data).hexdigest()


def verify_tree(path, expected):
    need(path.is_dir() and not path.is_symlink(), f"Missing source root {path}")
    actual = {}
    for file in path.rglob("*"):
        need(not file.is_symlink(), f"Unexpected link {file}")
        if file.is_dir():
            continue
        need(file.is_file(), f"Unexpected entry {file}")
        name = file.relative_to(path).as_posix()
        need(name in expected, f"Unreviewed file {file}")
        actual[name] = file.read_bytes()
        need(digest(actual[name]) == expected[name], f"Changed source {file}")
    need(set(actual) == set(expected), f"Incomplete tree {path}")
    return actual


def emit(previous, record, addon):
    # nx_old_files refers to the original unversioned physical inventory.
    # None of the earlier p-* overlay directories is an installation target.
    rows = []
    bulk = 0
    selected = []
    extents = []
    entries = CLIENT["decode_addon"](addon)
    need(len(entries) == record["entries"] == 18 and list(entries)[-1] == MANIFEST and
         entries[MANIFEST][0] == 0o644, "Invalid signed bundle shape")
    need(digest(addon) == record["gpuaddon_sha256"] and len(addon) == record["gpuaddon_bytes"],
         "Unexpected compressed graphics addon")
    cursor = 24
    for name, (mode, data, raw) in entries.items():
        length, perm, size, packed = struct.unpack_from("<IIQQ", raw)
        offset = cursor + 24 + ((length + 7) & ~7)
        need(length == len(name) + 1 and perm == mode and size == len(data) and
             cursor + len(raw) == (offset + packed + 7) & ~7 and
             0 < packed <= 0xffffffff and offset + packed <= len(addon) <= 0xffffffff,
             f"Invalid NGPUADD2 extent for {name}")
        extents.append((offset, packed))
        rows.append([name, mode, size, digest(data)])
        if name.startswith("addons/") or name == "bin/vktest":
            selected.append(name)
            bulk += size
        cursor += len(raw)
    need(cursor == len(addon) and len(selected) == 9 and bulk == record["generation_bytes"] <= 20 << 20,
         "Generation exceeds reviewed size or member count")
    directory = "/private/var/ngpu/p-" + record["plugin_sha256"][:24]
    need(directory.encode() not in previous, "Must use a new directory")
    old = previous.split(b"nx_old_files[NX_PRELINK_FILES] = {\n", 1)[1].split(b"\n};", 1)[0]
    old_rows = []
    for line in old.decode("ascii").splitlines():
        name, mode, size, array = line.split(", ", 3)
        name = json.loads(name.split("{ ", 1)[1])
        checksum = bytes(int(x, 16) for x in array.split("}", 1)[0][1:].split(","))
        old_rows.append([name, int(mode, 8), int(size), checksum.hex()])
    need(len(old_rows) == 17 and digest(json.dumps(old_rows, separators=(",", ":")).encode()) == OLD,
         "Unexpected unversioned physical inventory")
    for i, baseline in enumerate(old_rows):
        need(rows[i][:2] == baseline[:2] and (rows[i][0] in selected or rows[i] == baseline),
             f"Changed original member {i}")

    def array(h):
        return "{" + ",".join(f"0x{b:02x}" for b in bytes.fromhex(h)) + "}"

    lines = [
        "// 24A446 verified NGPUADD2 inventory. Offsets are relative to byte zero.",
        "#define NX_PAIR_VERSIONED 1",
        f'#define NX_PAIR_METAL_REV "{record["nativemetal_revision"][:8]}"',
        f'#define NX_PAIR_DIR "{directory}"',
        f'#define NX_PRELINK_ADDON_SIZE {len(addon)}u',
        "#define NX_OLD_FILES 17u",
        "#define NX_PRELINK_FILES 18u",
        f"#define NX_GENERATION_BYTES {bulk}u",
        "static const uint8_t nx_prelink_addon_sha[32] = " + array(record["gpuaddon_sha256"]) + ";",
        "static const uint8_t nx_prelink_plugin_cd[20] = " + array(record["plugin_cdhash"]) + ";",
        "static const uint8_t nx_prelink_probe_cd[20] = " + array(record["vktest_cdhash"]) + ";",
        "static const struct nx_addon_member nx_prelink_files[NX_PRELINK_FILES] = {",
        *(f'\t{{ {json.dumps(n)}, 0{m:o}, {sz}, {array(h)} }},' for n, m, sz, h in rows),
        "};",
        "static const struct nx_addon_member nx_old_files[NX_OLD_FILES] = {",
        old.decode("ascii"),
        "};",
        "struct nx_pair_extent { uint32_t offset, length; };",
        "static const struct nx_pair_extent nx_pair_extents[NX_PRELINK_FILES] = {",
        *(f"\t{{ {offset}u, {length}u }}," for offset, length in extents),
        "};",
    ]
    return ("\n".join(lines) + "\n").encode("ascii"), list(entries), dict(
        source_sha256=PARENT, original_inventory_sha256=OLD, old_files=17, new_files=18,
        directory=directory, generation=selected, generation_bytes=bulk, hardware_tested=False)


def once(src, old, new):
    need(src.count(old) == 1, "Unexpected source context " + old[:55])
    return src.replace(old, new)


def generation(text):
    text = once(text, "{ NX_PAIR_BUNDLE, 3 }", "{ NX_PAIR_BUNDLE, 4 }")
    first = text.index("\t\tif (strcmp(m->name, nx_old_files[i].name)")
    end = text.index("\n\tint error = nx_generation_directory(NX_PAIR_DIR", first)
    return text[:first] + r'''		if (!m->size || !x->length || x->offset >= size || x->length > size - x->offset)
			return EINVAL;
		const bool publish = nx_generation_member(m->name);
		if (i < NX_OLD_FILES) {
			const struct nx_addon_member *old = &nx_old_files[i];
			if (strcmp(m->name, old->name) || m->mode != old->mode) return EINVAL;
			int rc = nx_addon_member_check(old, data, NULL);
			if (rc) return rc;
			if (!publish && (m->size != old->size || memcmp(m->sha, old->sha, 32))) return EAUTH;
		} else if (i != NX_OLD_FILES || !publish || m->mode != 0644 ||
		    strcmp(m->name, "addons/NativeAdrenoMetal.bundle/gpu-build.json")) {
			return EINVAL;
		}
		if (publish) {
			++selected;
			total += m->size;
		}
	}
	if (selected != 9 || total != NX_GENERATION_BYTES || total > 20u * 1024u * 1024u)
		return EINVAL;''' + text[end:]


def derive(parent):
    source = parent / "apps/composition25"
    baseline = read(source, "source.json", 65536)
    need(digest(baseline) == PARENT, "Expected the R408 physical profile")
    report = CLIENT["decode"](baseline)
    files = verify_tree(source, {"source.json": PARENT, **report["outputs"],
                                 **{KERN+n: h for n, h in report["headers"].items()}})
    new = parent / "compositor31"
    record = CLIENT["verify_pair"](parent / "compositor25/pair", new, new / "pair")
    need(digest(read(new / "pair", "pair.json", 65536)) == PAIR and
         record["base_pair_sha256"] == report["pair_sha256"] and
         record["hardware_tested"] is False, "Unexpected signed generation")
    header, names, info = emit(files[KERN+HEADER], record, read(new / "pair", "gpuaddon"))
    need(names[:-1] == report["metal"]["order"], "Member order mismatch")
    files[KERN+HEADER] = header
    files[KERN+GEN] = generation(files[KERN+GEN].decode()).encode()
    addon = files[KERN+ADDON].decode()
    files[KERN+ADDON] = once(addon, "these eight source files", "these nine source files").encode()
    air = files[KERN+AIR].decode()
    air = once(air, "native_gpu_addon_same != 17", "native_gpu_addon_same != (int)NX_PRELINK_FILES")
    air = once(air, "native_gpu_addon_files == 17", "native_gpu_addon_files == (int)NX_PRELINK_FILES")
    files[KERN+AIR] = air.encode()
    for name in (GEN, HEADER, AIR, ADDON):
        report["headers"][name] = digest(files[KERN+name])
    report.update(pair_sha256=PAIR, plgpu_revision=record["nativemetal_revision"][:8],
                  upstream31=info, metal=dict(receipt=record, order=names,
                  pages={k: record[k+"_pages"] for k in ("plugin", "vktest")}))
    files["source.json"] = (json.dumps(report, indent=2) + "\n").encode()
    return files, report


def bind(app, verify):
    app = Path(app).absolute()
    need(app.name == "upstream31" and app.parent.name == "apps" and not app.is_symlink() and
         app == app.resolve() and app.parent.is_dir(), "Expected the dedicated apps/upstream31 directory")
    files, report = derive(app.parents[1])
    inventories = {name: digest(data) for name, data in files.items()}
    if not verify:
        need(not app.exists(), "Select --check to verify an existing profile")
        with tempfile.TemporaryDirectory(dir=app.parent) as tmp:
            work = Path(tmp) / "sources"
            for name, data in files.items():
                out = work / name
                out.parent.mkdir(exist_ok=True, parents=True)
                out.write_bytes(data)
            verify_tree(work, inventories)
            need(not app.exists() and not app.is_symlink(), "Destination appeared")
            work.rename(app)
    verify_tree(app, inventories)
    return report


def check(app):
    """Rebuild the exact expected view in memory and compare all 16 files."""
    return bind(app, True)


if __name__ == "__main__":
    cli = ArgumentParser(description=__doc__)
    cli.add_argument("--app", type=Path, required=True)
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    r = bind(args.app, args.check)
    print("PASS", r["plgpu_revision"], r["upstream31"]["directory"], r["upstream31"]["generation_bytes"],
          digest((args.app / "source.json").read_bytes()))
