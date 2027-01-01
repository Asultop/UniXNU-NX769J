"""Export the D94AP Data skeleton from verified raw APFS and check a packed seed."""
import argparse
import base64
import hashlib
import json
import plistlib
from pathlib import Path
import runpy
import stat
import subprocess
import tempfile
import uuid

OS_SHA = "4b8719fe44a2b80cba9e108ebcec91b6b8a03a3c3ffe353befce3b100f2e6f25"
INVENTORY_SHA = "49db16a59b3d988a6df3cecf216d5511c983597bdcf3f132ba8eb07b6a973050"
LINK = "db/timezone/localtime"
TARGET = "/var/db/timezone/zoneinfo/US/Pacific"
EMPTY_DIRS = ("keybags", "mobile/tmp", "containers", "containers/Bundle", "containers/Data",
              "containers/Data/System", "containers/Shared", "containers/Shared/SystemGroup",
              "containers/Temp")


def require(condition, message):
    if not condition:
        raise ValueError(message)


def inventory(image, source):
    args = ["-tAPFS", str(image)]
    if source:
        args.extend(["private/var", "-xr!staged_system_apps"])
    listing = subprocess.check_output(["7z", "l", "-slt", *args], text=True)
    entries = {}
    with tempfile.TemporaryDirectory() as folder:
        subprocess.run(["7z", "x", "-o" + folder, *args], check=True, stdout=subprocess.DEVNULL)
        for block in listing.split("\n----------\n", 1)[1].split("\n\n"):
            fields = dict(line.split(" = ", 1) for line in block.splitlines() if " = " in line)
            if not fields:
                continue
            path = Path(fields["Path"])
            relative = path.relative_to("private/var") if source else path
            require(not relative.is_absolute() and ".." not in relative.parts, "Unsafe path")
            name = relative.as_posix()
            if name == ".":
                continue
            mode = fields["Mode"]
            kind = mode[0]
            if relative.parts[0] == ".fseventsd":
                require(not source and ((len(relative.parts) == 1 and kind == "d") or
                        (len(relative.parts) == 2 and kind == "-" and
                         (relative.name == "fseventsd-uuid" or
                          (len(relative.name) == 16 and all(c in "0123456789abcdef" for c in relative.name))))),
                        "Unexpected filesystem event metadata")
                continue
            bits = sum(1 << (8-i) for i, char in enumerate(mode[1:]) if char != "-")
            if mode.endswith("t"):
                bits |= stat.S_ISVTX
            require(kind in "dl-" and name not in entries, "Unexpected object")
            item = dict(kind=kind, mode=bits, uid=int(fields["User ID"]), gid=int(fields["Group ID"]))
            if kind == "l":
                require(name == LINK and fields["Symbolic Link"] == TARGET, "Unexpected symlink")
            if kind == "-":
                file = Path(folder) / path
                require(not file.is_symlink() and file.stat().st_size == int(fields["Size"]), "Bad file")
                item["data"] = base64.b64encode(file.read_bytes()).decode()
            entries[name] = item
    return entries


def encode(entries):
    return json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()


def load_verified(path):
    blob = path.read_bytes()
    require(hashlib.sha256(blob).hexdigest() == INVENTORY_SHA, "Wrong D94AP inventory")
    return json.loads(blob)


def with_display_preferences(source):
    """Keep the core's SDR hints and retain the original locale and languages."""
    result = dict(source)
    for home, owner in (("mobile", 501), ("root", 0)):
        for name in ("backboardd", ".GlobalPreferences"):
            key = home + "/Library/Preferences/" + name + ".plist"
            entry = dict(source.get(key, dict(kind="-", mode=0o644, uid=owner, gid=owner)))
            prefs = plistlib.loads(base64.b64decode(entry["data"])) if "data" in entry else {}
            prefs.update(CAEnableDeepFramebuffer=False, CAEnableFramebufferCompression=False,
                         CAEnableIOSurfaceCompression=False)
            entry["data"] = base64.b64encode(plistlib.dumps(prefs, fmt=plistlib.FMT_BINARY)).decode()
            result[key] = entry
    return result


