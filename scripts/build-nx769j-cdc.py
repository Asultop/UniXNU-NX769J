#!/usr/bin/env python3
"""Build the NX769J single-port CDC probe with the selected XNU C compiler."""
import json
import os
import subprocess
from pathlib import Path

from kernel_target import check_object
from nx769j_edl_image import check_edl_text

ROOT = Path(__file__).resolve().parents[1]
DEVICE = Path(os.environ.get('UNIXNU_DEVICE') or ROOT.parent / 'UniXNU-NX769J')
RECORD = ROOT / 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837/osfmk/DEVELOPMENT/startup.o.json'


def build(record, sources, out):
    out.mkdir(parents=True, exist_ok=True)
    build_id = os.environ.get('UNIXNU_IPSW_BUILD', '20F66')
    if build_id not in ('20F66', '24A446'):
        raise ValueError(f'Unsupported CDC target: {build_id}')
    objects = []
    native_observer=build_id=='24A446' and os.environ.get('XNU_RESIDENT_DRIVERS')=='1'
    orderly = os.environ.get('NX769J_ORDERLY_EDL', '0')
    if orderly not in ('0', '1') or (orderly == '1' and (not native_observer or
            os.environ.get('XNU_RESIDENT_IO') != '1')):
        raise ValueError('Orderly EDL requires the native resident observer')
    capture = os.environ.get('NX769J_AIR_CAPTURE', '0')
    if capture not in ('0', '1') or (capture == '1' and
            (orderly != '1' or os.environ.get('NX769J_METAL_PROFILE') != 'r272' or
             os.environ.get('NX769J_HFS_SHADOW') != '1' or os.environ.get('NX769J_HFS_16G', '0') != '0' or
             os.environ.get('NX769J_HFS_SHADOW_GROW') != '1' or os.environ.get('NX769J_ROOT_IDENTITY') != '1')):
        raise ValueError('AIR capture needs an orderly R272 shadow')
    units = ['Nx769jCdc'] if native_observer else ['Dwc3', 'QcomUsbQualify', 'QcomUsbDmaDomain', 'Nx769jEdl', 'Nx769jCdc']
    panel = build_id == '24A446' and os.environ.get('XNU_NATIVE_LEGACY_DISPLAY') == '1' and not native_observer
    if panel:
        units.append('Nx769jPanel')
    for name in units:
        obj = out / (name + '.o')
        args = iter(record['arguments'])
        command = []
        for arg in args:
            if arg in ('-MJ', '-MF', '-MT', '-MQ', '--serialize-diagnostics'):
                next(args)
            elif arg in ('-MD', '-MMD', '-MP'):
                continue
            elif arg == '-o':
                next(args)
                command.extend(('-o', str(obj)))
            else:
                command.append(str(sources / (name + '.c')) if arg == record['file'] else arg)
        if build_id == '24A446':
            command.extend(['-DNX769J_CDC_EARLY=1', '-DNX769J_CDC_BUILD="24A446"'])
            if native_observer:
                command.append('-DNX769J_OBSERVER_USB_STATUS=1')
                if os.environ.get('XNU_RESIDENT_IO')=='1':
                    command.append('-DNX769J_RESIDENT_IO=1')
                    if orderly == '1':
                        command.append('-DNX769J_ORDERLY_EDL=1')
                        if capture == '1':
                            command.append('-DNX769J_AIR_CAPTURE=1')
                    if os.environ.get('NX769J_FAN_AUTO') == '1':
                        command.append('-DNX769J_FAN_AUTO=1')
            else:
                command.append('-DNX769J_CDC_LATE_FEATURES=1')
        if panel:
            command.append('-DNX769J_BOOT_PANEL=1')
        command.append(f'-ffile-prefix-map={DEVICE}=/nx769j')
        subprocess.run(command, cwd=record['directory'], check=True)
        data = obj.read_bytes()
        check_object(data, name)
        if name == 'Nx769jCdc' and not native_observer:
            check_edl_text(data)
        objects.append(obj)
    archive = out / 'libNX769JCdc.a'
    subprocess.run(['xcrun', 'libtool', '-static', '-o', str(archive), *objects], check=True)
    return archive


if __name__ == '__main__':
    print(build(json.loads(RECORD.read_text().strip().rstrip(',')), DEVICE / 'package/usb', ROOT / 'build/nx769j-cdc'))
