"""Check the NativeMetal image transition and preserved R54 assets."""
import os
from pathlib import Path
import runpy
import unittest


M = runpy.run_path(str(Path(__file__).with_name("build-nx769j-native-image.py")))


class NativeImage(unittest.TestCase):
    def test_measured_panel_request(self):
        edit = M["panel_menu"]
        menu = b'args = "a vsync=60 dpu-scanout=2"\n'
        kernel = b"NX769J PANEL paired target=120 result=%s"
        self.assertEqual(edit(menu, 60, None), menu)
        self.assertEqual(edit(menu, 120, kernel), menu.replace(b"vsync=60", b"vsync=120"))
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
        modules = M["board"]["modules"]
        before, after = modules(trust), modules(M["replace_gpu_module"](trust, ids))
        self.assertEqual(before[:2] + before[3:], after[:2] + after[3:])
        self.assertEqual(len(after[2]), 72)
        with self.assertRaises(ValueError):
            M["replace_gpu_module"](trust, ids[:1]*2)
        addon = (old / "gpuaddon").read_bytes()
        base = M["entries"](addon)
        native = M["entries"](M["replace_addon"](addon, files))
        self.assertEqual(base.keys() - native.keys(), {M["board"]["TURNIP"]})
        for key in base.keys() & native.keys():
            if key not in files and key not in (M["board"]["PUBLISH"], M["board"]["MANIFEST"]):
                self.assertEqual(base[key], native[key], key)
        if os.environ.get("NX769J_NATIVE_CORE"):
            core = Path(os.environ["NX769J_NATIVE_CORE"])
            plugin = M["sheng_plugin"](core, root, files)
            actual = M["entries"](M["replace_addon"](addon, files, plugin))
            native[M["board"]["PUBLISH"]] = (0o644, b"1\n")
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
