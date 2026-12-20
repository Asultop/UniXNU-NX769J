"""Replay the published NX789J frontend deltas on a prepared NX769J G1 tree.

NX789J's GPU35 build uses a private pre-G27 tree and a GPU28 Rust archive.
Select the compatible hunks from the pinned public series and build Rust locally.
GPU35 here names the frontend port, not a byte-identical RedwoodMetal binary.
"""
import hashlib
from pathlib import Path
import re
import subprocess
import sys


REF = Path(sys.argv[1])
AM = Path("AdrenoMetal-a4f768f6")
MVK = Path("metal2vulkan-87a869f7")
FRONTEND = "NativeBridgeMetalFrontend.mm"
TEXTURE = "metal2vulkan/crates/metal2vulkan-runtime/src/texture.rs"
PLUGIN = "g1-RedwoodMetalPlugin.mm"

# G9 replaces the G1 frontend diff relative to a4f768f6. G20r3 includes G20r2.
# G26 and the archive/primer changes need the reference cache and primelist.
SERIES = [
    "g9-adrenometal-srgb-rt.patch",
    "g10-m2v-lenient-attachment-usage.patch",
    "g11-m2v-fetched-att-f1a.patch",
    "g20r3-v58-adrenometal-sys-archive.patch",
    *(f"g{i}-v58-adrenometal.patch" for i in range(21, 26)),
    *(f"g{i}-v58-frontend.patch" for i in range(29, 36)),
]

# These hunk numbers refer only to the exact source digest checked below.
# G10/11's helper functions and tests are appended to texture.rs because the
# reference tree has different adjacent code. G25/32/34 are rebased separately.
OMIT = {
    ("g10", PLUGIN): {2},
    ("g20r3", FRONTEND): {2, 7},
    ("g21", FRONTEND): {1, 3, 4, 5, 6, 9, 10},
    ("g25", FRONTEND): {5},
    ("g30", FRONTEND): {5},
    ("g32", FRONTEND): {2},
    ("g34", FRONTEND): {3},
}


def apply_patch(directory, patch, *options):
    subprocess.run(["git", "-C", str(directory), "apply", "--whitespace=nowarn", *options],
                   input=patch.encode(), check=True)


def replay(name, patch):
    stage = name.split("-")[0]
    for part in re.split(r"(?m)^--- a/", patch)[1:]:
        filename = part.splitlines()[0]
        if filename in ("bridge/NativeMetalArchive.rs", "PrimeShaders.h",
                        "AdrenoMetal/bridge/NativeMetalObjects.rs"):
            continue
        directory = AM
        if filename.startswith("metal2vulkan/"):
            directory = MVK
        elif filename == PLUGIN:
            directory = Path("build")
        local = filename.removeprefix("metal2vulkan/")
        body = part.split("\ndiff --git ")[0].split("\n@@ ")[1:]
        selected = f"--- a/{local}\n+++ b/{local}\n"
        for number, hunk in enumerate(body, 1):
            if number in OMIT.get((stage, filename), ()):
                continue
            if filename == TEXTURE and number >= (2 if stage == "g10" else 6):
                lines = [line[1:] for line in hunk.splitlines() if line.startswith("+")]
                with (directory / local).open("ab") as out:
                    out.write(("\n" + "\n".join(lines) + "\n").encode())
                continue
            selected += "@@ " + hunk.rstrip("\n") + "\n"
        if "\n@@ " in selected:
            apply_patch(directory, selected)


patches = [(REF / name).read_bytes().replace(b"\r\n", b"\n") for name in SERIES]
digest = hashlib.sha256(b"".join(patches)).hexdigest()
if digest != "95ac833a2baa376c5e09e88d15a2b99e557ab5f99dd11b147e6825790bee20f0":
    raise SystemExit(f"unexpected GPU35 series hash {digest}")
apply_patch(AM, Path("build/g1-adrenometal-nx789j.patch").read_text(), "-R", "--include=" + FRONTEND)
for name, patch in zip(SERIES, patches):
    replay(name, patch.decode())
