"""Regression checks against the checked D94AP camera build outputs."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import BindUvcArchive as binding
from CheckUvcKernel import check_branches


class LinkChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.obj = binding.OUT / "NX769JCamera.staged.o"
        report = json.loads((binding.OUT / "binding-audit.json").read_text())
        cls.targets = report["targets"]
        cls.functions = cls.targets.keys() - set(report["class_data"])

    def test_native_branch_identity(self):
        bindings = {"targets": self.targets, "class_data": list(self.targets.keys() - self.functions)}
        rows = [{"symbol": name, "owner": binding.HOST, "target": self.targets[name]}
                for name in sorted(self.functions)]
        report = {"native_original_branches": rows}
        check_branches(report, bindings)
        for change in ({"owner": "com.apple.kernel"}, {"target": "0x0"}, {"symbol": rows[1]["symbol"]}):
            with self.subTest(change=change), patch.dict(rows[0], change):
                with self.assertRaisesRegex(SystemExit, "Missing or misdirected"):
                    check_branches(report, bindings)

    def test_staged_relocations(self):
        self.assertEqual(len(self.functions), 215)
        binding.verify_stubs(self.obj, self.functions)
        uses = binding.usb_relocations(self.obj, self.targets)
        self.assertEqual(uses, binding.usb_relocations(binding.BASE / "PadVirtualUvc.late.o", self.targets))
        # The R32 stream has one more direct setStatus branch. Preserve
        # every other use including authenticated pointer discriminators.
        status = (2, "__ZN17AppleUSBIORequest9setStatusEi", bytes.fromhex("00000094"))
        self.assertEqual(uses[status], 5)
        uses[status] -= 1
        self.assertEqual(sum(uses.values()), 268)
        entries = sorted((kind, name, value.hex(), count) for (kind, name, value), count in uses.items())
        self.assertEqual(hashlib.sha256(json.dumps(entries, separators=(",", ":")).encode()).hexdigest(),
                         "6186d899dc548e81e9854f90204fd8b6dc4f3b682c9f276af7e3ea995e6646f0")

    def test_branch_retargeted_to_local_symbol(self):
        labels, absolute, relocs = binding.inspect_object(self.obj)
        changed = [(site, kind, "_cameraWorker" if name.endswith(".original") else name, off)
                   for site, kind, name, off in relocs]
        with patch.object(binding, "inspect_object", return_value=(labels, absolute, changed)):
            with self.assertRaisesRegex(SystemExit, "Wrong branch relocation"):
                binding.verify_stubs(self.obj, self.functions)

    def test_changed_pac_discriminator(self):
        raw = bytearray(self.obj.read_bytes())
        off = next(o for _, k, name, o in binding.inspect_object(self.obj)[2] if k == 11 and name in self.targets)
        raw[off + 4] ^= 1
        with tempfile.TemporaryDirectory(dir=binding.OUT) as tmp:
            changed = Path(tmp) / "changed.o"
            changed.write_bytes(raw)
            self.assertNotEqual(binding.usb_relocations(self.obj, self.targets),
                                binding.usb_relocations(changed, self.targets))


if __name__ == "__main__":
    unittest.main()
