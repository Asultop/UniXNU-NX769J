#!/usr/bin/env python3
"""Check the NX769J battery identity and first-reading UI publication gate."""
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BATTERY = ROOT / 'package/battery'
SOURCE = BATTERY / 'Nx769jBattery.cpp'


def check_source(text):
    required = [
        'class AppleSmartBattery : public IOPMPowerSource',
        'OSDefineMetaClassAndStructors(AppleSmartBattery, IOPMPowerSource)',
        'made->setName("AppleSmartBattery")',
        'setCurrentCapacity((unsigned) percent)',
        'setMaxCapacity(100)',
        'setIsCharging(charging)',
        'setAtCriticalLevel(!ar.external_connected && percent <= 10)',
        'setExternalConnected(ar.external_connected)',
        'setExternalChargeCapable(ar.charge_capable)',
        'setAmperage((int) current_ma)',
        'MaximumCapacityPercent',
        '"Serial"',
        '"BatteryData"',
        'Nx769jBattery::registerForUI',
        'nx769j_battery_temperature_deci_kelvin',
    ]
    missing = [value for value in required if value not in text]
    if missing:
        raise AssertionError('missing battery UI source: ' + ', '.join(missing))
    if text.count('registerService();') != 1:
        raise AssertionError('battery service must have exactly one registration path')
    if 'made->registerService' in text:
        raise AssertionError('battery service registers before its first reading')
    register = text.find('void\nNx769jBattery::registerForUI')
    capacity = text.find('setCurrentCapacity', register)
    if register < 0 or capacity < 0:
        raise AssertionError('battery UI registration path is not identifiable')
    if 'if (ui_registered) {\n\t\treturn;\n\t}' not in text:
        raise AssertionError('battery service can register before its first reading')
    report = text.find('Nx769jBattery::report(')
    first_capacity = text.find('setCurrentCapacity', report)
    first_register = text.find('registerForUI();', first_capacity)
    if report < 0 or first_capacity < 0 or first_register < 0:
        raise AssertionError('first report must publish capacity before registration')


def run_compiler():
    compiler = shutil.which('cc') or shutil.which('clang') or shutil.which('gcc')
    if not compiler:
        return 'C compiler unavailable'
    source = BATTERY / 'tests/BatteryUi.c'
    with tempfile.TemporaryDirectory() as directory:
        binary = Path(directory) / 'battery-ui'
        subprocess.run([compiler, '-std=c11', '-Wall', '-Wextra', '-Werror',
                        '-I', str(BATTERY), str(source), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True, timeout=5)
    return 'temperature and capacity conversions passed'


def main():
    check_source(SOURCE.read_text(encoding='utf-8'))
    detail = run_compiler()
    print('battery ui: source contract passed; ' + detail)
    return 0


if __name__ == '__main__':
    sys.exit(main())
