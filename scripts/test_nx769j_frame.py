#!/usr/bin/env python3
"""R429 paired scanout fault injection and frame-policy differential tests."""
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

HERE = Path(__file__).resolve().parent
BUILD = runpy.run_path(str(HERE / "build-nx769j-frame.py"))
BOARD, GOP = BUILD["BOARD"], BUILD["GOP"]


class Recovery:
    @staticmethod
    def prepare(recovery, revised):
        unit = BUILD["DPU"]
        body = BUILD["patch"](revised[unit], BOARD / "package/display/FrameRecovery.patch")
        BUILD["need"](body == BUILD["stage"](unit), "Fixture and staged driver differ")
        return {unit: body}

    @staticmethod
    def instrument(suite, body, fixture):
        body = suite.replace(body, "    CHECK(off!=0x512c && off!=0x712c && off!=0x5130 && off!=0x7130);",
                             """    if (off==0x512c || off==0x712c) {
        CHECK(val==(1u<<31) && gDpu.mmio[off/4]);
        ++metaCount;
        if (!sticky) gDpu.mmio[off/4]=0;
        return;
    }
    CHECK(off!=0x5130 && off!=0x7130);""")
        body = suite.replace(body, "static unsigned clearCount, cdpWrites;",
                             "static unsigned clearCount, cdpWrites, metaCount;")
        fixture = suite.replace(fixture, "CHECK(reg(0x512c)==1 && !gDpu.pending);",
                                "CHECK(!reg(0x512c) && metaCount==1 && !gDpu.pending);")
        marker = '    CHECK(!metadata("UBWI", 18) && metadata("UBWQ", 0) == kIOReturnNotFound);'
        extra = r"""
    {
        const auto initial=gDpu.latches;
        const auto serial=gLive.mappingSerial;
        const auto mc=metaCount, ec=clearCount;
        sticky=true;
        reg(0x512c)=9;
        reg(0x712c)=4;
        reg(0x7138)=0xff0001;
        CHECK(!post(linear));
        ++gLive.mappingSerial;
        CHECK(!post(linear) && mc==metaCount && ec==clearCount);
        gLive.mappingSerial=serial;
        for (unsigned j=0;j<12;++j) {edge();CHECK(!post(linear));}
        CHECK(metaCount==mc+2 && clearCount==ec+1 && !gDpu.pending);
        CHECK(gLive.mappingSerial==serial && gDpu.latches==initial);
        reg(0x512c)=reg(0x712c)=0;
        edge(); edge();
        CHECK(!post(linear) && !gDpu.replacing);
        reg(0x7138)=0; sticky=false;
        CHECK(!post(linear));
        edge(); CHECK(post(linear) && !poll());
        edge();
        const auto staged=gStaged.mappingSerial;
        ++gStaged.mappingSerial;
        CHECK(!poll() && gDpu.pending && gLive.mappingSerial==serial);
        gStaged.mappingSerial=staged;
        reg(0x7014)^=4096; CHECK(!poll()); reg(0x7014)^=4096;
        CHECK(poll() && !poll() && gDpu.latches==initial+1);
        CHECK(post(tiled)); edge(); CHECK(poll());
    }
"""
        fixture = suite.replace(fixture, marker, extra + marker)
        return body, fixture


class Frame08Recovery(Recovery):
    @staticmethod
    def prepare(recovery, revised):
        unit = BUILD["DPU"]
        original = Recovery.prepare(recovery, revised)[unit]
        current = BUILD["patch"](original, BOARD / "package/display/FrameScanout.patch")
        BUILD["need"](current == BUILD["stage"](unit, True), "Frame 08 fixture mismatch")
        return {unit: current}


