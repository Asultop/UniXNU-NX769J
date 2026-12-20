"""Check the NativeMetal image transition and preserved R54 assets."""
import lzma
import os
import struct
import tempfile
from pathlib import Path
import runpy
import unittest


M = runpy.run_path(str(Path(__file__).with_name("build-nx769j-native-image.py")))


def archive(*records):
    body = b"".join(M["inline"](name, 0o644, data) for name, data in records)
    return struct.pack("<8sIIQ", b"NGPUADD2", len(records), 0, len(body) + 24) + body


class NativeImage(unittest.TestCase):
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

    def test_measured_panel_request(self):
        edit = M["panel_menu"]
        menu = b'args = "a vsync=60 dpu-scanout=2"\n'
        kernel = b"NX769J PANEL paired target=120 result=%s NX769J SHOT1 nx769j-quiet"
        expected = menu.replace(b"vsync=60", b"vsync=120")
        expected = expected.replace(b'dpu-scanout=2"', b'dpu-scanout=2 nx769j-shot=1"')
        self.assertEqual(edit(menu, 60, None), menu)
        self.assertEqual(edit(menu, 120, kernel), expected)
        self.assertEqual(M["add_boot_tokens"](edit(menu, 120, kernel), [b" nx769j-shot=1"]),
                         edit(menu, 120, kernel))
        with self.assertRaisesRegex(ValueError, "Conflicting"):
            M["add_boot_tokens"](b'args = " nx769j-shot=0"\n', [b" nx769j-shot=1"])
        packed = b'args = " nx769j-panic-edl=1 nx769j-edl-request=1"\n'
        compact = M["add_diagnostic_tokens"](packed, b"nx769j-quiet")
        self.assertEqual(compact, b'args = " nx769j-panic-edl=1 nx769j-shot=1"\n')
        for text, target, image in ((menu, 90, kernel), (menu, 120, None), (menu, 120, b"old"),
                                    (menu*2, 120, kernel), (menu.replace(b"a ", b"x"*1000+b" "), 120, kernel)):
            with self.assertRaises(ValueError):
                edit(text, target, image)

    def test_reject_unpinned_control(self):
        with self.assertRaises(ValueError):
            M["replace_gpu_module"](b"unrelated", ["11"*20, "22"*20])
        with self.assertRaises(ValueError):
            M["replace_addon"](b"unrelated", {})

    @unittest.skipUnless(os.environ.get("NX769J_NATIVE_BUILD"), "requires signed NativeMetal and R54")
    def test_real_pair(self):
        root = Path(os.environ["NX769J_NATIVE_BUILD"])
        old = Path(os.environ["NX769J_R54"])
        files, ids = M["signed_inputs"](root)
        trust = (old / "owner-trust.bundle").read_bytes()
        modules = M["modules"]
        before, after = modules(trust), modules(M["replace_gpu_module"](trust, ids))
        self.assertEqual(before[:2] + before[3:], after[:2] + after[3:])
        self.assertEqual(len(after[2]), 72)
        with self.assertRaises(ValueError):
            M["replace_gpu_module"](trust, ids[:1]*2)
        addon = (old / "gpuaddon").read_bytes()
        base = M["entries"](addon)
        native = M["entries"](M["replace_addon"](addon, files))
        self.assertEqual(base.keys() - native.keys(), {M["R54_DRIVER"]})
        for key in base.keys() & native.keys():
            if key not in files and key not in (M["PUBLISH"], M["MANIFEST"]):
                self.assertEqual(base[key], native[key], key)
        if os.environ.get("NX769J_NATIVE_CORE"):
            core = Path(os.environ["NX769J_NATIVE_CORE"])
            plugin = M["sheng_plugin"](core, root, files)
            actual = M["entries"](M["replace_addon"](addon, files, plugin))
            native[M["PUBLISH"]] = (0o644, b"1\n")
            self.assertEqual(actual, native)
            changed = dict(files)
            changed[M["PLUGIN"]] = (0o755, b"other")
            with self.assertRaisesRegex(ValueError, "layout or signature"):
                M["sheng_plugin"](core, root, changed)
        mixed = dict(files)
        mixed[M["PLUGIN"]] = base[M["PLUGIN"]]
        with self.assertRaisesRegex(ValueError, "Native addon validation"):
            M["replace_addon"](addon, mixed)


if __name__ == "__main__":
    unittest.main()
