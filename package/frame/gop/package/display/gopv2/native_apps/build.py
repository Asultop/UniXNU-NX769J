#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage a single signed NativeMetal generation with stock XNU environment handling."""
import argparse
import json
from pathlib import Path
import runpy
import tempfile

HERE = Path(__file__).resolve().parent
CLIENT = runpy.run_path(str(HERE.parent / "native_client/pair.py"))
BASE = runpy.run_path(str(HERE.parent / "upstream_apps/build.py"))
need, read = CLIENT["need"], CLIENT["read"]
digest, verify_tree = BASE["digest"], BASE["verify_tree"]
PARENT = "8ee161e54df074865e65f80153545a5ed2253d3eb2ac1eda532912e3a6a3d070"
PAIR = "f6dafc13605e3a275830f6e52cbb7496189c0b6a3154199b1918a909600792c6"
PLUGIN = "1a3da7c1b8930d9a57e45ff9bd6d89d0557ff48580ea7c0e34b7ca885a7d3379"
DIRECT = "917e427c3655abe50860e6f60da0e974b0bcc5c57c2ef845906f08581f93ab93"
ICONS = "970de8c9d0b5a9e1364d3ad6233b4b8cbde2f0d0e77e542c6037c651f7a98866"
CLEAN = "961f20f8f6503406137cafd0368be2b93e67d64f53ee81175fc57b30e8c8da11"
EXEC = "bsd/kern/kern_exec.c"
HEADER = BASE["KERN"] + BASE["HEADER"]
DIRECTORY = "/private/var/ngpu/p-" + PLUGIN[:24]


def stock_exec(source, icons):
    # The single removal hunk in Direct restores the exact environment loop
    # of XNU 12377.121.6, bsd/kern/kern_exec.c blob 2467b24045cd8ce0b960723273c495519b2169ae.
    patch = read(HERE, "kern_exec.patch", 8192)
    need(digest(patch) == DIRECT and digest(icons) == ICONS, "Wrong Direct removal inputs")
    hunk = patch.splitlines(keepends=True)[3:]
    before = b"".join(line[1:] for line in hunk)
    stock = b"".join(line[1:] for line in hunk if line.startswith(b" "))
    need(digest(stock) == "873c17e4a67023263b5297fba853c7c959365dc3700f593e072d43937f680822"
         and icons.count(before) == 1, "Expected the original XNU context")
    # Start with the creation-capable view. It never contained the icon override.
    # Require independent equivalence with the exact Direct hunk on the later view.
    start = source.index(b"\t/* Set SDR preferences before QuartzCore")
    end = source.index(b"\t/* Now, get the environment */", start)
    clean = source[:start] + source[end:]
    need(clean == icons.replace(before, stock) and digest(clean) == CLEAN,
         "Unrelated kernel change or incomplete removal")
    return clean


MAPPED = ("29296ac46f81fa354452b535a546432261b280a73f908c31e916a0fc06388558",
          "3d33f21d73f734bb7c495cef83c070428874e161ad76230dd32b53bf0b509558")


def derive(parent, profile="native36"):
    need(profile in ("native36","native39"), "Unknown generation profile")
    mapped = profile == "native39"
    pair_hash, plugin = MAPPED if mapped else (PAIR,PLUGIN)
    client = BASE["CLIENT"] if mapped else CLIENT
    directory = "/private/var/ngpu/p-" + plugin[:24]
    source = parent / "apps/upstream31"
    baseline = read(source, "source.json", 65536)
    need(digest(baseline) == PARENT, "Expected the creation-capable 18-member view")
    report = CLIENT["decode"](baseline)
    files = verify_tree(source, {"source.json": PARENT, **report["outputs"],
                                **{BASE["KERN"] + n: h for n, h in report["headers"].items()}})
    old = report.pop("upstream31")
    need(report.pop("scanout_arg") == "nx-dpu" and report["pair_sha256"] == BASE["PAIR"] and
         report["versioned"] and not report.get("reuse_only"), "Unexpected installer profile")
    files[EXEC] = stock_exec(files[EXEC], read(parent / "apps/icons34", EXEC))

    # Use the original 17 rows for the immutable on-volume inventory. The
    # previous 18-member bundle is a separate versioned directory.
    original = parent / "apps/composition25"
    raw = read(original, "source.json", 65536)
    need(digest(raw) == BASE["PARENT"], "Unexpected physical profile")
    physical = CLIENT["decode"](raw)
    inventory = read(original, HEADER)
    need(digest(inventory) == physical["headers"][BASE["HEADER"]], "Unexpected physical header")
    build = parent / ("compositor39" if mapped else "compositor36")
    pair = build / "pair"
    need(digest(read(pair, "pair.json", 65536)) == pair_hash, "Unexpected signed pair")
    record = client["verify_pair"](parent / "compositor25/pair", build, pair)
    need(record["plugin_sha256"] == plugin and record["hardware_tested"] is False and
         record["base_pair_sha256"] == physical["pair_sha256"], "Wrong signed generation")
    header, names, info = BASE["emit"](inventory, record, read(pair, "gpuaddon"))
    need(info["directory"] == directory and info["directory"] != old["directory"] and
         directory.encode() not in files[HEADER] and old["directory"].encode() not in header and
         names == report["metal"]["order"] and info["generation"] == old["generation"] and
         info["original_inventory_sha256"] == old["original_inventory_sha256"],
         "Changed inventory, install target or publication scope")
    files[HEADER] = header
    report["headers"][BASE["HEADER"]] = digest(header)
    report["outputs"][EXEC] = digest(files[EXEC])
    info.update(original_source_sha256=info["source_sha256"], source_sha256=PARENT,
                previous_directory=old["directory"], exec_patch_sha256=DIRECT,
                exec_reference_sha256=ICONS, exec_sha256=CLEAN)
    report.update(pair_sha256=pair_hash, plgpu_revision=record["nativemetal_revision"][:8],
                  **{profile:info}, reuse_only=False, injected_environment=False,
                  metal=dict(receipt=record, order=names,
                             pages={k: record[k + "_pages"] for k in ("plugin", "vktest")}))
    files["source.json"] = (json.dumps(report, indent=2) + "\n").encode()
    return files, report


def bind(app, verify=False):
    app = Path(app).absolute()
    need(app.name in ("native36","native39") and app.parent.name == "apps" and not app.is_symlink() and
         app == app.resolve() and app.parent.is_dir(), "Expected a dedicated native application profile")
    need(verify or not app.exists(), "Select --check for an existing profile")
    files, report = derive(app.parents[1],app.name)
    hashes = {name: digest(data) for name, data in files.items()}
    if not verify:
        with tempfile.TemporaryDirectory(dir=app.parent) as tmp:
            staged = Path(tmp) / "sources"
            for name, data in files.items():
                path = staged / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_bytes(data)
            verify_tree(staged, hashes)
            need(not app.exists() and not app.is_symlink(), "Destination appeared")
            staged.rename(app)
    verify_tree(app, hashes)
    return report


def check(app):
    """Reconstruct, verify and return the recorded application inputs."""
    return bind(app, True)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--app", type=Path, required=True)
    cli.add_argument("--check", action="store_true")
    args = cli.parse_args()
    result = bind(args.app, args.check)
    print("PASS", result["plgpu_revision"], result[args.app.name]["directory"],
          result[args.app.name]["generation_bytes"], digest(read(args.app, "source.json")))
