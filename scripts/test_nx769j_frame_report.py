#!/usr/bin/env python3
"""Host fixtures for the offline Frame report and dependency checks."""
import json
from pathlib import Path
import runpy
import tempfile
import unittest

import nx769j_frame_report as report

BUILD = runpy.run_path(str(Path(__file__).with_name("build-nx769j-frame.py")))


class FrameReportTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.cdc = self.root / "handset-cdc"
        self.cdc.mkdir()
        (self.root / "handset").mkdir()
        self.raw = (b"NX769J CSPIPE chunks=2 ahead=1 canceled=0 read=19 hash=8 overlap=6 wall=24 error=0\n"
                    b"[ 0.900000]: NX769J UFS direct=3 staged=0 pair=12/1/8/3/0 dma2=6/6/5/0 paced=3\n"
                    b"[ 1.000000]: NX769J CSPIPE chunks=2 ahead=1 canceled=0 read=19 hash=8 overlap=6 wall=24 error=0\n"
                    b"[ 1.100000]: NX769J frame cap=1400000,1600000,1800000 l3=8 armed=1\n"
                    b"[ 1.200000]: HOUJI-DPU10 defer reason=4 value=3 count=32\n"
                    b"[ 1.300000]: NX769J GPU drain parked=1 result=1 issued=12 hardware=12 elapsed_ms=1\n"
                    b"[ 1.400000]: NX769J UFS FINAL fence=1 sync_ok=1 sync_error=0\n")
        (self.cdc / "cdc.raw").write_bytes(self.raw)
        self.identity = dict(boot_sha256="boot", kernel_sha256="kernel", plugin_sha256="plugin",
                             metal_pair_sha256="pair", vendor_boot_sha256="vendor")
        self.record = dict(self.identity, binding="run", bytes=len(self.raw), reason="complete",
                           returned="test")
        self.save()
        parts = dict(boot_a="boot", vendor_boot_a="vendor")
        (self.root/"handset/install-record.json").write_text(json.dumps(
            dict(binding="run", candidate=parts, readback=parts)))

    def save(self):
        (self.cdc/"record.json").write_text(json.dumps(self.record))

    def test_counters_and_echoes(self):
        data = report.capture(self.root, self.identity)
        self.assertEqual(data["cspipe"]["records"], 1)
        self.assertFalse(data["cspipe"]["complete_scan_shape"])
        self.assertEqual(data["cspipe"]["ticks"]["wall"], 24)
        self.assertEqual(data["last_cumulative_ufs"]["paced"], 3)
        self.assertEqual(data["last_cumulative_ufs"]["canceled"], 8)
        self.assertEqual(data["cpu_caps_khz_and_l3_row"], [[1400000,1600000,1800000,8]])
        self.assertEqual(data["max_printed_contention"], 32)
        self.assertEqual(data["gpu_drain"]["hardware"], 12)
        self.assertEqual(data["last_ufs_sync"]["sync_ok"], 1)

    def test_wrong_identity(self):
        for field in self.identity:
            with self.subTest(field=field), self.assertRaises(ValueError):
                report.capture(self.root, {**self.identity, field: "other"})
        self.record["binding"] = "other"
        self.save()
        with self.assertRaisesRegex(ValueError, "installation binding"):
            report.capture(self.root, self.identity)

    def test_incomplete(self):
        self.assertIsNone(report.measurements(b"")["gpu_drain"])
        with self.assertRaisesRegex(ValueError, "CSPIPE"):
            report.measurements(b"[ 3.00]: NX769J CSPIPE chunks=10\n")
        self.record["bytes"] += 1
        self.save()
        with self.assertRaises(ValueError):
            report.capture(self.root, self.identity)

    def test_full_chunks_and_tail(self):
        par = b"[ 1.01]: NX769J CSPAR bytes=2097153 submitted=1 canceled=0 completed=1 error=0\n"
        result = report.measurements(self.raw + par)["cspar"]
        self.assertEqual((result["pairs"], result["tail_bytes"], result["inconsistent"]), (1, 1, 0))
        self.assertFalse(result["complete"])
        self.assertEqual(report.measurements(self.raw)["cspar"]["unpaired"], 1)
        self.assertEqual(report.measurements(par)["cspar"]["unpaired"], 1)
        self.assertEqual(report.measurements(self.raw + par.replace(b"completed=1", b"completed=0"))
                         ["cspar"]["inconsistent"], 1)
        self.assertEqual(report.measurements(self.raw + par.replace(b"2097153", b"1048576"))
                         ["cspar"]["inconsistent"], 1)

    def test_scan_after_interrupted_echo(self):
        row = self.raw.splitlines()[0]
        prefix = b"NX769J UFS direct=15256 wait=0/0ms[   57.522647]: " + row + b"\n"
        accepted = report.measurements(prefix + row + b"\n")
        self.assertEqual(accepted["joined_scan_rows"], 1)
        self.assertEqual(accepted["cspipe"]["records"], 1)
        self.assertIsNone(report.measurements(prefix)["cspipe"])
        self.assertIsNone(report.measurements(prefix + row + b"0\n")["cspipe"])

    def test_runtime_samples(self):
        sample = (b"NX769J OPP n=1 d=3 khz=1800000 busy=91\n"
                  b"[ 0.10]: NX769J OPP n=1 d=3 khz=3148800 busy=-1 slots=1\n"
                  b"[ 0.11]: NX769J DVFS n=1 d=3 khz=1708800 cap=1708800\n"
                  b"[ 1.00]: NX769J OPP n=2 d=3 khz=1497600 busy=100 slots=1\n"
                  b"[ 1.01]: NX769J OPP n=3 d=3 khz=1286400 busy=70 slots=1\n"
                  b"[ 1.02]: NX769J GPU resident vote n=1 level=6 mhz=578 bw=3 rc=0 error=0 peak_dC=517 mv=4285 ack=6 fallback=0\n"
                  b"[ 1.03]: HOUJI-DPU10 ack pipe=7000 status=cf0001 meta=0 fc=8 after=0\n"
                  b"[ 1.04]: HOUJI-DPU10 recovered fc=9 mask=2\n"
                  b"[ 1.05]: NX769J GOP31 latch=45 frame=90 slot=1 stride=4608 ubwc=1 sampled=0\n")
        result = report.measurements(sample)
        self.assertEqual(result["max_logged_opp_khz"], {3: 1497600})
        self.assertEqual(result["max_policy_khz"], {3: 1708800})
        self.assertEqual(result["stage_us"]["first_latch"], 1050000)
        self.assertEqual(result["gpu_vote_samples"][0]["bw"], 3)
        self.assertEqual(result["dpu_ack_samples"][0]["status"], "cf0001")
        self.assertEqual(result["dpu_recovery_samples"], [{"fc": 9, "mask": 2}])
        self.assertEqual(result["last_logged_latch"]["latch"], 45)
        self.assertIsNone(report.measurements(b"")["first_logged_latch"])

    def test_gop_windows(self):
        raw = (b"[ 0.2]: NX769J OPP n=1 d=3 khz=900000 busy=99 slots=1\n"
               b"[ 1.25]: NX769J GOP31 active=1 rate=120\n"
               b"[ 11.249999]: NX769J OPP n=2 d=3 khz=700000 busy=55 slots=1\n"
               b"[ 11.25]: HOUJI-DPU10 ack pipe=7000 status=1 meta=0 fc=8\n"
               b"[ 61.25]: HOUJI-DPU10 meta pipe=5000 status=1 fc=9 after=0\n"
               b"[ 91.25]: NX769J GOP31 latch=45 frame=90 slot=1 stride=4608 ubwc=1\n"
               b"partial HOUJI-DPU10 recovered fc=10 mask=2\nHOUJI-DPU10 recovered fc=10 mask=2\n")
        r = report.measurements(raw)
        a, b, c, d = r["gop_windows"]
        self.assertEqual([x["start_s"] for x in (a, b, c, d)], [0, 10, 60, 90])
        self.assertEqual(a["max_opp_khz"], {3: 700000})
        self.assertEqual((b["width_s"], b["dpu_ack"]), (10, {"7000": 1}))
        self.assertEqual((c["width_s"], c["dpu_meta"]), (30, {"5000": 1}))
        self.assertEqual((d["ubwc_rows"], d["dpu_recoveries"]), (1, 0))
        self.assertEqual(len(r["dpu_recovery_samples"]), 1)
        self.assertEqual(report.measurements(b"")["gop_windows"], [])

    def test_interrupted_dpu_row(self):
        event = b"HOUJI-DPU10 recovered fc=15 mask=2\n"
        raw = b"[ 3.1]: " + event + event + b"NX769J UFS direct=1[ 3.2]: " + event + event
        result = report.measurements(raw)
        self.assertEqual(result["joined_dpu_rows"], 1)
        self.assertEqual(len(result["dpu_recovery_samples"]), 2)

    def test_headers(self):
        obj = "NativeAdrenoPublish.o"
        with self.assertRaisesRegex(ValueError, "perf426"):
            BUILD["validate_headers"]({obj: [str(self.root/"Nx769jGpuDrain.inc")]})
        header = self.root / "test.h"
        header.write_text("v1")
        pin = BUILD["sha"](header)
        header.write_text("v2")
        with self.assertRaisesRegex(ValueError, "Changed input"):
            BUILD["checked"](header, pin)


if __name__ == "__main__":
    unittest.main()
