#!/usr/bin/env python3
"""Build a 24A446 Frame image in a private Linux mount namespace."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

BOARD = Path(__file__).resolve().parents[1]
MANIFEST = BOARD / "package/frame/inputs.json"
PROFILE = "ios-27.0.1-24A446"
# Original compiler records contain absolute includes, overlays and link order.
# These paths exist only inside the private mount namespace during a build.
HOME = Path("/home/alivn")
OUT = HOME / "unixnu-out"
BASE = OUT / "prelink-revival"
TREE = OUT / "r87-stream-round1/nx769j" / PROFILE / "nx769j_ios27_ram/tree"
OBJ = TREE / "build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837"
CORE = BASE / "core30"
DATA = Path("/mnt/d/Unixnu-build/out")
TOP = Path("/mnt/c/AsulTop")
DEVICE = TOP / "UniXNU-NX769J-DPSK"
GOP = TOP / "UniXNU-NX769J-GopV2"
TOOLS = Path("/opt/unixnu-linux")
ROOTS = dict(tools=TOOLS, tree=TREE, base=BASE, data=DATA, out=OUT, gop=GOP,
             prelink=TOP / "UniXNU-NX769J-Prelink", common=HOME / "unixnu/UniXNU",
             mu=OUT / "r31-tools/Mu_Basecore", deps=OUT / "r285-latch/test-deps")


def run(args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def absolute(key):
    group, rel = key.split("/", 1)
    # Use the same relative slash-separated paths on Linux and Windows.
    check(group in ROOTS and ":" not in rel and "\\" not in rel
          and all(piece not in ("", ".", "..") for piece in rel.split("/")), key)
    return ROOTS[group] / rel


def virtual(root, path):
    return root / path.relative_to("/")


def copy(src, dst):
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(src, dst)
    shutil.copymode(src, dst)


def stage_core(source, target, pins):
    # Detached snapshots keep the upstream Git links verifiable without
    # carrying the developer's remotes, worktree pointers or hooks.
    for name, revision in sorted(pins.items()):
        p = target / name
        p.mkdir(exist_ok=True, parents=True)
        run(["git", "init", "-q", p])
        run(["git", "-C", p, "fetch", "-q", "--no-tags", "--depth=1",
             source / name, revision])
        run(["git", "-C", p, "checkout", "-q", "--detach", revision])


def prepare(kit, spec):
    kit.mkdir(mode=0o700, parents=True, exist_ok=False)
    for key, expected in spec["inputs"].items():
        src = absolute(key)
        check(digest(src) == expected, f"Changed input {src}")
        copy(src, kit / key)
    stage_core(CORE, kit / "core", spec["core"])
    print(f"Prepared {len(spec['inputs'])} private inputs under {kit}")


def verify(kit, spec):
    errors = []
    for key, expected in spec["inputs"].items():
        absolute(key)
        src = kit / key
        if not src.is_file() or digest(src) != expected:
            errors.append(key)
    for name, revision in spec["core"].items():
        folder = kit / "core" / name
        if not (folder / ".git").is_dir():
            errors.append("core/" + name)
            continue
        got = subprocess.check_output(["git", "-C", folder, "rev-parse", "HEAD"], text=True).strip()
        if got != revision:
            errors.append("core/" + name)
        run(["git", "-C", folder, "diff", "--quiet", "--ignore-submodules=all", "HEAD", "--"])
    check(not errors, f"{len(errors)} missing or changed inputs: " + ", ".join(errors[:12]))
    print(f"PASS {len(spec['inputs'])} inputs and {len(spec['core'])} Git revisions", flush=True)


def stage(root, kit, spec):
    for key in spec["inputs"]:
        copy(kit / key, virtual(root, absolute(key)))
    virtual(root, TOOLS / "llvm/bin/clang").symlink_to("clang-24")
    shutil.copytree(kit / "core", virtual(root, CORE), symlinks=True)
    for key, src in spec["sources"].items():
        copy(BOARD / src, virtual(root, absolute(key)))
    for src in spec["board"]:
        copy(BOARD / src, virtual(root, DEVICE / src))
    # Each layer gets a private copy. The SDK and the checkout remain read-only.
    copy(MANIFEST, virtual(root, DEVICE / "package/frame/inputs.json"))


def host_build(kit, dest, jobs, variant, spec):
    verify(kit, spec)
    dest.mkdir(parents=True, exist_ok=False)
    with tempfile.TemporaryDirectory(prefix="nx-frame-", dir="/tmp") as tmp:
        root = Path(tmp)
        stage(root, kit, spec)
        virtual(root, HOME / ".frame-private").touch()
        # The child cannot observe previous /home or /mnt build products.
        cmd = ["unshare", "--user", "--map-root-user", "--mount", "--propagation", "private",
               "sh", "-ec", """
                mount --bind ./opt /opt
                mount --bind ./home /home
                mount --bind ./mnt /mnt
                cd "$1"
                exec /usr/bin/python3 -B scripts/nx769j-frame.py _compile "$2" "$3"
                """, "frame", DEVICE, variant, str(jobs)]
        env = dict(HOME=str(HOME), PATH="/usr/bin:/bin", LC_ALL="C.UTF-8",
                   PYTHONDONTWRITEBYTECODE="1", PYTHONNOUSERSITE="1",
                   PYTHONPATH=f"{GOP}/scripts:{ROOTS['deps']}")
        try:
            with (dest / "build.log").open("wb") as log:
                run(cmd, cwd=root, env=env, stdout=log, stderr=subprocess.STDOUT)
        except subprocess.CalledProcessError:
            log = virtual(root, DATA / "frame/release/uefi/build.log")
            if log.is_file():
                copy(log, dest / "uefi.log")
            print(f"Build failed. See {dest}/build.log", file=sys.stderr)
            raise
        for name in ("release", "candidate"):
            shutil.copytree(virtual(root, DATA / "frame" / name), dest / name)
        shutil.copytree(virtual(root, OUT / "logs"), dest / "logs")
    final = dest / "candidate/boot.img"
    check(digest(final) == read(final.parent / "repack.json")["output_sha256"], "Image copy changed")
    print("PASS", digest(final), final)


def compile_xnu(jobs, blocks):
    link = BASE / "link50"
    extra = [OBJ / name for name in ("version.o", "lastkerneldataconst.o")]
    original = [Path(p) for p in (OBJ / "link.filelist").read_text().splitlines()] + extra
    selected = [Path(p) for p in (link / "link.filelist").read_text().splitlines()] + extra
    check(len(original) == len(set(selected)) == len(selected) == 1069, "Wrong XNU slot count")
    overrides = read(link / "overrides.json")
    logs = OUT / "logs"
    logs.mkdir()

    def compile_one(i):
        p, q = original[i], selected[i]
        record = json.loads(Path(str(p) + ".json").read_text().strip().rstrip(","))
        cwd = Path(record["directory"])
        args = record["arguments"]
        check(cwd.is_relative_to(OBJ) and p.name == q.name and not q.exists(), str(q))
        q.parent.mkdir(parents=True, exist_ok=True)
        extra_steps = []
        if p == q:
            args.append(f"-ffile-prefix-map={TREE}={OUT}/r38/{TREE.relative_to(OUT / 'r87-stream-round1')}")
        elif q.is_relative_to(BASE / "original/objects"):
            if i in blocks:
                args += ["-Xclang", "-fptrauth-block-descriptor-pointers"]
            args += ["-ivfsoverlay", str(BASE / "original/overlay.json"), f"-ffile-prefix-map={TREE}=/unixnu"]
        else:
            override = overrides[q.name]
            check(override["slot"] == i and digest(Path(override["source"])) == override["source_sha256"], q)
            if q.name == "ubc_subr.o":
                startup = read(q.parent / "startup.json")
                args = startup["cmd"]
                extra_steps = [startup["sha2_cmd"], startup["ld"]]
            else:
                args = override["command"]
        check(args[0] == "/opt/unixnu-linux/llvm/bin/clang-24" and "-c" in args, p)
        args[args.index("-o") + 1] = str(q.parent / "ubc-core.o" if extra_steps else q)
        for cmd in [args, *extra_steps]:
            if Path(cmd[0]).name == "ld":
                # ld -r stores the input mtime in the N_OSO debug record.
                # Preserve the reviewed UBC object receipt across build dates.
                epoch = 0x6B334EBC
                os.utime(q.parent / "ubc-core.o", (epoch, epoch))
            proc = subprocess.run(cmd, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            if proc.returncode:
                print(q, proc.stdout.decode(errors="replace")[-3600:], flush=True)
                proc.check_returncode()
        return digest(q)

    with ThreadPoolExecutor(max_workers=jobs) as pool:
        hashes = list(pool.map(compile_one, range(len(selected))))
    (logs / "xnu.json").write_text(json.dumps(dict(zip(map(str, selected), hashes)), indent=2) + "\n")
    print("PASS compiled 1067 XNU link slots and two version objects", flush=True)


def build_private(variant, jobs):
    check(BOARD == DEVICE and (HOME / ".frame-private").is_file(), "Run via the build command")
    compile_xnu(jobs, read(MANIFEST)["block_slots"])
    build = OUT / ("nx769j-frame-10-panel" if variant == "10" else "nx769j-frame-09")
    run([sys.executable, "-B", "scripts/build-nx769j-frame.py", "--frame" + variant, "--out", build])
    pack = [sys.executable, "-B", "scripts/pack-nx769j-frame.py", "--build", build, "--out", DATA / "frame"]
    run(pack)
    run([*pack, "--verify-only"])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    for action in ("prepare", "check", "build"):
        child = actions.add_parser(action)
        child.add_argument("--kit", required=True, type=Path)
        if action == "build":
            child.add_argument("--out", required=True, type=Path)
            child.add_argument("--variant", choices=("09", "10"), default="10")
            child.add_argument("-j", "--jobs", type=int, default=min(12, os.cpu_count() or 1))
    args = parser.parse_args()
    spec = read(MANIFEST)
    kit = args.kit.resolve()
    if args.action == "prepare":
        prepare(kit, spec)
    elif args.action == "check":
        verify(kit, spec)
    else:
        check(args.jobs > 0, "Use a positive job count")
        host_build(kit, args.out.resolve(), args.jobs, args.variant, spec)


if __name__ == "__main__":
    if len(sys.argv) == 4 and sys.argv[1] == "_compile":
        build_private(sys.argv[2], int(sys.argv[3]))
    else:
        main()