class FrameTests(unittest.TestCase):
    def test_fileset_gpu_selection(self):
        builder = runpy.run_path(str(HERE / "test_nx769j_gpu_mainline.py"))["builder"]()
        skip = builder["fileset_without_gpu"]

        def flags(name):
            lines = (BOARD / "configs" / name).read_text().splitlines()
            pairs = (line.split("=", 1) for line in lines if line.startswith("CONFIG_XNU_"))
            return {k[7:]: {"n": "0", "y": "1"}.get(v, v.strip('"')) for k, v in pairs}

        base = dict(flags("nx769j_ios27.config"), UNIXNU_IPSW_BUILD="24A446")
        base.update(flags("nx769j_ios27_defconfig"))
        self.assertTrue(skip(base))
        for name in ("nx769j_ios27_resident_defconfig", "nx769j_ios27_ram_defconfig"):
            self.assertFalse(skip({**base, **flags(name)}))
        for key in ("NX769J_GPU_TREE", "NX769J_GPU_OUT", "NX769J_METAL_PROFILE", "XNU_NATIVE_ADRENO"):
            self.assertFalse(skip({**base, key: "1"}))
        self.assertFalse(skip({**base, "XNU_EXTRA_LD_ARCHIVES": base["XNU_EXTRA_LD_ARCHIVES"] +
                               " -Wl,-force_load,build/nx769j-gpu/libNX769JGpu.a"}))

    def test_fileset_idle_mode(self):
        cpu = runpy.run_path(str(HERE / "build-nx769j-resident-cpu.py"))
        source = (BUILD["CORE"] / "drivers/ArmCpu/ArmCpu.cpp").read_text()
        fileset = cpu["resident_idle"](source)
        self.assertIn("arm64_platform_idle_enter_hook", source)
        self.assertNotIn("arm64_platform_idle_enter_hook", fileset)
        self.assertNotIn("arm64_platform_idle_resume_hook", fileset)
        self.assertIn("for (unsigned id = 1; id < ARMCPU_SMP_SLOTS;", fileset)
        self.assertNotIn("if (id == static_cast<unsigned>(ml_get_boot_cpu_number())) continue;", fileset)
        self.assertIn("if (id == static_cast<unsigned>(ml_get_boot_cpu_number())) continue;",
                      cpu["adapt"](source))
        self.assertEqual(cpu["resident_idle"](fileset), fileset)
        with self.assertRaises(ValueError):
            cpu["resident_idle"](source + "\n")

    def test_manifest_methods(self):
        name = "NativeAdrenoVm.cpp"
        revised = BUILD["stage"](name)
        original = (BUILD["GPU"] / "adreno740" / name).read_bytes()
        methods = (
            "IOReturn NativeAdrenoVm::publishMappedScoped(const NativeAdrenoSubmitManifest",
            "IOReturn NativeAdrenoVm::acquireImportedScoped(const NativeAdrenoSubmitManifest",
            "bool NativeAdrenoVm::needsAcquireWork(const NativeAdrenoSubmitManifest",
            "NativeAdrenoVm::AcquireCollect NativeAdrenoVm::collectAcquireScoped(const NativeAdrenoSubmitManifest",
        )
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "manifest"
            traces, collisions = [], []
            for version, raw in enumerate((original, revised, BUILD["stage"](name, True),
                                           BUILD["stage"](name, True, wide=True))):
                src = raw.decode()
                starts = [src.index(marker) for marker in methods]
                body = "\n".join(src[pos:src.index("\n}", pos)+2] for pos in starts)
                self.assertEqual(body.count("index.first(m.handle"), 5 if version else 0)
                (exe.parent / "VmMethods.inc").write_text(body + "\n")
                subprocess.run(["c++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                                "-fsanitize=address,undefined", "-fno-pie", "-no-pie", "-I", tmp,
                                "-include", BOARD / "package/gpu/FrameLookup.h",
                                BOARD / "package/gpu/tests/FrameManifest.cpp", "-o", exe], check=True)
                traces.append(subprocess.check_output([exe]))
                collisions.append(subprocess.check_output([exe, "--collide"]))
            self.assertTrue(traces[0] and all(t == traces[0] for t in traces), "VM operation or cache state changed")
            self.assertTrue(collisions[0] and all(t == collisions[0] for t in collisions),
                            "Single-bucket VM state changed")
            print("PASS 805 Method 21 cases,", len(traces[0]), "identical trace bytes")
            print("PASS 805 single-bucket cases,", len(collisions[0]), "identical trace bytes")

    def test_observer(self):
        for frame08 in (False, True):
            with self.subTest(frame08=frame08):
                self.check_observer(frame08)

    def check_observer(self, frame08, frame10=False):
        # Run the staged production worker with the board's seven-CPU fixture.
        src = (GOP / "package/cpu/tests/ObserverEpss.cpp").read_text()
        src = src.replace('../Bcl.h', 'Bcl.h').replace('../ObserverEpss.cpp', 'ObserverEpss.cpp')
        src = src.replace('#include "Bcl.h"', '''#include "Bcl.h"
#include <initializer_list>
static bool stopped;
static uint32_t l3[1024]{};
extern "C" bool nx769j_gpu_admission_closed() { return stopped; }
extern "C" uint64_t nx769j_cs_scan_activity() { return 0; }
''')
        src = src.replace('    if (control && base == 0x17d92000) {', '''    if (base==0x17d90000) {
        assert(prot==3 && size==4096);
        l3[0]=1;
        l3[0x90/4]=3;
        for(unsigned i=0;i<18;++i) l3[64+i]=0x40000000u | (i==17?106:19+i*5);
        return reinterpret_cast<uintptr_t>(l3);
    }
    if (control && base == 0x17d92000) {''')
        start = src.index('    if (!std::strcmp(name, "nx769j-bcl"))')
        end = src.index('    if (!std::strcmp(name, "nx769j-epss"))', start)
        args = (BUILD["ROOT"] / "runtime429/boot50/bootargs.txt").read_text().split()
        checks = ['    if (!std::strcmp(name,"%s")) { *out=%s; return true; }' % (k,v)
                  for k,v in (item.split("=",1) for item in args if "=" in item)
                  if v.isdecimal() and k != "nx769j-epss"]
        src = src[:start] + '    if (!std::strcmp(name,"nx769j-bcl")) return false;\n' + '\n'.join(checks) + '\n' + src[end:]
        prefix = src[:src.index('#ifdef NX769J_PRELINK_EPSS_CAP_KHZ')]
        case = (GOP / "package/cpu/tests/PrelinkBcl.inc").read_text()
        case = case.replace("if (bclReplay)", "if (bcl)").replace("t.khz[p.ceiling]<=1400000",
                "t.khz[p.ceiling]<=frameDemand.ceiling[d] && frameDemand.ceiling[d]<=1800000")
        case = case.replace('    assert(!sample(78,300000001)', '''    for (unsigned j=0;j<4;++j) assert(sample(78,period));
    for (unsigned d=1;d<4;++d)
        assert(tables[d].khz[policies[d].current]==1708800);
    assert(sharedL3.armed && l3[0x90/4]==12);
    stopped=true;
    assert(sample(78,period));
    for (unsigned d=1;d<4;++d)
        assert(tables[d].khz[policies[d].current]<=1400000);
    assert(l3[0x90/4]==3);
    stopped=false;
    assert(!sample(78,300000001)''')
        source = prefix + '(void)tick;\n' + case + '\n}\nint main(){ bcl=true; checkGovernor(); }\n'
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "observer"
            (exe.parent / "ObserverEpss.cpp").write_bytes(
                BUILD["stage"]("ObserverEpss.cpp", frame08, wide=frame10, frame10=frame10))
            (exe.parent / "test.cpp").write_text(source)
            subprocess.run(["c++", "-std=c++17", "-O2", "-fsanitize=address,undefined", "-fno-pie",
                            "-no-pie", "-I", BOARD/"package/cpu", "-DNX769J_PRELINK_BCL=1",
                            "-DNX769J_PRELINK_SCAN_HINT=1", "-DNX769J_PRELINK_GPU=1",
                            "-DNX769J_PRELINK_EPSS_CAP_KHZ=1400000", exe.parent/"test.cpp", "-o", exe], check=True)
            res = subprocess.run([exe], input=b"", stdout=subprocess.PIPE, check=True)
            self.assertIn(b"PASS supervised BCL", res.stdout)

    def test_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "policy"
            subprocess.run(["c++", "-std=c++17", "-O2", "-Wall", "-Wextra", "-Werror",
                            "-fsanitize=address,undefined", "-fno-pie", "-no-pie",
                            BOARD / "package/cpu/tests/FramePolicy.cpp", "-o", exe], check=True)
            subprocess.run([exe], check=True)

    def test_display(self):
        suite = runpy.run_path(str(GOP / "package/display/gopv2/producer429/test.py"))
        with tempfile.TemporaryDirectory() as tmp:
            suite["backend"](Path(tmp) / "driver", Recovery)
            suite["backend"](Path(tmp) / "driver08", Frame08Recovery)

    def test_frame10_display(self):
        suite = runpy.run_path(str(GOP / "package/display/gopv2/decoder431/test.py"))

        class FrameHandoff(suite["Handoff"]):
            @staticmethod
            def prepare(raw, cdp):
                unit = BUILD["DPU"]
                body = BUILD["handoff"](cdp[unit])
                BUILD["need"](body == BUILD["stage"](unit, True, wide=True, frame10=True),
                              "Frame 10 fixture mismatch")
                return {unit: body}

            def instrument(self, peer, body, fixture):
                body, fixture = super().instrument(peer, body, fixture)
                body, fixture = Recovery.instrument(peer, body, fixture)
                # The older peer only rejected metadata. The Frame driver
                # clears it, then waits for a later edge. Give that sequence
                # its own trial so the other 16 exercise the data handoff.
                fixture = peer.replace(fixture,
                    "reg(0x712c)=1; CHECK(!post(next)); reg(0x712c)=0;", """
            reg(0x712c)=UINT32_MAX; CHECK(!post(next)); reg(0x712c)=0;
            if (mode==16) {
                const unsigned priorMeta=metaCount;
                reg(0x712c)=1;
                CHECK(!post(next) && !reg(0x712c) && metaCount==priorMeta+1);
                CHECK(!post(next) && !gDpu.pending && gDpu.metaAck==2);
                edge();
            }""")
                fixture = peer.replace(fixture, "mode<=15;++mode", "mode<=16;++mode")
                fixture = peer.replace(fixture, "PASS 16 VIG1", "PASS 17 VIG1")
                marker = "    CHECK(start() && !start());"
                fixture = peer.replace(fixture, marker,
                    "    reg(0x5018)=0x01230000; reg(0x7020)=0x04560000;\n" + marker)
                marker = "    CHECK(post(tiled) && !post(linear));"
                fixture = peer.replace(fixture, marker, marker + "\n    CHECK(!reg(0x5018) && !reg(0x7020));")
                marker = "    edge(); fault = true; CHECK(!poll()); fault = false;"
                fixture = peer.replace(fixture, marker, marker + """
    reg(0x7020)=4096; CHECK(!poll() && gDpu.pending); reg(0x7020)=0;
    reg(0x7170)=1; CHECK(!poll() && gDpu.pending); reg(0x7170)=0;""")
                marker = "    CHECK(reg(0x5044) == 0xc0000101 && reg(0x7044) == 0xc0000101);"
                return body, peer.replace(fixture, marker, marker +
                    "\n    CHECK(reg(0x5018)==0x01230000 && reg(0x7020)==0x04560000);")

        with tempfile.TemporaryDirectory() as tmp:
            for left, right in ((9, 0), (15, 9), (15, 15)):
                with self.subTest(left=left, right=right):
                    suite["PEER"]["BASE"]["backend"](Path(tmp)/f"driver-{left}-{right}", FrameHandoff(left, right))

    def test_frame10_observer(self):
        self.check_observer(True, frame10=True)

    def test_frame10_policy(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / "work"
            subprocess.run(["c++", "-std=c++17", "-Wall", "-Wextra", "-Werror", "-O2",
                            "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-fno-pie",
                            "-no-pie", BOARD / "package/cpu/tests/FrameWork.cpp", "-o", exe], check=True)
            subprocess.run([exe], check=True)

    def test_publisher(self):
        suite = runpy.run_path(str(GOP / "package/display/gopv2/timing430/test.py"))
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(suite["stage"](429, Path(tmp)), BUILD["stage"](BUILD["PUBLISH"], True))

    def test_root_cadence(self):
        self.check_cadence(False)

    def test_frame10_cadence(self):
        self.check_cadence(True)

    def check_cadence(self, frame10):
        # Reuse the DMA and ordered-error fixture with each staged policy.
        storage = GOP / "package/storage"
        suite = runpy.run_path(str(storage / "test_root_cadence.py"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            work = root / "work"
            work.mkdir()
            for src in (BUILD["CADENCE"] / "work").iterdir():
                if src.suffix in (".cpp", ".h", ".inc"):
                    shutil.copyfile(src, work / src.name)
            header = BUILD["storage_inputs"](frame10)[0]["Nx769jRootCadence.h"]
            shutil.copyfile(header, work / "Nx769jRootCadence.h")
            fixture = "Nx769jRootDmaOverlapTests.cpp"
            shutil.copyfile(storage / fixture, root / fixture)
            name = "Nx769jRootCadenceTests.inc"
            text = (storage / name).read_text()
            mark = "assert(submissions==9 && nxRootPair.canceled==9);"
            before, after = text.split(mark)
            first, second, longest = (2, 4, 6) if frame10 else (7, 15, 31)
            wait = "i<7;++i)actual(disk.verified,Good)"
            before = before.replace(wait, f"i<{first};++i)actual(disk.verified,Good)", 1)
            before = before.replace("paced==7", f"paced=={first}").replace("serial==7", f"serial=={first}")
            after = after.replace(wait, f"i<{second};++i)actual(disk.verified,Good)", 1)
            after = after.replace("paced==14", f"paced=={first+second}").replace("serial==14", f"serial=={first+second}")
            (root / name).write_text(before + mark + after.replace("++streak<=7", f"++streak<={longest}"))
            suite["host"].__globals__["HERE"] = root
            suite["host"](BUILD["TREE"], work, root)


if __name__ == "__main__":
    unittest.main()
