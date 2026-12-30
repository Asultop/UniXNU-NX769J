"""Exercise the passive SM8650 power source and the image pairing guard."""
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


class LocalPower(unittest.TestCase):
    def test_rail_sense(self):
        cxx = os.environ.get('CXX') or shutil.which('c++')
        if not cxx:
            self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'rails'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                            ROOT/'package/tests/Nx769jRailSense.cpp', '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_auto_guard(self):
        check = runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-image.py'))['check_auto_fan']
        tags = [b'NX769J FAN auto policy=',b'NX769J FAN auto hall',b'_nx769j_fan_cutoff\0',
                b'_nx769j_fan_arm_observer\0', b'nx769j_fan_rpm', b'nx769j_fan_level',
                b'_nx769j_hfs_shadow_active\0']
        kernel = b''.join(tags)
        loader = b'NX769J FAN observer cutoff=1'
        check(kernel, 'shadow', True, True, False, loader)
        snapshot = b'_nx769j_cdc_fan_sample\0'
        report = b'NX769J FAN supervision result='
        check(kernel+snapshot+report, 'shadow', True, True, False, loader)
        owner = [b'_nx769j_cooling_bind\0', b'NX769J COOLING owner=local',
                 b'_nx769j_power_adapter_initialize\0']
        paired = kernel+snapshot+report+b''.join(owner)
        check(paired, 'shadow', True, True, False, loader)
        for missing in owner:
            with self.assertRaisesRegex(ValueError, 'cooling owner'):
                check(paired.replace(missing,b''), 'shadow', True, True, False, loader)
        for missing in [snapshot, report]:
            with self.assertRaisesRegex(ValueError, 'supervision reader mismatch'):
                check(kernel+missing, 'shadow', True, True, False, loader)
        with self.assertRaisesRegex(ValueError, 'supervision reader mismatch'):
            check(snapshot+report, 'persistent', False, False, False, b'')
        check(b'', 'persistent', False, False, False, b'')
        for t in tags:
            with self.assertRaises(ValueError):
                check(kernel.replace(t,b''), 'shadow', True, True, False, loader)
        for args in [('shadow',True,True,True,loader),('persistent',True,True,False,loader),
                     ('shadow',True,True,False,b''),('shadow',True,False,False,loader)]:
            with self.assertRaises(ValueError):
                check(kernel, *args)

    def test_observer_cutoff(self):
        cc = os.environ.get('CC') or shutil.which('cc')
        if not cc:
            self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'cutoff'
            subprocess.run([cc,'-std=c11','-Wall','-Wextra','-Werror','-O2',
                            ROOT/'package/tests/Nx769jFanCutoff.c','-o',exe], check=True)
            subprocess.run([exe],check=True)

    def test_pulse_guard(self):
        check = runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-image.py'))['check_fan_pulse']
        tags = [b'NX769J FAN pulse level=3', b'NX769J FAN pulse stage=', b'NX769J FAN hall fall=',
                b'NX769J FAN route ppid=', b'_nx769j_hfs_shadow_active\0', b'_thread_call_cancel_wait\0']
        blob = b''.join(tags)
        check(blob, 'shadow', True, True)
        check(b'', 'persistent', False, False)
        for field in tags:
            with self.assertRaises(ValueError):
                check(blob.replace(field, b''), 'shadow', True, True)
        for args in [('shadow',True,False),('shadow',False,True),('persistent',True,True),('shadow-ls',True,True)]:
            with self.assertRaises(ValueError):
                check(blob, *args)

    def test_report_channels(self):
        cxx = os.environ.get('CXX') or shutil.which('c++')
        if not cxx:
            self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'report'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                            ROOT/'package/tests/Nx769jReport.cpp', '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_adc_and_charger_state(self):
        cxx = os.environ.get('CXX') or shutil.which('c++')
        if not cxx:
            self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'local-power'
            subprocess.run([cxx, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-O2',
                            ROOT/'package/tests/Nx769jLocalPower.cpp', '-o', exe], check=True)
            subprocess.run([exe], check=True)

    def test_publication_requires_complete_provider(self):
        check = runpy.run_path(str(ROOT/'scripts/build-nx769j-resident-image.py'))['check_local_power']
        markers = [b'_nx769j_local_power_sample\0', b'NX769J LOCALPS published',
                   b'NX769JCapacityEstimated', b'NX769J PEER adsp', b'_nx769j_resident_peers\0']
        opts = ['nx769j-pmic-ro=1','nx769j-bringup=pack']
        check(b'', [], 'persistent', False)
        blob = b''.join(markers)
        check(blob, opts, 'shadow', True)
        for n in range(1, 32):
            partial = b''.join(s for i,s in enumerate(markers) if n & 1 << i)
            with self.assertRaises(ValueError):
                check(partial, opts, 'shadow', False)
            if n < 31:
                with self.assertRaises(ValueError):
                    check(partial, opts, 'shadow', True)
        for mode in ['persistent','shadow-ls','shadow-trial',None]:
            with self.assertRaises(ValueError):
                check(blob, opts, mode, True)
        for missing in [[],opts[:1],opts[1:],opts*2]:
            with self.assertRaises(ValueError):
                check(blob, missing, 'shadow', True)
        for other in [b'_Nx769jBatteryReport\0', b'_nx769j_adsp_battery_active\0', b'NX769J HFSX readcheck ino=']:
            with self.assertRaises(ValueError):
                check(blob+other, opts, 'shadow', True)
        with self.assertRaises(ValueError):
            check(blob, opts, 'shadow', 1)


if __name__ == '__main__':
    unittest.main()
