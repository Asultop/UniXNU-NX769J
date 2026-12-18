"""Compile with Mu_Basecore headers and run a read-only HyperOS4 FAT replay.

Run with Windows Python and WSL. Set NX769J_MODEM to the stock modem.img
and NX769J_MU to the WSL Mu_Basecore path to override the local defaults.
"""
import hashlib
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
MODEM = Path(os.environ.get("NX769J_MODEM", "D:/FastBOOT/NX769J/HyperOS4/Firmware/Firmware/modem.img"))
WSL_PATH = ROOT / "out/r24-uefi/wsl-path.txt"


@unittest.skipUnless(MODEM.is_file() and (os.getenv("NX769J_MU") or WSL_PATH.exists()),
                     "requires HyperOS4 modem.img and WSL Mu_Basecore")
class ChargerPil(unittest.TestCase):
    def test_late_provider_runtime(self):
        if not (ROOT / 'out/r27/charger/adsp.lzm').is_file():
            self.skipTest('build the paired ADSP RAM volume first')
        mu = os.getenv("NX769J_MU") or WSL_PATH.read_text().strip() + "/Mu_Basecore"
        for test in ('test_providers', 'test_runtime', 'test_ram_submit', 'test_rail_db',
                     'test_rail_snapshot', 'test_rail_read', 'test_mpss_map'):
            with self.subTest(stage=test):
                subprocess.run(['wsl.exe', '-e', 'env', f'NX769J_MU={mu}', 'python3', '-B',
                                f'firmware/charger/owner/tests/{test}.py'], cwd=ROOT, check=True)

    def test_ram_volume(self):
        from pyfatfs.PyFatFS import PyFatFS
        import nx769j_adsp_ram as ram

        release = ram.read_release(MODEM)
        raw = ram.make_volume(release)
        self.assertEqual(ram.digest(raw), ram.RAW_SHA)
        packed = ram.pack(raw)
        self.assertEqual(ram.verify(packed), raw)
        self.assertEqual(len(packed), 10058456)
        for offset in (0, 5, 13, len(packed) - 1):
            damaged = bytearray(packed)
            damaged[offset] ^= 1
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                ram.verify(damaged)
        with tempfile.TemporaryDirectory(dir=ROOT / "out") as scratch:
            volume = Path(scratch) / 'adsp.fat'
            volume.write_bytes(raw)
            with PyFatFS(str(volume), read_only=True) as fs:
                self.assertEqual(fs.listdir('/'), ['IMAGE'])
                self.assertEqual(sorted(fs.listdir('/IMAGE')), sorted(n.upper() for n in release))
                for name, data in release.items():
                    self.assertEqual(fs.readbytes('/IMAGE/' + name.upper()), data)

    def test_owner_transfer(self):
        mu = os.getenv("NX769J_MU") or WSL_PATH.read_text().strip() + "/Mu_Basecore"
        with tempfile.TemporaryDirectory(dir=ROOT / "out") as scratch:
            work = Path(scratch).relative_to(ROOT).as_posix()
            subprocess.run(["wsl.exe", "-e", "bash", "-ec", """
                export NX769J_MU="$1" TMPDIR="$(realpath "$2")"
                bash firmware/charger/tests/test-flow.sh
                bash firmware/charger/tests/test-ufs-transfer.sh
            """, "transfer", mu, work], cwd=ROOT, check=True)

    def test_loader(self):
        from pyfatfs.PyFatFS import PyFatFS
        mu = os.getenv("NX769J_MU") or WSL_PATH.read_text().strip() + "/Mu_Basecore"
        with MODEM.open("rb") as f:
            self.assertEqual(hashlib.file_digest(f, "sha256").hexdigest(),
                             "a3f18b690502a04df075116c495524714e40ea2dd3dbf74b725020d5783c149a")
        with tempfile.TemporaryDirectory(dir=ROOT / "out") as scratch:
            tmp = Path(scratch)
            with PyFatFS(str(MODEM), read_only=True) as fs:
                for name in fs.listdir("/image"):
                    if re.fullmatch(r"adsp(_dtb)?\.(mdt|b\d\d)", name, re.I):
                        (tmp / name.lower()).write_bytes(fs.readbytes("/image/" + name))
            self.assertEqual(len(list(tmp.iterdir())), 60)
            for name in ("gpt_main4.bin", "gpt_main1.bin", "uefi.img", "xbl_config.img"):
                shutil.copyfile(MODEM.with_name(name), tmp / name)
            capture = ROOT / "out/r25/android-charge"
            if (capture / "gpt_main1.bin").is_file():
                for lun in (1, 4):
                    for kind, blocks in (("main", 6), ("backup", 5)):
                        path = capture / f"gpt_{kind}{lun}.bin"
                        self.assertEqual(path.stat().st_size, blocks * 4096)
                        shutil.copyfile(path, tmp / f"live-{kind}{lun}")
            (tmp / "boot.dts").write_text(
                "/dts-v1/; / { chosen { linux,initrd-start = <0xb7000000>; "
                "linux,initrd-end = <0 0xb7001000>; }; };", encoding="ascii")
            subprocess.run(["wsl.exe", "-e", "bash", "-ec", """
                i="$1/MdePkg/Include"
                opts=(-Wall -Werror -Wno-unknown-pragmas -fshort-wchar -I"$i" -I"$1/CryptoPkg/Include")
                clang "${opts[@]}" -I"$i/AArch64" -ffreestanding --target=aarch64-pc-windows-msvc \
                    -c firmware/charger/Nx769jChargerPil.c -o "$2/pil.obj"
                clang "${opts[@]}" -I"$i/X64" -Wno-deprecated-declarations \
                    firmware/charger/tests/Pil.c -lcrypto -o "$2/test"
                clang "${opts[@]}" -I"$i/AArch64" -ffreestanding --target=aarch64-pc-windows-msvc \
                    -c firmware/charger/Nx769jChargerEvidence.c -o "$2/evidence.obj"
                clang "${opts[@]}" -I"$i/X64" -Wno-deprecated-declarations \
                    firmware/charger/tests/Evidence.c -lcrypto -lz -l:libfdt.so.1 -o "$2/evidence"
                cd "$2"
                dtc -I dts -O dtb -o boot.dtb boot.dts
                ./test
                ./evidence
                if test -f live-main1; then
                    ./evidence live
                    echo "PASS captured LUN1 and LUN4 primary and backup GPTs"
                fi
            """, "pil", mu, tmp.relative_to(ROOT).as_posix()], cwd=ROOT, check=True)


if __name__ == "__main__":
    unittest.main()
