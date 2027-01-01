#!/usr/bin/env python3
"""Create a 24A446 first-install Data image on macOS from a pinned OS inventory."""
import argparse
import base64
import os
from pathlib import Path
import plistlib
import runpy
import stat
import subprocess
import sys
import tempfile

from nx769j_apfs_seed import EMPTY_DIRS, first_install, load_verified, require, TARGET


def populate(mount, objects, *, display_test=False):
    os.chown(mount, 0, 0)
    mount.chmod(0o755)
    for name, entry in sorted(first_install(objects, display_test=display_test).items()):
        path = mount / name
        if entry["kind"] == "d":
            path.mkdir()
        elif entry["kind"] == "l":
            path.symlink_to(TARGET)
        else:
            with path.open("xb") as file:
                file.write(base64.b64decode(entry["data"], validate=True))
        os.chown(path, entry["uid"], entry["gid"], follow_symlinks=False)
        if entry["kind"] != "l":
            path.chmod(entry["mode"])
        st = path.lstat()
        require((st.st_uid, st.st_gid) == (entry["uid"], entry["gid"]), "Owner mismatch")
        require(stat.S_ISLNK(st.st_mode) or stat.S_IMODE(st.st_mode) == entry["mode"], "Mode mismatch")
    for name in EMPTY_DIRS:
        (mount / name).mkdir()
        (mount / name).chmod(0o755)
    os.chown(mount / "mobile/tmp", 501, 501)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--tree", type=Path, required=True)
    parser.add_argument("--inventory", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--display-test", action="store_true", help="Keep the display awake for a volatile test")
    args = parser.parse_args()
    objects = load_verified(args.inventory)
    require(sys.platform == "darwin" and os.geteuid() == 0, "Run as root on macOS")
    output = args.output.absolute()
    require(not os.path.lexists(output), "Refusing to replace Data")
    tree = args.tree.resolve()
    pack = runpy.run_path(str(tree / "drivers/DarwinBoot/Test/packed_ramdisk.py"))["pack"]
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp).resolve()
        image, mount, base = work / "seed.cdr", work / "mnt", work / "base.dbr"
        mount.mkdir()
        subprocess.run(["hdiutil", "create", "-size", "32m", "-layout", "NONE", "-fs", "APFS",
                        "-volname", "Data", "-type", "UDTO", image], check=True)
        attach = plistlib.loads(subprocess.check_output(["hdiutil", "attach", "-nobrowse", "-owners",
                                                       "on", "-mountpoint", mount, "-plist", image]))
        device = attach["system-entities"][0]["dev-entry"]
        try:
            info = plistlib.loads(subprocess.check_output(["diskutil", "info", "-plist", mount]))
            require(info["MountPoint"] == str(mount) and info["FilesystemType"] == "apfs" and
                    info["Writable"] and info["GlobalPermissionsEnabled"], "Invalid seed mount")
            populate(mount, objects, display_test=args.display_test)
            print("Checked", len(objects), "source objects, skip_setup=True, UUID", info["VolumeUUID"], flush=True)
        finally:
            subprocess.run(["hdiutil", "detach", device], check=True)
        pack(image, base)
        grown = work / "data.dbr"
        subprocess.run([sys.executable, tree / "scripts/seed-data-grow.py", "--gib", "16", base, grown],
                       check=True)
        os.link(grown, output)


if __name__ == "__main__":
    main()
