#!/usr/bin/env python3
"""Host checks for the NX769J battery publisher and its 24A446 selection."""
import runpy
import shutil
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
BATTERY = ROOT / 'package/battery'


class BatteryTests(unittest.TestCase):
    def test_observation_provenance(self):
        compiler = shutil.which('c++') or shutil.which('clang++') or shutil.which('g++')
        if not compiler:
            self.skipTest('C++ compiler required')
        keys = (ROOT / 'package/keys/Nx769jKeys.cpp').read_text(encoding='utf-8')
        source = (BATTERY / 'Nx769jBattery.cpp').read_text(encoding='utf-8')
        start = keys.index('static int fLocalAdc[2]')
        runtime = keys[start:keys.index('#endif', start)]
        runtime += source[source.index('void\nNx769jBattery::omitCapacity'):source.index('void\nNx769jBattery::placeholders')]
        runtime += source[source.index('static void\nautoPublish('):source.index('static uint64_t\nautoNowMs(')]
        runtime += 'void Nx769jBattery::apply(const nx769j_battery_state *b) { uint32_t maximum_capacity_percent;\n'
        start = source.index('if (b->charge_uah >= 0) {', source.index('Nx769jBattery::report('))
        runtime += source[start:source.index('if (clamped_cycles > 0)', start)]
        runtime += 'dicts(b,0,0,0,0); }\n'
        self.assertIn('nx769j_local_power_sample(localMv, powerValid ? &power : nullptr, localSampleNs)', keys)
        self.assertEqual(source.count('b.charge_uah = -1;'), 2)
        self.assertNotIn('5000000LL * percent', source)
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            (folder / 'BatteryRuntime.inc').write_text(runtime, encoding='utf-8')
            exe = folder / 'battery-provenance.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror', '-I', folder,
                            BATTERY / 'tests/BatteryProvenance.cpp', '-o', exe], check=True)
            subprocess.run([exe], check=True, timeout=5)

    def test_pil_service(self):
        compiler = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('C++ compiler required')
        tests = BATTERY / 'transport/tests'
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp) / 'pil-service.exe'
            subprocess.run([compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                            '-I', str(tests / 'host'), str(tests / 'PilServiceHarness.cpp'),
                            '-o', str(exe)], check=True)
            for case in range(20):
                with self.subTest(boot=case):
                    subprocess.run([str(exe), str(case)], check=True, timeout=5)

    def test_compile_record_is_read_only(self):
        script = ROOT / 'scripts/build-nx769j-battery.py'
        with patch.dict(sys.modules, kernel_target=Mock()), patch.object(sys, 'path', sys.path.copy()):
            builder = runpy.run_path(str(script))
        record = dict(file='IOPlatformExpert.cpp', arguments=[
            'clang++', '-c', 'IOPlatformExpert.cpp', '-o', 'original.o', '-MMD', '-MP',
            '-MT', 'original.o', '-MForiginal.d', '-MQtarget', '-MJ', 'original.json',
            '--serialize-diagnostics', 'original.dia', '-Wno-missing-designated-field-initializers'])
        cmd = builder['compile_command'](record, 'new.o', 'service.cpp')
        self.assertEqual(cmd[:5], ['clang++', '-c', 'service.cpp', '-o', 'new.o'])
        self.assertFalse(any(a.startswith(('-M', 'original', '--serialize')) for a in cmd))
        self.assertGreater(cmd.index('-Wno-missing-designated-field-initializers'), cmd.index('-Wextra'))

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
        self.assertIn('build-nx769j-battery.py', board['kernel']['archives'])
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
        transport = (BATTERY / 'Nx769jBatteryTransport.h').read_text(encoding='utf-8')
        builder = (ROOT / 'scripts/build-nx769j-battery.py').read_text(encoding='utf-8')
        image = (ROOT / 'scripts/build-power-on-image.py').read_text(encoding='utf-8')
        config = (ROOT / 'configs/nx769j_ios27.config').read_text(encoding='utf-8')
        defconfig = (ROOT / 'configs/nx769j_ios27_ram_defconfig').read_text(encoding='utf-8')
        keys = (ROOT / 'package/keys/Nx769jKeys.cpp').read_text(encoding='utf-8')
        display_builder = (ROOT / 'scripts/build-gop-legacy-display-27.py').read_text(encoding='utf-8')
        self.assertIn('nx769j_adsp_battery_sample', battery)
        self.assertIn('nx769j_adsp_battery_sample', survey)
        self.assertIn('batteryStateFromSample', survey)
        self.assertIn('batteryCurrentUaFromAndroid', transport)
        self.assertIn('Preserve the signed wire value', transport)
        self.assertNotIn('-static_cast<int64_t>(androidUa)', transport)
        self.assertIn('batteryLink.refresh(Generation)', survey)
        self.assertIn('binding->recheck(Generation)', survey)
        live = survey.split('batteryOwns(void *context', 1)[1].split('batteryDoorbell(', 1)[0]
        self.assertIn('owner->checkGlink(generation, !batteryLink.bound())', live)
        self.assertNotIn('recheck(', live)
        worker = survey.split('nx769j_adsp_battery_sample(', 1)[1].split('static bool preStart', 1)[0]
        self.assertIn('__atomic_load_n(&batteryActive, __ATOMIC_ACQUIRE)', worker)
        self.assertNotIn('binding', worker)
        self.assertEqual(survey.count('batteryTryBind();'), 1)
        self.assertIn('if (transferred) __atomic_store_n(&batteryActive, 1u, __ATOMIC_RELEASE)', survey)
        self.assertIn('#ifdef NX769J_KEY_MONITOR', keys)
        self.assertGreaterEqual(keys.count('nx769j_spmi_window(uint32_t ppid'), 2)
        self.assertIn('build/nx769j-battery/libNX769JBattery.a', config)
        self.assertIn('build/nx769j-battery/libNX769JBattery.a', defconfig)
        self.assertNotIn("OUT / 'AdspSurvey.o'", display_builder)
        self.assertIn('bus.ring((client << 16) | signal)', survey)
        self.assertIn("DEVICE / 'package/battery/adsp/Survey.cpp'", builder)
        self.assertIn("DEVICE / 'package/battery/transport/PilService.cpp'", builder)
        self.assertIn('nx769j_pil_service_sample(state, size, nowMs)', worker)
        self.assertIn('pair->family == 2 && boot.inspect(', survey)
        self.assertLess(survey.index('nx769j_pil_service_start(&proof)'), survey.index('Nx769jBatteryBoot();'))
        self.assertIn('NX769J BATT adsp start gen=', image)
        self.assertIn('NX769J BATT adsp reset reason=', image)

    def test_pmic_fallback_mapping(self):
        compiler = shutil.which('c++') or shutil.which('g++') or shutil.which('clang++')
        if not compiler:
            self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as temporary:
            binary = Path(temporary) / 'pmic-battery'
            subprocess.run([
                compiler, '-std=c++17', '-Wall', '-Wextra', '-Werror',
                '-I', str(ROOT / 'package/keys'), '-I', str(BATTERY),
                str(ROOT / 'package/keys/tests/PmicBattery.cpp'), '-o', str(binary),
            ], check=True)
            subprocess.run([str(binary)], check=True, timeout=5)

    def test_early_cdc_pmic_path(self):
        keys = (ROOT / 'package/keys/Nx769jKeys.cpp').read_text(encoding='utf-8')
        cdc = (ROOT / 'package/usb/Nx769jCdc.c').read_text(encoding='utf-8')
        battery = (BATTERY / 'Nx769jBattery.cpp').read_text(encoding='utf-8')
        survey = (BATTERY / 'adsp/Survey.cpp').read_text(encoding='utf-8')
        self.assertIn('#include "PmicBattery.h"', keys)
        self.assertIn('nx769j_pmic_battery::fromPmic', keys)
        self.assertIn('Nx769jBatteryReport(&batteryState, sizeof(batteryState))', keys)
        self.assertIn('fCurrentSelectorApid = findApid(0x086)', keys)
        self.assertIn('nx769j_adsp_battery_active', keys)
        self.assertIn('static inline bool fromPmic', (ROOT / 'package/keys/PmicBattery.h').read_text(encoding='utf-8'))
        pmic = (ROOT / 'package/keys/PmicBattery.h').read_text(encoding='utf-8')
        self.assertIn('state.current_ua = 0;', pmic)
        self.assertNotIn('state.current_ua = currentMa', pmic)
        self.assertIn('return __atomic_load_n(&batteryActive, __ATOMIC_ACQUIRE) == 2u;', survey)
        self.assertIn('batteryMode == 2 && Nx769jBatteryReport && !adspActive', keys)
        call = cdc.index('if (Nx769jBatteryBoot != NULL)')
        prefix = cdc[:call]
        self.assertGreater(prefix.rfind('#endif'), prefix.rfind('#ifndef NX769J_CDC_EARLY'))
        self.assertIn('return b->present && b->external && b->status == 1;', battery)
        self.assertNotIn('b->status == 1 && b->current_ua > 0', battery)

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
