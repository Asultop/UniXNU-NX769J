#!/usr/bin/env python3
"""Build the NX769J SM8650 USB adapter from reviewed iOS 27 ABI fixtures.

Host mode generates and verifies the opaque AppleUSBXDCI/AppleUSBXHCI headers.
A UniXNU build supplies recorded XNU C++/C compile commands to compile
package/usb/QcomDwc3.cpp and its support objects. The script never opens a
device or writes firmware.
"""
from __future__ import annotations

from nx769j_soc import soc_root
import argparse
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
XDCI_NAMES = {
    179: 'XDCI_KEEP_CONFIGURATIONS', 227: 'XDCI_DESIRED_POWER',
    267: 'XDCI_TRANSPORT_ACTIVE', 268: 'XDCI_POWER_ON', 269: 'XDCI_POWER_OFF',
    270: 'XDCI_PARAMETERS', 275: 'XDCI_CONTROLLER_RESET',
    277: 'XDCI_PERIODIC_USAGE', 278: 'XDCI_PERIODIC_SET',
}
XHCI_NAMES = {188: 'XHCI_DESIRED_POWER', 315: 'XHCI_READ64', 317: 'XHCI_WRITE64'}


def require(value: bool, message: str) -> None:
    if not value:
        raise SystemExit(message)


def sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_record(path: Path) -> dict:
    text = path.read_text(encoding='utf8').strip()
    return json.loads(text[:-1] if text.endswith(',') else text)


def generate_abi(output: Path) -> dict:
    output.mkdir(parents=True, exist_ok=True)
    result = {}
    for label, fixture_name, class_name, names in (
            ('xdci', 'usb-xdci-24A446.json', 'AppleUSBXDCI', XDCI_NAMES),
            ('xhci', 'usb-xhci-24A446.json', 'AppleUSBXHCI', XHCI_NAMES)):
        fixture_path = ROOT / 'scripts' / fixture_name
        abi = json.loads(fixture_path.read_text(encoding='utf8'))
        slots = [(int(target, 16), int(diversity, 16)) for target, diversity in abi['slots']]
        methods = {int(key): value for key, value in abi['methods'].items()}
        pure_value = abi.get('pure_target')
        pure_target = (int(pure_value, 16) if isinstance(pure_value, str)
                       else int(pure_value) if pure_value is not None else slots[214][0])
        pure = {index for index, (target, _) in enumerate(slots) if target == pure_target}
        header = ('// Generated from the reviewed iOS 27 ABI fixture; opaque private storage only.\n'
                  '#pragma once\n#include <IOKit/IOService.h>\n')
        for slot, macro in names.items():
            header += f'#define {macro} {methods[slot]["name"]}\n'
        header += f'class {class_name} : public IOService {{\n OSDeclareAbstractStructors({class_name})\n'
        header += f' unsigned char originalPrivate[{abi["instance_size"]}-sizeof(IOService)];\npublic:\n'
        if label == 'xdci':
            header += ''' void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 bool terminate(IOOptionBits options=0) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn callPlatformFunction(const OSSymbol *,bool,void *,void *,void *,void *) override;
 IOReturn setPowerState(unsigned long,IOService *) override;
 unsigned long maxCapabilityForDomainState(IOPMPowerFlags) override;
 unsigned long initialPowerStateForDomainState(IOPMPowerFlags) override;
 IOReturn powerStateWillChangeTo(IOPMPowerFlags,unsigned long,IOService *) override;
 IOReturn powerStateDidChangeTo(IOPMPowerFlags,unsigned long,IOService *) override;
'''
        else:
            header += ''' void free() override;
 bool init(OSDictionary *properties=nullptr) override;
 IOReturn setProperties(OSObject *) override;
 bool didTerminate(IOService *,IOOptionBits,bool *) override;
 void systemWillShutdown(IOOptionBits) override;
 void registerService(IOOptionBits options=0) override;
 bool start(IOService *) override;
 void stop(IOService *) override;
 bool open(IOService *,IOOptionBits options=0,void *arg=nullptr) override;
 void close(IOService *,IOOptionBits options=0) override;
 bool handleOpen(IOService *,IOOptionBits,void *) override;
 void handleClose(IOService *,IOOptionBits) override;
 bool handleIsOpen(const IOService *) const override;
 bool terminate(IOOptionBits options=0) override;
 bool matchPropertyTable(OSDictionary *,SInt32 *) override;
 bool attach(IOService *) override;
 IOWorkLoop *getWorkLoop() const override;
 IOReturn message(UInt32,IOService *,void *arg=nullptr) override;
 void PMstop() override;
 IOReturn setPowerState(unsigned long,IOService *) override;
 unsigned long maxCapabilityForDomainState(IOPMPowerFlags) override;
 unsigned long initialPowerStateForDomainState(IOPMPowerFlags) override;
 IOReturn powerStateWillChangeTo(IOPMPowerFlags,unsigned long,IOService *) override;
 IOReturn powerStateDidChangeTo(IOPMPowerFlags,unsigned long,IOService *) override;
'''
        for index in range(abi.get('base_slots', 168), len(slots)):
            method = methods[index]
            suffix = '=0' if label == 'xdci' and index in pure else ''
            header += f' virtual {method["returns"]} {method["name"]}({method["parameters"]}){suffix};\n'
        header += f'}};\nstatic_assert(sizeof({class_name})=={abi["instance_size"]},"Original controller instance size");\n'
        destination = output / f'OriginalUsb{label.upper()}ABI.h'
        destination.write_text(header, encoding='utf8')
        result[label] = {
            'fixture': str(fixture_path.relative_to(ROOT)),
            'fixture_sha256': sha256(fixture_path),
            'header': str(destination),
            'header_sha256': sha256(destination),
            'slots': len(slots),
            'methods': len(methods),
        }
    return result


