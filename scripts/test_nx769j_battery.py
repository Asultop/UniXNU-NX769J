#!/usr/bin/env python3
"""Host checks for the NX769J battery publisher and its 24A446 selection."""
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BATTERY = ROOT / 'package/battery'


class BatteryTests(unittest.TestCase):
    def run_program(self, compiler, source, *arguments):
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / 'battery-host'
            subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror',
                            *arguments, str(source), '-o', str(binary)], check=True)
            subprocess.run([str(binary)], check=True, timeout=5)

    def test_abi_and_policy(self):
        compiler = shutil.which('gcc') or shutil.which('clang') or shutil.which('cc')
        if not compiler:
            self.skipTest('C compiler required')
        self.run_program(compiler, BATTERY / 'tests/BatteryInterface.c')
        self.run_program(compiler, BATTERY / 'tests/BatteryPolicy.c', '-I', str(BATTERY))

    def test_desktop_uses_authenticated_remote_battery(self):
        board = tomllib.loads((ROOT / 'board.toml').read_text(encoding='utf-8'))
        self.assertNotIn('build-nx769j-battery.py', board['kernel']['archives'])
        args = board['payload']['kernel_args']
        self.assertIn('nx769j-power-ro=1', args)
        self.assertIn('nx769j-batt=2', args)
        self.assertIn('nx769j-smp2p=1', args)
        self.assertIn('nx769j-aop-link=1', args)

    def test_existing_gauge_checks(self):
        for arguments in (('nx769j-battery-keys.py', '--selftest'),
                          ('nx769j-batt-rule-agree.py',)):
            result = subprocess.run([sys.executable, str(ROOT / 'scripts' / arguments[0]),
                                     *arguments[1:]], cwd=ROOT, check=True, capture_output=True, text=True)
            self.assertTrue(result.stdout.strip())

    def test_authenticated_runtime_contract(self):
        battery = (BATTERY / 'Nx769jBattery.cpp').read_text(encoding='utf-8')
        survey = (BATTERY / 'adsp/Survey.cpp').read_text(encoding='utf-8')
        builder = (ROOT / 'scripts/build-nx769j-battery.py').read_text(encoding='utf-8')
        image = (ROOT / 'scripts/build-power-on-image.py').read_text(encoding='utf-8')
        self.assertIn('nx769j_adsp_battery_sample', battery)
        self.assertIn('nx769j_adsp_battery_sample', survey)
        self.assertIn('batteryStateFromSample', survey)
        self.assertIn('batteryLink.refresh(Generation)', survey)
        self.assertIn('binding->recheck(Generation)', survey)
        self.assertIn('batteryTryBind();', survey)
        self.assertIn('bus.ring((client << 16) | signal)', survey)
        self.assertIn("DEVICE / 'package/battery/adsp/Survey.cpp'", builder)
        self.assertIn('NX769J BATT adsp start gen=', image)
        self.assertIn('NX769J BATT adsp reset reason=', image)

    def test_boot_hook_is_gated(self):
        source = (BATTERY / 'Nx769jBattery.cpp').read_text(encoding='utf-8')
        self.assertIn('PE_parse_boot_argn("nx769j-batt"', source)
        self.assertIn('nx769j_battery_boot_publish(mode)', source)
        self.assertIn('gAutoChargerKnown', source)
        self.assertIn('NX769J_BATT_TEMP_INVALID', source)
        self.assertIn('kIOPMSetACAdaptorConnected', source)
        self.assertIn('receivePowerNotification', source)
        self.assertIn('nx769j_adsp_battery_sample', source)
        self.assertIn('autoArm(0, 0)', source)
        self.assertNotIn('gAutoExternal = 1', source)
        self.assertNotIn('usb_curr_max_ua = gAutoExternal', source)


if __name__ == '__main__':
    suite = unittest.defaultTestLoader.loadTestsFromTestCase(BatteryTests)
    result = unittest.TextTestRunner(verbosity=2, stream=sys.stderr).run(suite)
    if result.wasSuccessful():
        print(f'PASS nx769j battery: {result.testsRun} tests')
    sys.exit(0 if result.wasSuccessful() else 1)
