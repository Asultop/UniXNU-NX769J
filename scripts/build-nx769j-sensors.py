#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the isolated NX769J SSC client using the pinned NX789J wire codec."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import runpy
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
BOARD = ROOT/'package/sensors'
REF = ROOT/'3rds/nx789j-hakios-ios26'
REV = '2399474bf91ca7bde0b535b628e609440dfd3cf6'
WIRE = 'patches/xnu-12377/added/bsd/dev/redwood_sensors'
INPUTS = {'c': 'f2c47bf4655f54cef5d4f4e38d2ceb84c8cd801f30a5866e16331b96b8083712',
          'h': '13c7e18e73c42810e38e791d99dbdf10d7408458cb91b2a4123966320757321e'}


def verified(data, expected):
    if sha256(data).hexdigest() != expected:
        raise ValueError('Unrecognized sensor input')
    return data


def inventory(folder):
    """The Android handles are inventory only. SSC must supply the current SUIDs."""
    sys.path.insert(0, str(ROOT/'scripts'))
    try:
        import fdt
        from nx769j_adsp import check_handoff
    finally:
        sys.path.pop(0)
    blob = verified((folder/'android.dtb').read_bytes(),
                    '3665d7f18758282d8d3d14aa2665b1530059458f821d29e4ac8926a30b541368')
    check_handoff(blob)
    node = '/soc/remoteproc-adsp@03000000/glink-edge/qcom,adsp_qrtr'
    channels = [props for name, props in fdt.walk(blob) if name == node]
    if (len(channels) != 1 or channels[0].get('qcom,glink-channels') != b'IPCRTR\0'
            or channels[0].get('qcom,net-id') != struct.pack('>I', 2)
            or channels[0].get('qcom,no-wake-svc') != struct.pack('>I', 400)
            or channels[0].get('qcom,intents') != struct.pack('>6I', 2048, 5, 8192, 3, 17408, 2)):
        raise ValueError('Unexpected NX769J ADSP route')
    lines = verified((folder/'peripherals.txt').read_bytes(),
                     '8922a3bff08787dd68d4c759f33e8c4341aa1775f52ffd20ac20ab2c616c14e8').decode().splitlines()
    expected = dict(accelerometer='lsm6dso', gyroscope='lsm6dso', magnetic_field='ak0991x',
                    light='stk_stk3a7x', proximity='stk_stk3a7x')
    for name, model in expected.items():
        matches = [row for row in lines if f'type: android.sensor.{name}(' in row]
        if len(matches) != 1 or matches[0].split()[1] != model:
            raise ValueError('Unexpected sensor inventory for ' + name)
    return dict(remote='adsp', channel='IPCRTR', network=2, no_wake_service=400, sensors=expected)


def stage(out, repo=REF):
    sources = {}
    for ext, digest in INPUTS.items():
        data = subprocess.check_output(['git', '-C', repo, 'show', f'{REV}:{WIRE}.{ext}'])
        sources[ext] = verified(data, digest).decode()
    c, h = sources['c'], sources['h']
    # Keep only the fixed-buffer QMI, protobuf and integer conversion code.
    # Do not import the other board's FastRPC, storage, ALS or HID policies.
    hdr = h[h.index('/* ---- QRTR & QMI'):h.index('/* Stage 2 enable bitmask')]
    hdr += h[h.index('struct rw_ssc_suid {'):h.index('/* ---- Orientation Hysteresis')]
    hdr += h[h.index('bool     rw_f32_bits_to_milli'):h.index('bool rw_ssc_mount_matrix_is_valid')]
    body = c[c.index('static inline uint16_t\nrd_le16'):c.index(' * Section 4: Mount matrix')]
    body = body[:body.rindex('/* ===')]
    if body.count('0x10u, RW_SSC_SUSPEND_WAKEUP') != 1:
        raise ValueError('Unexpected SSC delivery policy')
    body = body.replace('0x10u, RW_SSC_SUSPEND_WAKEUP', '0x10u, RW_SSC_SUSPEND_NO_WAKEUP')
    # Do not report a truncated packet as a complete batch.
    limit = 'if (dispatched >= (int)RW_SSC_MAX_IND_EVENTS) {\n\t\t\t\tbreak;'
    if body.count(limit) != 1:
        raise ValueError('Unexpected SSC event limit')
    body = body.replace(limit, limit.replace('break;', 'return -1;'))
    out.mkdir(parents=True, exist_ok=False)
    note = '/* SPDX-License-Identifier: MPL-2.0\n * NX789J redwood_sensors wire subset, ' + REV + ' */\n'
    (out/'redwood_sensors.h').write_text(note + '#pragma once\n#include <stdint.h>\n#include <stdbool.h>\n'
                                        '#include <stddef.h>\n#ifdef __cplusplus\nextern "C" {\n#endif\n' +
                                        hdr + '\n#ifdef __cplusplus\n}\n#endif\n')
    (out/'redwood_sensors.c').write_text(note + '#include "redwood_sensors.h"\n#ifdef KERNEL\n'
                                        '#include <libkern/libkern.h>\n#else\n#include <string.h>\n#endif\n' + body)


def build(tree, out, android=None):
    if 'ios-27.0.1-24A446' not in tree.parts:
        raise ValueError('Expected the 24A446 XNU tree')
    survey = inventory(android) if android else None
    sys.path.insert(0, str(tree/'scripts'))
    from kernel_target import check_object
    compile_command = runpy.run_path(str(ROOT/'scripts/build-nx769j-battery.py'))['compile_command']
    stage(out)
    objects = []
    for source, recipe in ((out/'redwood_sensors.c', 'bsd/DEVELOPMENT/kern_exec.o.json'),
                           (BOARD/'Nx769jSsc.cpp', 'iokit/DEVELOPMENT/IOPlatformExpert.cpo.json')):
        path = tree/'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'/recipe
        record = json.loads(path.read_text().strip().rstrip(','))
        obj = out/(source.stem + '.o')
        cmd = compile_command(record, obj, source, tree)
        if '--target=arm64e-apple-ios27.0' not in cmd:
            raise ValueError('Unexpected sensor target')
        cmd += ['-I', str(out), '-mgeneral-regs-only', '-mstrict-align', '-Wframe-larger-than=2048']
        subprocess.run(cmd, cwd=record['directory'], check=True)
        check_object(obj.read_bytes(), obj.name)
        asm = subprocess.check_output(['llvm-objdump', '-d', '--no-show-raw-insn', obj], text=True)
        if re.search(r'^\s*[0-9a-f]+:\s+(?:f[a-z]+|.*\b[qvds][0-9]+[.,])', asm, re.M):
            raise ValueError('Unexpected FP or vector instruction')
        objects.append(obj)
    lib = out/'libNX769JSsc.a'
    subprocess.run(['llvm-ar', '--format=darwin', 'rcsD', lib, *objects], check=True)
    inputs = [out/'redwood_sensors.c', out/'redwood_sensors.h', BOARD/'Nx769jSsc.h',
              BOARD/'Nx769jSsc.cpp', *objects, lib]
    report = dict(reference=REV, originals=INPUTS, inventory=survey, hardware=False,
                  sha256={p.name: sha256(p.read_bytes()).hexdigest() for p in inputs})
    (out/'sensors.json').write_text(json.dumps(report, indent=2)+'\n')
    print('24A446 isolated SSC archive', report['sha256'][lib.name])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tree', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--android', type=Path, help='Saved android.dtb and peripherals.txt')
    args = parser.parse_args()
    build(args.tree.resolve(), args.out.resolve(), args.android)
