#!/usr/bin/env python3
"""Host tests for Frame SDK staging and candidate binding. No firmware required."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
KIT = runpy.run_path(str(HERE / "nx769j-frame.py"))
MENU = runpy.run_path(str(HERE / "verify-nx769j-frame-menu.py"))


class FrameKit(unittest.TestCase):
    def test_paths(self):
        data = KIT["read"](KIT["MANIFEST"])
        targets = {}
        for key, expected in data["inputs"].items():
            p = KIT["absolute"](key)
            self.assertNotIn(p, targets, key)
            targets[p] = key
            self.assertEqual(len(bytes.fromhex(expected)), 32)
            self.assertNotIn(".git", p.parts)
            self.assertFalse(p.is_relative_to(KIT["CORE"]))
            self.assertFalse(p.is_relative_to(KIT["OBJ"]) and p.suffix in (".o", ".cpo")
                             and p.name != "lastkernelconstructor.o")
        for key, src in data["sources"].items():
            p = KIT["absolute"](key)
            self.assertNotIn(p, targets)
            self.assertTrue((KIT["BOARD"] / src).is_file(), src)
        for src in data["board"]:
            self.assertTrue((KIT["BOARD"] / src).is_file(), src)
        self.assertTrue(all(0 <= i < 1067 for i in data["block_slots"]))
        self.assertEqual(len(data["core"]), 7)
        self.assertEqual([key for p, key in targets.items() if p.name == "boot.img"],
                         ["data/r136-r103-ufs/candidate/boot.img"])

    def test_path_escape(self):
        for key in ("base/../../other", "data//tmp/other", "out/", "out/./file",
                    "tree/C:/elsewhere", "tree/C:relative", r"data/\other", "unknown/name"):
            with self.subTest(key=key), self.assertRaises(ValueError):
                KIT["absolute"](key)

    def test_changed_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            src = folder / "tree/header"
            src.parent.mkdir()
            src.write_bytes(b"expected")
            spec = {"inputs": {"tree/header": KIT["digest"](src)}, "core": {}}
            KIT["verify"](folder, spec)
            src.write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError, "header"):
                KIT["verify"](folder, spec)
            src.unlink()
            with self.assertRaisesRegex(ValueError, "header"):
                KIT["verify"](folder, spec)

    def test_binding(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            for sub in ("release", "candidate"):
                (folder / sub).mkdir()
            release, dest = folder / "release", folder / "candidate"
            def put(path, data):
                path.write_text(json.dumps(data))
                return KIT["digest"](path)

            boot = dest / "boot.img"
            with boot.open("wb") as stream:
                stream.truncate(96 << 20)
            libs = {f"lib{i}.a": str(i) for i in range(14)}
            libs["libNativeLegacyDisplay.late.a"] = "panel"
            link = put(release / "frame-link.json",
                       dict(variant="frame-10", archives=libs, native="native"))
            image = release / "kernel.macho"
            image.write_bytes(b"unit")
            kernel = KIT["digest"](image)
            frame = put(release / "frame.json", dict(profile=KIT["PROFILE"], native="native",
                                                     output=kernel, link=link))
            report = dict(frame_sha256=frame, output_sha256=KIT["digest"](boot),
                          os_profile=KIT["PROFILE"], payload_kernel_sha256=kernel,
                          native_link=dict(native_sha256="native", archives=libs),
                          graphics=dict(pair=dict(plugin_sha256="plugin")))
            put(dest / "repack.json", report)
            self.assertEqual(MENU["bind"](folder), ("panel", "plugin"))
            image.write_bytes(b"other")
            with self.assertRaisesRegex(ValueError, "kernel"):
                MENU["bind"](folder)
            image.write_bytes(b"unit")
            libs["libNativeLegacyDisplay.late.a"] = "other"
            put(dest / "repack.json", report)
            with self.assertRaisesRegex(ValueError, "archive"):
                MENU["bind"](folder)
            boot.write_bytes(b"invalid")
            with self.assertRaisesRegex(ValueError, "boot"):
                MENU["bind"](folder)


if __name__ == "__main__":
    unittest.main()