def first_install(source, *, skip_setup=True, display_test=False):
    require(not display_test or skip_setup, "Display test requires the setup-skip seed")
    result = with_display_preferences(source)
    if skip_setup:
        # Mirror the setup UI keys only. Migration and watchdog policy remain OS-owned.
        preferences = {
            "com.apple.purplebuddy": dict(SetupDone=True, SetupFinishedAllSteps=True,
                                          SetupVersion=11, daemonizeNeedsToRun=False),
            "com.apple.purplebuddy.notbackedup": dict.fromkeys((
                "ShouldRunDiagnosticsMiniBuddy", "ShouldRunHSA2MiniBuddy",
                "ShouldRunKeychainSyncMiniBuddy", "ShouldRunMesaMiniBuddy",
                "ShouldRunPaymentMiniBuddy", "ShouldRunStandardMiniBuddy", "SilentICDPUpgrade"), False),
            "com.apple.managedconfiguration.notbackedup":
                dict(LockdownActivationIndicatesCloudConfigurationAvailable=False),
            "com.apple.springboard": dict(MCForceShowCloudConfigurationUI=False),
        }
        # The optional volatile display experiment uses UniXNU's three
        # no-auto-dim keys only. Retain the normal watchdog and migration.
        if display_test:
            preferences["com.apple.springboard"].update(
                SBDisableAutoDim=True, SBDontDimOrLockOnAC=True, SBDisableIdleSleep=True)
        for name, values in preferences.items():
            key = "mobile/Library/Preferences/" + name + ".plist"
            require(key not in result, "Unexpected setup preferences in OS")
            data = plistlib.dumps(values, fmt=plistlib.FMT_BINARY)
            result[key] = dict(kind="-", uid=501, gid=501, mode=0o644,
                               data=base64.b64encode(data).decode())
    return result


def check_objects(actual, source, *, skip_setup=True, display_test=False):
    expected = first_install(source, skip_setup=skip_setup, display_test=display_test)
    for name in EMPTY_DIRS:
        owner = 501 if name == "mobile/tmp" else 0
        expected[name] = dict(kind="d", mode=0o755, uid=owner, gid=owner)
    require(actual.keys() == expected.keys(), "Unexpected or missing Data objects")
    for name, spec in expected.items():
        require(actual[name] == spec, "Mismatch at " + name)


def check_uuid(extents, config, header):
    ids = {uuid.UUID(bytes=bytes(data[i + 240:i + 256]))
           for _, data in extents for i in range(0, len(data), 4096) if data[i+32:i+36] == b"APSB"}
    require(len(ids) == 1 and next(iter(ids)).int, "Expected one nonzero APFS volume UUID")
    value = str(ids.pop()).upper()
    for path, prefix in ((config, "CONFIG_XNU_OWNER_DATA_VOLUME_UUID="),
                         (header, "#define XNU_OWNER_DATA_VOLUME_UUID ")):
        if path is not None:
            require([s for s in path.read_text().splitlines() if s.startswith(prefix)] ==
                    [prefix + '"' + value + '"'], "UUID mismatch in " + path.name)
    return value


def check_seed(tree, seed, expected, config=None, *, skip_setup=True, display_test=False):
    regions = runpy.run_path(str(tree / "drivers/DarwinBoot/Test/packed_ramdisk.py"))["regions"]
    size, extents = regions(seed.read_bytes())
    require(size == 16 << 30, "Wrong capacity")
    header = tree / "build/xnu/owner-data-volume.h" if config else None
    volume = check_uuid(extents, config, header)
    with tempfile.TemporaryDirectory() as folder:
        image = Path(folder) / "data.apfs"
        with image.open("xb") as disk:
            disk.truncate(size)
            for offset, data in extents:
                disk.seek(offset)
                disk.write(data)
        actual = inventory(image, False)
    check_objects(actual, expected, skip_setup=skip_setup, display_test=display_test)
    return len(actual), volume


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--os", type=Path)
    group.add_argument("--seed", type=Path)
    parser.add_argument("--tree", type=Path)
    parser.add_argument("--config", type=Path, help="Also verify the build configuration and generated header")
    parser.add_argument("--display-test", action="store_true", help="Expect the volatile no-auto-dim test settings")
    parser.add_argument("--trial30", action="store_true", help="Check the historical pre-OOBE-skip control")
    args = parser.parse_args()
    if args.os:
        with args.os.open("rb") as f:
            require(hashlib.file_digest(f, "sha256").hexdigest() == OS_SHA, "Wrong raw OS image")
        blob = encode(inventory(args.os, True))
        require(hashlib.sha256(blob).hexdigest() == INVENTORY_SHA, "Unexpected source inventory")
        with args.inventory.open("xb") as target:
            target.write(blob)
    else:
        if not args.tree:
            parser.error("--seed requires --tree")
        expected = load_verified(args.inventory)
        count, volume = check_seed(args.tree, args.seed, expected, args.config, skip_setup=not args.trial30,
                                   display_test=args.display_test)
        print("PASS source objects", len(expected), "total", count, "volume", volume)


if __name__ == "__main__":
    main()