def table_from_header(path: Path) -> list[tuple[int, int]]:
    text = path.read_text(encoding='utf8')
    start = text.index('kQmpUsb3Init[]')
    body = text[start:text.index('};', start)]
    return [(int(offset, 16), int(value, 16))
            for offset, value in re.findall(r'\{0x([0-9a-f]+), 0x([0-9a-f]+)\}', body)]


def verify_phy_table(dtb: Path | None) -> dict:
    header = ROOT / 'package/usb/Nx769jUsbPhyTables.h'
    table = table_from_header(header)
    require(len(table) == 165, 'NX769J QMP table must contain 165 writes')
    report = {'header': str(header.relative_to(ROOT)), 'header_sha256': sha256(header), 'qmp_writes': len(table)}
    if dtb:
        sys.path.insert(0, str(ROOT / 'scripts'))
        import nx769j_stock_fdt as stock_fdt
        nodes = stock_fdt.tree(dtb.read_bytes())
        raw = nodes['/soc/ssphy@88e8000']['qcom,qmp-phy-init-seq']
        require(len(raw) == 165 * 8, 'NX769J QMP DT sequence length changed')
        sequence = [struct.unpack_from('>II', raw, offset) for offset in range(0, len(raw), 8)]
        require(sequence == table, 'NX769J QMP table differs from the stock DT sequence')
        repeater = nodes['/soc/qcom,spmi@c42d000/qcom,pm8550b@7/qcom,eusb2-repeater@fd00']
        require('qcom,param-override-seq' not in repeater and
                'qcom,host-param-override-seq' not in repeater,
                'NX769J repeater overrides require a reviewed table')
        report.update(dtb=str(dtb), dtb_sha256=sha256(dtb), sequence_match=True, repeater_tuning='none')
    return report


def compile_record(record_path: Path, source: Path, output: Path, language: str) -> dict:
    record = load_record(record_path)
    command = list(record['arguments'])
    rebuilt = []
    index = 0
    while index < len(command):
        item = command[index]
        if item == record.get('file'):
            rebuilt.append(str(source))
        elif item == '-o':
            rebuilt += ['-o', str(output)]
            index += 1
        elif item in ('-MF', '-MT', '-MJ'):
            index += 1
        elif item == '-xc':
            rebuilt += [item, 'c++' if language == 'c++' else 'c']
            index += 1
        else:
            rebuilt.append(item)
        index += 1
    rebuilt += ['-I', str(ROOT / 'package/usb'), '-I', str(ROOT / 'package'),
                '-I', str(soc_root(ROOT) / 'kits/Sm8650Platform')]
    result = subprocess.run(rebuilt, cwd=record.get('directory', ROOT), text=True, capture_output=True)
    output.with_suffix('.log').write_text(result.stdout + result.stderr, encoding='utf8')
    require(result.returncode == 0, f'compile failed: {source}')
    return {'source': str(source.relative_to(ROOT)), 'source_sha256': sha256(source),
            'object': str(output), 'object_sha256': sha256(output)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, default=ROOT / 'out/nx769j-usb')
    parser.add_argument('--dtb', type=Path)
    parser.add_argument('--cxx-record', type=Path)
    parser.add_argument('--c-record', type=Path)
    args = parser.parse_args()
    output = args.output.resolve()
    require(not output.exists(), '--output must name a new directory')
    output.mkdir(parents=True)
    report = {'schema': 'nx769j-usb-build-v1', 'abi': generate_abi(output),
              'phy': verify_phy_table(args.dtb), 'hardware_verified': False}
    if args.cxx_record:
        report['objects'] = [compile_record(args.cxx_record, ROOT / 'package/usb/QcomDwc3.cpp',
                                            output / 'QcomDwc3.o', 'c++')]
    if args.c_record:
        objects = report.setdefault('objects', [])
        for name in ('GeniI2c.c',):
            objects.append(compile_record(args.c_record, ROOT / 'package/usb' / name,
                                          output / (Path(name).stem + '.o'), 'c'))
        objects.append(compile_record(args.c_record, ROOT / 'package/QcomRpmh.c',
                                      output / 'QcomRpmh.o', 'c'))
    (output / 'report.json').write_text(json.dumps(report, indent=2, sort_keys=True) + '\n', encoding='utf8')
    print(json.dumps(report, indent=2, sort_keys=True))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
