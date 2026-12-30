"""Check the application namespace at the linked arm64e and receipt boundaries."""
from pathlib import Path
import runpy
import struct
import unittest
from unittest.mock import patch

BUILD = runpy.run_path(str(Path(__file__).with_name("build-nx769j-resident-image.py")))
GUARD = BUILD["check_app_namespace"]
HELPERS = BUILD["APP_NS_HELPERS"]
BASE = 0x100000000
UNION = b"NX769J apps union="
ALIAS = (b"NX769J APPNS names=", b"NX769J APPNS native=", b"NX769J APPDIR bundles=",
         b"NX769J COLDAPP vget=", b"NX769J HFSX preboot reuse status=")
PHYSICAL = b"NX769J HFSX LUN0 first="
ARCHIVE = b"NX769J LS archive ready="
STORE = b"com.apple.LaunchServices-33554481-v2.csstore\0"
SECOND = b".nx769j-r281-" + STORE
PIN = bytes.fromhex("8b2cb00187fd25a3b65222f8da242d218ba8bdbab8684bb020759e246457e08d")
VOLUME = ["nx-owner-disk=1", "nx-hfs-hi=0x145e1624", "nx-hfs-lo=0x85db3cbd"]


def fixture():
    symbols = {name: [BASE + 16*i] for i, name in enumerate((
        b"_apfs_mount_common", b"_nx769j_d94_runtime", b"_nx769j_app_directory",
        b"_nx769j_app_pages", *HELPERS))}
    text = bytearray(112)
    for offset, target in ((0, 96), (16, 64), (20, 32), (32, 64), (48, 80)):
        struct.pack_into("<I", text, offset, 0x94000000 | ((target-offset)//4))
    return bytes(text), [(BASE, len(text), 0, len(text), 5)], symbols


def physical_fixture(archive):
    text, _, symbols = fixture()
    text = bytearray(text + bytes(32))
    symbols[b"_nx769j_hfs_physical_active"] = [BASE + 128]
    const = b"\0".join((*ALIAS, PHYSICAL)) + b"\0"
    if archive:
        symbols[b"_nx769j_ls_archive"] = [BASE + 112]
        for offset, target in ((24, 112), (112, 128)):
            struct.pack_into("<I", text, offset, 0x94000000 | ((target-offset)//4))
        const += ARCHIVE + b"\0" + SECOND + PIN
    segments = [(BASE, len(text), 0, len(text), 5),
                (BASE + 4096, len(const), len(text), len(const), 1)]
    return bytes(text + const), segments, symbols


class NamespaceBinding(unittest.TestCase):
    def test_exclusive_markers_and_entrypoints(self):
        text, segments, symbols = fixture()
        code = text + b"\0".join(ALIAS)
        GUARD(code, segments, symbols, "alias")
        GUARD(UNION, segments, {}, "bind")
        for name in HELPERS:
            for overrides in ([], [BASE+len(text)], [BASE+1], symbols[name]*2):
                bad = dict(symbols)
                bad[name] = overrides
                with self.subTest(name=name, overrides=overrides), self.assertRaises(ValueError):
                    GUARD(code, segments, bad, "alias")
            with self.assertRaises(ValueError):
                GUARD(UNION, segments, {name: symbols[name]}, "bind")
        for marker in ALIAS:
            for bad in (code.replace(marker, b""), code + marker):
                with self.assertRaises(ValueError):
                    GUARD(bad, segments, symbols, "alias")
        for bad in ("alias", "bind"):
            with self.assertRaises(ValueError):
                GUARD(code + UNION, segments, symbols, bad)
        with self.assertRaises(ValueError):
            GUARD(code, [(BASE,len(text),0,len(text),3)], symbols, "alias")

    def test_disconnected_implementations(self):
        text, segments, symbols = fixture()
        for offset in (0, 16, 20, 32, 48):
            broken = bytearray(text + b"\0".join(ALIAS))
            struct.pack_into("<I", broken, offset, 0xd503201f)
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, "namespace call"):
                GUARD(bytes(broken), segments, symbols, "alias")

    def test_legacy_and_mixed_receipts(self):
        check = BUILD["check_namespace_record"]
        check({}, "bind")
        check({"app_namespace": "alias"}, "alias")
        for bad in ({}, {"app_namespace": "bind"}, {"app_namespace": None}, {"app_namespace": "1"}):
            with self.assertRaises(ValueError):
                check(bad, "alias")
        for bit in (False, True, 0, "1", 2):
            with self.assertRaises(ValueError):
                check({"app_namespace": "alias"}, "alias", {"NX769J_APFS_APP_ALIAS": bit})
        for ns in (None, "broken", 0, 1):
            with self.assertRaises(ValueError):
                check({}, ns)
        for mode, slot in (("persistent", 0), ("persistent-ls", 1)):
            inputs = {"app_namespace": "alias", "hfs_mode": mode}
            receipt = {"hfs_mode": mode, "NX769J_HFS_LS_ARCHIVE": slot,
                       "NX769J_LS_R281_SLOT": slot, "NX769J_HFS_SHADOW": 0}
            check(inputs, "alias", receipt)
            for flag, bit in receipt.items():
                for wrong in (None, "shadow-ls") if flag == "hfs_mode" else (1-bit, bool(bit), str(bit)):
                    bad = {**receipt, flag: wrong}
                    with self.subTest(flag=flag, bad=bad), self.assertRaises(ValueError):
                        check(inputs, "alias", bad)

    def test_storage_and_command(self):
        check = BUILD["check_namespace_policy"]
        cmd = ["owner-staged-apps=1", "nx-hfs=1"]
        check("bind", None, cmd[:1])
        check("alias", "shadow", cmd)
        check("alias", "shadow-ls", cmd)
        check("bind", "persistent-ls", cmd)
        for mode in ("persistent", "persistent-ls"):
            check("alias", mode, cmd + VOLUME)
            for field in VOLUME:
                other = [s for s in VOLUME if s != field]
                for bad in (other, other + [field + "0"], VOLUME + [field]):
                    with self.subTest(mode=mode, fields=bad), self.assertRaises(ValueError):
                        check("alias", mode, cmd + bad)
        for mode, fields in ((None, cmd), ("persistent-ls", cmd), ("shadow", cmd[:1]),
                             ("persistent-archive", cmd + VOLUME),
                             ("shadow", cmd + ["staged-apps=1"]), ("shadow", cmd + ["nx-hfs=0"]),
                             ("shadow", cmd + ["owner-staged-apps=1"])):
            with self.assertRaises(ValueError):
                check("alias", mode, fields)

    def test_alias_physical_archive_and_ordinary_are_distinct(self):
        ordinary, segments, symbols = physical_fixture(False)
        GUARD(ordinary, segments, symbols, "alias", "persistent")
        for extra in (ARCHIVE, SECOND, PIN, b".nx769j-" + STORE, b"NX769J LS shadow ready="):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                GUARD(ordinary + extra, segments, symbols, "alias", "persistent")
        with self.assertRaises(ValueError):
            GUARD(ordinary, segments, {**symbols, b"_nx769j_ls_archive": [BASE+112]},
                  "alias", "persistent")
        with self.assertRaises(ValueError):
            GUARD(ordinary, segments, symbols, "alias", "persistent-ls")
        kernel, segments, symbols = physical_fixture(True)
        GUARD(kernel, segments, symbols, "alias", "persistent-ls")
        for mode in (None, "persistent", "shadow-ls", "persistent-archive"):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                GUARD(kernel, segments, symbols, "alias", mode)
        for marker in (PHYSICAL, ARCHIVE, SECOND, PIN):
            for wrong in (kernel.replace(marker, bytes(len(marker))), kernel + marker):
                with self.subTest(marker=marker), self.assertRaises(ValueError):
                    GUARD(wrong, segments, symbols, "alias", "persistent-ls")
        for extra in (b".nx769j-" + STORE, b"NX769J LS shadow ready=", b"physical_writes=disabled",
                      b"NX769J HFSX archive state=", b"NX769J HFSX isolated native session trial"):
            with self.subTest(extra=extra), self.assertRaises(ValueError):
                GUARD(kernel + extra, segments, symbols, "alias", "persistent-ls")
        for invalid in (kernel[:-1]+bytes([kernel[-1] ^ 1]), kernel.replace(SECOND, SECOND[:-1]+b"x")):
            with self.assertRaises(ValueError):
                GUARD(invalid, segments, symbols, "alias", "persistent-ls")
        # A pin appended outside the mapped constants is not part of the guest.
        with self.assertRaises(ValueError):
            GUARD(kernel, segments[:1], symbols, "alias", "persistent-ls")
        with self.assertRaises(ValueError):
            GUARD(kernel, [segments[0], (*segments[1][:-1], 3)], symbols, "alias", "persistent-ls")
        with self.assertRaises(ValueError):
            GUARD(kernel + SECOND[:-1] + b".bak\0", segments, symbols, "alias", "persistent-ls")

    def test_alias_requires_connected_archive_and_physical_transport(self):
        kernel, segments, symbols = physical_fixture(True)
        for offset in (24, 112):
            broken = bytearray(kernel)
            struct.pack_into("<I", broken, offset, 0xd503201f)
            with self.subTest(offset=offset), self.assertRaisesRegex(ValueError, "namespace call"):
                GUARD(bytes(broken), segments, symbols, "alias", "persistent-ls")
        for name in (b"_nx769j_ls_archive", b"_nx769j_hfs_physical_active"):
            for bad in ([], symbols[name] * 2, [BASE+4096]):
                with self.subTest(name=name, bad=bad), self.assertRaises(ValueError):
                    GUARD(kernel, segments, {**symbols, name: bad}, "alias", "persistent-ls")
        with self.assertRaises(ValueError):
            GUARD(kernel, segments, {**symbols, b"_nx769j_hfs_shadow_active": [BASE+136]},
                  "alias", "persistent-ls")

    def test_materialized_binding(self):
        offsets = {"NX_KERNEL_BASE": BASE}
        items = {"kernel": b"example", "cmdline": b"owner-staged-apps=1\0"}
        sha = BUILD["SHA"]
        digest = sha(items["kernel"])
        binding = sha(BUILD["resident_binding"](offsets, items))
        inputs = dict(kernel={"sha256": digest}, members={"kernel": digest},
                      offsets={"NX_KERNEL_BASE": hex(BASE)}, command="owner-staged-apps=1",
                      binding=binding)
        receipt = {"binding_sha256": binding}
        check = BUILD["check_namespace_inputs"]
        with patch.dict(check.__globals__, bind_kernel=lambda *args: offsets):
            check(items, inputs, receipt, "bind")
            for bad in (dict(inputs, kernel={}), dict(inputs, binding="changed"),
                        dict(inputs, offsets={}), dict(inputs, command="staged-apps=1")):
                with self.assertRaises((ValueError, KeyError)):
                    check(items, bad, receipt, "bind")
            with self.assertRaises(ValueError):
                check(dict(items, ramdisk=b"stale"), inputs, receipt, "bind")

    def test_materialized_alias_mode_cannot_be_relabelled(self):
        check = BUILD["check_namespace_inputs"]
        offsets = {"NX_KERNEL_BASE": BASE}
        command = " ".join(["owner-staged-apps=1", "nx-hfs=1", *VOLUME])
        sha = BUILD["SHA"]
        for mode in ("persistent", "persistent-ls"):
            kernel, segments, symbols = physical_fixture(mode == "persistent-ls")
            items = {"kernel": kernel, "cmdline": command.encode() + b"\0"}
            binding = sha(BUILD["resident_binding"](offsets, items))
            inputs = dict(kernel={"sha256": sha(kernel)}, members={"kernel": sha(kernel)},
                          offsets={"NX_KERNEL_BASE": hex(BASE)}, command=command, binding=binding,
                          app_namespace="alias", hfs_mode=mode)
            receipt = {"binding_sha256": binding}

            def link(blob, namespace, requested=None):
                GUARD(blob, segments, symbols, namespace, requested)
                return offsets

            with patch.dict(check.__globals__, bind_kernel=link):
                check(items, inputs, receipt, "alias")
                for bad in [None, *BUILD["HFS_MODES"]]:
                    if bad == mode:
                        continue
                    with self.subTest(mode=mode, bad=bad), self.assertRaises(ValueError):
                        check(items, dict(inputs, hfs_mode=bad), receipt, "alias")


if __name__ == "__main__":
    unittest.main()
