"""Read-only signed build fixtures. All generated pairs stay in temporary directories."""
import json
import os
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import nx769j_metal_pair as pair


OUT = Path("D:/Unixnu-build/out" if os.name == "nt" else "/mnt/d/Unixnu-build/out")
BASE = Path(os.getenv("NX769J_METAL_BASE", OUT / "r245-metal-shadow"))
OLD = BASE / "mac-build/build"
NEW = Path(os.getenv("NX769J_METAL_BUILD", OUT / "r272-metal/mac-build/build"))


class PairGuards(unittest.TestCase):
    def test_duplicate_manifest_keys(self):
        with self.assertRaises(ValueError):
            json.loads('{"outputs":{},"outputs":{}}', object_pairs_hook=pair.unique_object)

    def test_no_input_or_output_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / "guard"
            original.write_bytes(b"keep")
            for path in (root, original, root / "new"):
                with self.assertRaises(ValueError):
                    pair.create_pair(root, root, path)
            self.assertEqual(original.read_bytes(), b"keep")
            self.assertFalse((root / "new").exists())

    def test_short_inputs(self):
        for raw in (b"", bytes(32), struct.pack("<8sIIQ", b"NGPUADD2", 17, 0, 24)):
            with self.assertRaises(ValueError):
                pair.decode_addon(raw)
            with self.assertRaises(ValueError):
                pair.macho(raw, True)


@unittest.skipUnless((OLD / "manifest.json").is_file(), "Supply NX769J_METAL_BASE for R245")
class SignedPair(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.raw = (BASE / "gpuaddon").read_bytes()
        cls.trust = (BASE / "trustcache").read_bytes()
        cls.files = {name: (OLD / "signed" / name).read_bytes() for name in pair.FILES}
        cls.manifest = (OLD / "manifest.json").read_bytes()

    def test_immutable_roundtrip_and_readback(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "pair"
            r = pair.create_pair(BASE, OLD, dest)
            self.assertFalse(r["plugin_changed"] or r["build_vktest_changed"])
            self.assertEqual(r["plugin_pages"], 4432)
            self.assertEqual((dest / "gpuaddon").read_bytes(), self.raw)
            self.assertEqual((dest / "trustcache").read_bytes(), self.trust)
            self.assertEqual(pair.verify_pair(BASE, OLD, dest), r)
            with self.assertRaises(ValueError):
                pair.create_pair(BASE, OLD, dest)
            cache = bytearray(self.trust)
            cache[100] ^= 1
            (dest / "trustcache").write_bytes(cache)
            with self.assertRaisesRegex(ValueError, "differs"):
                pair.verify_pair(BASE, OLD, dest)

    def test_bad_code_pages_layout_and_special_slots(self):
        plugin = self.files[pair.PLUGIN]
        offset, _, _ = pair.macho(plugin, True)
        cd = offset + struct.unpack_from(">I", plugin, offset + 16)[0]
        external = {1: self.files[pair.INFO], 3: self.files[pair.SEAL]}
        for field in (8, 12, 4098, offset-1, offset+12, cd+12, cd+28, cd+32, cd+37, cd+39, -1):
            with self.subTest(field=field), self.assertRaises(ValueError):
                modified = bytearray(plugin)
                modified[field] ^= 1
                pair.signature(modified, True, external)
        for slot in external:
            with self.assertRaisesRegex(ValueError, "special slot"):
                pair.signature(plugin, True, {**external, slot: b"changed"})
        probe = bytearray(self.files["vktest"])
        sig, _, _ = pair.macho(probe, False)
        for i in (2, 3):
            entry = sig + struct.unpack_from(">I", probe, sig + 16 + 8*i)[0]
            probe[entry+8] ^= 1
            with self.assertRaisesRegex(ValueError, "special slot"):
                pair.signature(probe, False, {})
            probe[entry+8] ^= 1

    def test_reject_altered_build_and_bad_base(self):
        original = pair.read_file
        for field in ("gpuaddon", "trustcache", "mac-build/build/manifest.json"):
            with self.subTest(field=field), patch.object(
                    pair, "read_file", side_effect=lambda root, name, *a:
                    b"changed" if name == field else original(root, name, *a)):
                with self.assertRaisesRegex(ValueError, "originals"):
                    pair.assemble(BASE, OLD)
        with self.assertRaisesRegex(ValueError, "Probe"):
            pair.validate({**self.files, "nm-gpubench": b"changed"}, json.loads(self.manifest))
        for key in ("sha256", "bytes", "cdhash"):
            manifest = json.loads(self.manifest)
            manifest["outputs"]["signed/" + pair.PLUGIN][key] = 0
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "Manifest mismatch"):
                pair.validate(self.files, manifest)

    @unittest.skipUnless((NEW / "manifest.json").is_file(), "Supply NX769J_METAL_BUILD for R272")
    def test_real_candidate_preserves_non_plugin_members(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "pair"
            r = pair.create_pair(BASE, NEW, dest)
            self.assertEqual(r, pair.verify_pair(BASE, NEW, dest))
            self.assertTrue(r["plugin_changed"])
            self.assertFalse(r["build_vktest_changed"])
            self.assertEqual(r["plugin_sha256"], "8e3b758a03c0094fc44cc12285b331b70a1df8bd14f7fc1ddd450366d26258de")
            self.assertEqual(r["plugin_cdhash"], "9c8b67500be7b3328ec0249b477c4d51aa9868ec")
            old = pair.decode_addon(self.raw)
            new = pair.decode_addon((dest / "gpuaddon").read_bytes())
            self.assertEqual(list(new), list(old))
            self.assertEqual([k for k in new if new[k][2] != old[k][2]], [pair.ADDON_PATH])
            self.assertEqual(new[pair.ADDON_PATH][1], (NEW / "signed" / pair.PLUGIN).read_bytes())
            trust = (dest / "trustcache").read_bytes()
            self.assertEqual(len(trust), 95012)
            self.assertEqual(trust[:94892] + trust[94964:], self.trust[:94892] + self.trust[94964:])
            self.assertEqual(struct.unpack_from("<I", trust, 94912)[0], 2)
            self.assertEqual([trust[i:i+20].hex() for i in (94916, 94940)],
                             sorted([r["plugin_cdhash"], r["vktest_cdhash"]]))
            self.assertEqual(r["gpuaddon_sha256"], "d0975010b355939a736bcd6316c99f02518bd586b2d535f0a5b4cefcf1701c9d")
            self.assertEqual(r["trustcache_sha256"], "ca23da47409148a3caa491f4d4372bd608410dae34e02e5b3e06b8e02e029464")
            with self.assertRaisesRegex(ValueError, "differs"):
                pair.verify_pair(BASE, OLD, dest)


if __name__ == "__main__":
    unittest.main()
