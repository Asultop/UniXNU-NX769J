"""Host tests for the NX769J renderer and scanout experiments."""
from pathlib import Path
import lzma
import plistlib
import runpy
import struct
import tempfile
import unittest
import unittest.mock


M = runpy.run_path(str(Path(__file__).with_name("build-nx769j-metal2vulkan.py")))


def archive(*records):
    body = b"".join(M["GPU"]["inline"](name, 0o644, data) for name, data in records)
    return struct.pack("<8sIIQ", b"NGPUADD2", len(records), 0, len(body) + 24) + body


class RendererTests(unittest.TestCase):
    def test_namer_changes_only_two_timeouts(self):
        tune = M["tune_namer"]
        with self.assertRaisesRegex(ValueError, "stock"):
            tune(b"modified")
        stock = {"Builtin": True, "CFBundleIdentifier": "fixture"}
        data = plistlib.dumps(stock, fmt=plistlib.FMT_BINARY)
        expected = dict(stock, WaitStackTimeout=8.0, WaitQuietTimeout=5.0)
        with unittest.mock.patch.dict(tune.__globals__, NAMER_STOCK=M["sha"](data),
                NAMER_TUNED=M["sha"](plistlib.dumps(expected, fmt=plistlib.FMT_BINARY))):
            self.assertEqual(plistlib.loads(tune(data)), expected)

    def test_darwinboot_must_pin_the_expanded_kernel(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            marker = "NX769J sparse kernel verified".encode("utf-16le")
            loader = b"MZ" + marker + bytes.fromhex("ad" * 32)
            encoded = lzma.compress(loader, format=lzma.FORMAT_ALONE)
            (root / "DarwinBoot.efi").write_bytes(loader)
            (root / "encoded.bin").write_bytes(encoded)
            fd = (bytes(69680) + encoded).ljust(3 << 20, b"\xff")
            (root / "normal.fd").write_bytes(fd)
            self.assertEqual(M["paired_fd"](root, "ad" * 32), fd)
            with self.assertRaisesRegex(ValueError, "does not pin"):
                M["paired_fd"](root, "ed" * 32)
            (root / "normal.fd").write_bytes(bytes(3 << 20))
            with self.assertRaisesRegex(ValueError, "compressed volume"):
                M["paired_fd"](root, "ad" * 32)

    def test_archive(self):
        file = ("bin/example", b"example")
        valid = archive(file)
        self.assertEqual(M["entries"](valid), {file[0]: (0o644, file[1])})
        for bad in (valid[:-1], valid + b"x", archive(file, file),
                    archive(("../escape", b"x")), archive(("/abs", b"x"))):
            with self.assertRaises(ValueError):
                M["entries"](bad)

    def test_keep_clients_probe_and_storage(self):
        old = {key: (0o644, key.encode()) for key in
               ("bin/vktest", "nx769j-xpc-24A446/launchd.plist.sig", "firmware/ath12k/amss.bin",
                M["BUNDLE"] + "Info.plist", "addons/NativeAdrenoMetal.clients")}
        old[M["MANIFEST"]] = 0o644, b"backend AdrenoMetal+metal2vulkan+Turnip\nclients backboardd,@ios-apps\n"
        out = M["update"](old, b"plugin", b"turnip", b"seal")
        for key in old.keys() - {M["MANIFEST"]}:
            self.assertEqual(out[key], old[key])
        self.assertEqual(out[M["TURNIP"]], (0o755, b"turnip"))
        self.assertTrue(out[M["MANIFEST"]][1].endswith(b"clients backboardd,@ios-apps\n"))
        out[M["MANIFEST"]] = 0o644, b"backend other\n"
        with self.assertRaises(ValueError):
            M["update"](out, b"plugin", b"turnip", b"seal")

    def test_only_change_renderer_trust(self):
        plugin = bytes.fromhex("5d69e66b7a754ca0be01cd89243bbd65c7ec9575")
        driver = bytes.fromhex("b0e6d8016d765c8cc0df01ce09c54d5d96cc0763")
        probe = bytes.fromhex("6ac0c1eb2e41391af3023759349db76b6bf07dc7")
        attrs = bytes([2, 0, 0, 0])
        empty = struct.pack("<I16sI", 2, bytes(16), 0)
        gpu = struct.pack("<I16sI", 2, bytes(16), 3) + plugin + attrs + probe + attrs + driver + attrs
        base = struct.pack("<5I", 4, 20, 44, 68, 164) + empty * 2 + gpu + empty
        a, b = "aa" * 20, "01" * 20
        got = M["renderer_trust"](base, [a, b])
        self.assertEqual(got, M["renderer_trust"](base, [b, a]))
        parts = M["modules"](got)
        self.assertEqual(parts[:2] + parts[3:], [empty] * 3)
        self.assertEqual(parts[2][24:], bytes.fromhex(b) + attrs + probe + attrs + bytes.fromhex(a) + attrs)
        for wrong in ([a, a], [a, "01"], [a, probe.hex()]):
            with self.assertRaises(ValueError):
                M["renderer_trust"](base, wrong)

    def test_reject_old_arm64_or_wrong_backend(self):
        for subtype, kind, expected in ((0, 6, 6), (2, 6, 8), (2, 8, 8)):
            header = struct.pack("<8I", 0xfeedfacf, 0x100000c, subtype, kind, 0, 0, 0, 0)
            with self.assertRaises(ValueError):
                M["check_binary"](header + b"vkGetInstanceProcAddr", expected)


if __name__ == "__main__":
    unittest.main()
