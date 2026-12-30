#!/usr/bin/env python3
"""Host tests for the NX769J camera inventory and generated tables."""
from __future__ import annotations

import importlib.util
import os
import runpy
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "scripts" / "nx769j_camera.py"
HEADER = ROOT / "package" / "camera" / "Nx769jCameraTables.h"
SOURCE = ROOT / "package" / "camera" / "PadCamera.cpp"
CAMERA_DIR = Path(os.environ.get("NX769J_CAMERA_DIR", r"D:\UniXNU-NX769J\camera-analysis\vendor-camera\camera"))
DTBO = Path(os.environ.get("NX769J_DTBO", r"D:\FastBOOT\NX769J\Official\9008\dtbo.img"))
ANDROID = ROOT / "out" / "ios27" / "android-live-20261215"
LIVE_DTB = Path(os.environ.get("NX769J_CAMERA_LIVE_DTB", ANDROID / "android.dtb"))

spec = importlib.util.spec_from_file_location("nx769j_camera", MODULE)
camera = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = camera
assert spec.loader is not None
spec.loader.exec_module(camera)


class RuntimeTests(unittest.TestCase):
    def test_private_relink_path_mapping_is_stable(self):
        tests = ROOT / "package/camera/tests"
        sys.path.insert(0, str(tests))
        try:
            linker = runpy.run_path(str(tests / "LinkUvcAdapters.py"))
        finally:
            sys.path.remove(str(tests))
        root = ROOT / "out" / "nx-build-r87-stream-round1"
        command = linker["stable_compile_paths"](["clang", "source.c"], root)
        self.assertEqual(command[:-1], ["clang", "source.c"])
        self.assertEqual(command[-1], f"-ffile-prefix-map={root}=/unixnu")
        with self.assertRaisesRegex(ValueError, "absolute"):
            linker["stable_compile_paths"](["clang", "source.c"], Path("relative"))

    def test_compile_recipe_redirects_all_outputs(self):
        spec = importlib.util.spec_from_file_location("camera_build", ROOT / "scripts/build-nx769j-camera.py")
        builder = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(builder)
        recipe = {"file": "old.cpp", "arguments": [
            "clang", "-xc++", "old.cpp", "-c", "-o", "old.o", "--target=arm64e-apple-ios27.0",
            "-MD", "-MP", "-MF", "old.d", "-MJold.json", "-MQ", "old.o",
            "--serialize-diagnostics", "old.dia", "-Wno-missing-designated-field-initializers",
        ]}
        cmd = builder.compile_command(recipe, SOURCE, Path("new.o"), [])
        self.assertEqual(cmd[cmd.index("-o") + 1], "new.o")
        self.assertIn(str(SOURCE), cmd)
        self.assertIn("--target=arm64e-apple-ios27.0", cmd)
        self.assertIn("-Wno-missing-designated-field-initializers", cmd)
        self.assertFalse(any("old." in arg or arg.startswith("-M") for arg in cmd))

    def run_cpp(self, source):
        compiler = os.environ.get("CXX") or shutil.which("clang++") or shutil.which("g++") or shutil.which("c++")
        self.assertTrue(compiler, "camera runtime tests need a C++17 compiler")
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / ("test.exe" if os.name == "nt" else "test")
            subprocess.run([compiler, "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            str(SOURCE.parent / "tests" / source), "-o", str(exe)], check=True)
            subprocess.run([str(exe)], check=True)

    def test_sensor_cci(self):
        self.run_cpp("SensorCci.cpp")

    def test_uvc_ports_and_load_failures(self):
        self.run_cpp("UvcPorts.cpp")

    def test_power_ownership(self):
        with tempfile.TemporaryDirectory() as folder:
            work = Path(folder)
            obj, exe = work / "rpmh.o", work / "camera-power.exe"
            src = SOURCE.read_text(encoding="utf-8")
            runtime = src[src.index("static bool authorizeCameraResets("):src.index("static bool inspectIfeRoutes(")]
            runtime += src[src.index("static bool setPinMux("):src.index("static const Window &cciWindow(")]
            runtime += src[src.index("static bool restoreSensorReset("):src.index("static void csiphyStart3LaneCphy(")]
            runtime += src[src.index("bool nx769j_camera_grant("):src.index('extern "C" {\nvoid (*nx769j_camera_late)')]
            (work / "CameraRuntime.inc").write_text(runtime, encoding="utf-8")
            subprocess.run([os.getenv("CC", "gcc"), "-std=c11", "-c",
                            ROOT / "package/QcomRpmh.c", "-o", obj], check=True)
            subprocess.run([os.getenv("CXX", "c++"), "-std=c++17", "-Wall", "-Wextra", "-Werror",
                            "-DCAMERA_RUNTIME", "-I", work, SOURCE.parent / "tests/CameraPower.cpp",
                            obj, "-o", exe], check=True)
            subprocess.run([exe], check=True, timeout=10)

    def test_board_camera_grant_scope(self):
        source = SOURCE.read_text(encoding="utf-8")
        body = source[source.index("static bool ensureSubsysReady"):]
        preflight = body.index("if (!preflightDrv2())")
        grant = body.index("if (!authorizeCameraResets(capture)")
        owned = body.index("!cameraOwned(capture)")
        self.assertLess(preflight, grant)
        self.assertLess(grant, owned)
        self.assertLess(body.index("if (!capture) gCam.stage = 2;"), grant)
        self.assertLess(owned, body.index("cbcrEnable(gCam.gcc"))
        self.assertIn("gCam.owner.resetClaimable & resetPins", source)
        self.assertIn("gCam.owner.authorizeResets(resetPins)", source)
        self.assertNotIn("boardCameraOwned", source)
        self.assertEqual(source.count("gCam.grant = grant;"), 1)
        self.assertIn("if (available) gCam.grant = grant;", source)
        self.assertIn("if (reset && !gCam.owner.acquireReset", source)
        self.assertIn("board grant rejected gcc=", source)
        owner = (SOURCE.parent / "Nx769jCameraOwner.h").read_text(encoding="utf-8")
        for marker in ("kRearResetPin = 5u", "kFrontResetPin = 9u",
                       "savedReset[idx] = {cfg, io, true}", "write(0, claimed)",
                       "write(0, saved.cfg)"):
            self.assertIn(marker, owner)

    def test_houji_sm8650_camera_topology_boundary(self):
        houji = ROOT / "3rds" / "UniXNU-houji-ios27-hannana26"
        dts = houji / "dts" / "houji.dts"
        policy = houji / "package" / "BootWatchdogPolicy.c"
        if not dts.is_file() or not policy.is_file():
            self.skipTest("Houji SM8650 camera reference is unavailable")
        tree = dts.read_text(encoding="utf-8")
        for marker in ("qcom,cci0@ac15000", "qcom,cci1@ac16000",
                       "qcom,csiphy2@ace8000", "qcom,csiphy3@acea000",
                       "reg-cam-base = <0x15000>", "compatible = \"qcom,vfe-lite880\""):
            self.assertIn(marker, tree)
        # Houji is topology-only here: it has no camera owner or FigCapture
        # userland implementation and disables cameracaptured deliberately.
        self.assertFalse((houji / "package" / "camera").exists())
        self.assertIn("sheng-disable-jobs=com.apple.cameracaptured",
                      policy.read_text(encoding="utf-8"))
        self.assertIn("Houji contributes the SM8650 CCI0/1, CSIPHY and VFE-lite0 topology",
                      SOURCE.read_text(encoding="utf-8"))

    def test_hlos_camera_voters(self):
        sys.path.insert(0, str(MODULE.parent))
        from nx769j_wifi_icc import check_module
        for release in ("O", "H"):
            path = ANDROID.parent / "ram37-startup" / f"{release}qnoc-pineapple.ko"
            if not path.is_file():
                self.skipTest(f"missing {path.name}")
            blob = path.read_bytes()
            check_module(blob)  # pin ELF layout and hash
            data = blob[9016:391192]
            names = blob[391192:394351]
            found = {}
            for off, info, add in struct.iter_unpack("<QQq", blob[396816:421320]):
                if info != (439 << 32) | 257 or names[add:add+4] not in (b"MM1\0", b"MM0\0"):
                    continue
                voter, count = struct.unpack_from("<I4xQ", data, off + 0xa0)
                if voter == 0:
                    mask, = struct.unpack_from("<I", data, off + 0x68)
                    found[names[add:add+3]] = (off, mask, count)
            self.assertEqual(found, {b"MM0": (0x4bab0, 0, 1), b"MM1": (0x4bb68, 1, 8)})

    def test_camera_aop_resources(self):
        root = Path(os.getenv("NX769J_CAMERA_FIRMWARE", r"D:\FastBOOT\NX769J"))
        for subdir in ("Official/9008", "HyperOS4/Firmware/Firmware"):
            image = root / subdir / "aop.img"
            if not image.is_file():
                self.skipTest(f"missing {image}")
            data = image.read_bytes()
            for off, name, addr, table in (
                    (0x1e3a0, b"mxc.lvl", 0x300a0, 0x1e000),
                    (0x1e340, b"mmcx.lvl", 0x30080, 0x1e000),
                    (0x1e1f0, b"mx.lvl", 0x30010, 0x1e000),
                    (0x1ee48, b"MM1", 0x5002c, 0x1eba0),
                    (0x1ee30, b"MM0", 0x50028, 0x1eba0)):
                ident, address, length, delta = struct.unpack_from("<8s8xIHH", data, off)
                self.assertEqual((ident.rstrip(b"\0"), address), (name, addr))
                if name.startswith(b"MM"):
                    self.assertEqual(length, 8)
                    self.assertEqual(struct.unpack_from("<IHBB", data, table + delta), (2350000, 64, 4, 0))
                else:
                    self.assertEqual(length, 32)
                    self.assertEqual(struct.unpack_from("<16H", data, table + delta).index(256), 5)

    @unittest.skipUnless(LIVE_DTB.is_file(), "captured NX769J Android FDT unavailable")
    def test_camera_supply_domains(self):
        sys.path.insert(0, str(MODULE.parent))
        import fdt
        nodes = dict(fdt.walk(LIVE_DTB.read_bytes()))
        notifier = nodes["/soc/regulator-ocp-notifier"]
        providers = {v["phandle"]: path for path, v in nodes.items() if "phandle" in v}
        for ppid, name, low, high, clients in (
                ("c44", "ldom5", 1800, 1800, 7), ("c40", "ldom1", 1104, 1104, 2),
                ("8c2", "ldoi2", 880, 912, 6), ("8c3", "ldoi3", 1200, 1200, None)):
            phandle = notifier[f"periph-{ppid}-supply"]
            provider = providers[phandle]
            self.assertIn(f"/rpmh-regulator-{name}/", provider)
            props = nodes[provider]
            for key, mv in (("min", low), ("max", high)):
                self.assertEqual(props[f"regulator-{key}-microvolt"], struct.pack(">I", mv * 1000))
            consumers = [path for path, node in nodes.items() for key, val in node.items()
                         if key.endswith("-supply") and val == phandle and node is not notifier]
            if clients is None:
                self.assertIn("/soc/ufsphy_mem@1d80000", consumers)
            else:
                self.assertEqual(len(consumers), clients)
                for path in consumers:
                    self.assertRegex(path, r"^/soc/qcom,(?:cci[01]@\w+/qcom,(?:cam-sensor|eeprom)\d|csiphy\d@\w+)$")
                    if name == "ldoi2":
                        phy = nodes[path]
                        index = phy["regulator-names"].split(b"\0").index(b"csi-vdd-0p9")
                        for bound, mv in (("min", low), ("max", high)):
                            self.assertEqual(camera._u32s(phy[f"rgltr-{bound}-voltage"])[index], mv * 1000)

    @unittest.skipUnless(LIVE_DTB.is_file(), "captured NX769J Android FDT unavailable")
    def test_cci_fast_timing(self):
        sys.path.insert(0, str(MODULE.parent))
        import fdt
        nodes = dict(fdt.walk(LIVE_DTB.read_bytes()))
        for controller in ("cci0@ac15000", "cci1@ac16000"):
            path = "/soc/qcom," + controller
            self.assertEqual(camera._u32s(nodes[path]["clock-rates"])[0], 37500000)
            fast = nodes[path + "/qcom,i2c_fast_mode"]
            for key, value in (("cci-clk-src", 37500000), ("hw-thigh", 38), ("hw-tlow", 56),
                               ("hw-tsu-sto", 40), ("hw-tsu-sta", 40), ("hw-thd-dat", 22),
                               ("hw-thd-sta", 35), ("hw-tbuf", 62), ("hw-scl-stretch-en", 0),
                               ("hw-trdhld", 6), ("hw-tsp", 3)):
                self.assertEqual(camera._u32s(fast[key]), (value,), (controller, key))

    def test_cci_registers(self):
        subprocess.run([sys.executable, "-B", SOURCE.parent / "tests/CheckCameraCci.py"], check=True)

    @unittest.skipUnless(LIVE_DTB.is_file(), "captured NX769J Android FDT unavailable")
    def test_live_fdt_routes(self):
        sys.path.insert(0, str(MODULE.parent))
        import fdt
        nodes = dict(fdt.walk(LIVE_DTB.read_bytes()))
        providers = {v["phandle"]: path for path, v in nodes.items() if "phandle" in v}
        for slot, cci, master, phy, clk, pins in (
            (0, "cci0@ac15000", 1, 2, 100, (102, 3, 110, 111)),
            (1, "cci1@ac16000", 0, 3, 104, (104, 7, 97, 99)),
        ):
            node = nodes[f"/soc/qcom,{cci}/qcom,cam-sensor{slot}"]
            self.assertIn(node["status"].rstrip(b"\0"), (b"ok", b"okay"))
            self.assertEqual(camera._u32s(node["cci-master"]), (master,))
            self.assertEqual(camera._u32s(node["csiphy-sd-index"]), (phy,))
            self.assertEqual(camera._u32s(node["clocks"])[1], clk)
            self.assertEqual(camera._u32s(node["gpios"])[1::3], pins)
            self.assertEqual(camera._u32s(node["clock-rates"]), (24000000 if slot else 19200000,))
            self.assertEqual(camera._u32s(node["gpio-reset"]), (1,))
            self.assertEqual(camera._u32s(node["gpio-custom1"]), (2,))
            self.assertEqual(camera._u32s(node["gpio-standby"]), (3,))
            self.assertIn("regulator-ldom5/", providers[node["cam_vio-supply"]])
            self.assertNotIn("cam_vaf-supply", node)
            self.assertNotIn("cam_v_custom1-supply", node)
            if not slot:
                self.assertIn("regulator-ldom1/", providers[node["cam_vdig-supply"]])
            voltage = (1800000, 0) if slot else (1800000, 1104000, 0)
            for bound in ("min", "max"):
                self.assertEqual(camera._u32s(node[f"rgltr-{bound}-voltage"]), voltage)

    @unittest.skipUnless((ANDROID / "peripherals.txt").is_file(), "captured camera inventory unavailable")
    def test_live_module_names(self):
        names = (ANDROID / "peripherals.txt").read_text(encoding="utf-8").splitlines()
        self.assertTrue(set(camera.KNOWN_MODULES.values()).issubset(names))


@unittest.skipUnless(CAMERA_DIR.is_dir(), "NX769J camera module directory is unavailable")
class CameraTests(unittest.TestCase):
    def test_stock_probe_and_program(self):
        modules = camera._load_modules(CAMERA_DIR)
        for key, sid, register, chip, init, mode, on, width in (
            ("s5kgn5sp03", 0x2D, 0, 0x08E5, 1213, 772, 0x103, 2),
            ("ov16a1q", 0x36, 0x300B, 0x1641, 554, 650, 1, 1),
        ):
            program = camera.sensor_program(modules[key], key)
            self.assertEqual((program.sid7, program.id_register, program.chip_id), (sid, register, chip))
            self.assertEqual((len(program.init), len(program.mode)), (init, mode))
            self.assertEqual(program.stream_on, (camera.RegisterWrite(0x100, on, 0, width),))
            self.assertEqual(program.stream_off, (camera.RegisterWrite(0x100, 0, 0, width),))

    def test_reject_alternate_id_and_damaged_program(self):
        modules = camera._load_modules(CAMERA_DIR)
        with self.assertRaises(camera.CameraFormatError):
            camera.sensor_program(modules["ov16e1q"], "ov16a1q")
        module = modules["ov16a1q"]
        original = module.data
        offset = module.pool + module.named("sensorDriverData")["offset"]
        for index, value in ((15, 0x1645), (23, 0), (104, 2), (105, 0), (121, 0)):
            data = bytearray(original)
            struct.pack_into("<I", data, offset + 4 * index, value)
            module.data = bytes(data)
            with self.assertRaises(camera.CameraFormatError):
                camera.sensor_program(module, "ov16a1q")

    def test_inventory_contract(self):
        result = camera.inventory(CAMERA_DIR, None)
        self.assertEqual(
            {key: row["logical_camera_type"] for key, row in result["modules"].items()},
            {"gc02m1": 12, "ov16a1q": 1, "ov16e1q": 1, "s5kgn5sp03": 0, "s5kjn1sq03": 10},
        )
        self.assertEqual(
            [(m["output"], m["register_count"]) for m in result["modules"]["s5kgn5sp03"]["modes"]],
            [([8160, 6120], 772), ([4080, 3060], 772), ([4080, 3060], 772), ([2040, 1148], 772), ([1920, 1080], 772)],
        )
        self.assertEqual(
            [(m["output"], m["register_count"]) for m in result["modules"]["ov16a1q"]["modes"]],
            [([4608, 3456], 95), ([2304, 1728], 650)],
        )

    def test_generated_header_matches_sources(self):
        expected = camera.generate_header(CAMERA_DIR)
        self.assertEqual(HEADER.read_text(encoding="utf-8"), expected)
        self.assertIn("S5KGN5SP03", expected)
        self.assertIn("OV16A1Q", expected)
        self.assertIn("kSc1320csMode1920x1080[772]", expected)
        self.assertIn("kSc820csMode1632x1224[650]", expected)

    def test_register_widths_are_preserved(self):
        modules = camera._load_modules(CAMERA_DIR)
        rear = modules["s5kgn5sp03"].modes()[4].registers
        front = modules["ov16a1q"].modes()[1].registers
        self.assertEqual(rear[0].address, 0xFCFC)
        self.assertEqual(rear[0].data_bytes, 2)
        self.assertEqual(front[0].address, 0x0103)
        self.assertEqual(front[0].data_bytes, 1)
        self.assertGreater(len(rear), 700)
        self.assertGreater(len(front), 600)

    def test_corrupt_module_is_rejected(self):
        original = CAMERA_DIR / camera.KNOWN_MODULES["ov16a1q"]
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp) / original.name
            shutil.copyfile(original, copy)
            data = bytearray(copy.read_bytes())
            data[0x80] ^= 0x01
            copy.write_bytes(data)
            with self.assertRaises(camera.CameraFormatError):
                camera.ChromatixV362Module(copy)

    @unittest.skipUnless(DTBO.is_file(), "NX769J stock DTBO is unavailable")
    def test_dtbo_topology(self):
        topology = camera.read_dtbo_topology(DTBO)
        self.assertEqual(
            {name: (row["role"], row["cci"], row["cci_master"], row["csiphy"], row["mclk"])
             for name, row in topology.items()},
            {
                "qcom,cam-sensor0": ("rear-main", 0, 1, 2, 2),
                "qcom,cam-sensor1": ("front", 1, 0, 3, 4),
                "qcom,cam-sensor2": ("rear-ultrawide", 0, 0, 1, 1),
                "qcom,cam-sensor3": ("rear-aux", 0, 0, 0, 0),
            },
        )

    def test_source_topology_contract(self):
        source = SOURCE.read_text(encoding="utf-8")
        required = (
            "kCamCci1Base", "csiphyStart3LaneCphy", "kCamCsiphy2Cbcr",
            "kCamCsiphy3Cbcr", "kCamMclk2Rcg", "kCamMclk4Rcg",
            "kSc1320csMode1920x1080", "kSc820csMode1632x1224",
            "dataBytes", "NX769J_CAM_REAR_WIDTH", "NX769J_CAM_FRONT_WIDTH",
        )
        for token in required:
            self.assertIn(token, source)
        for stale in ("SC1320CS", "SC820CS", "cciForSid", "0x3107u", "applySmartSensAe",
                      "ldob4", "ldob16", "ldog2", "else if (rear) csiphyStart3LaneCphy"):
            self.assertNotIn(stale, source)


if __name__ == "__main__":
    unittest.main()
