#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Check the unmodified XNU PExpert against the 24A446 menu and real consumers."""
from hashlib import sha256
import json
from pathlib import Path
import re
import runpy
import subprocess
import tempfile
import tomllib

HERE = Path(__file__).resolve().parent
BOARD = HERE.parents[3]
PE = runpy.run_path(str(BOARD/'scripts/build-nx769j-prelink-bootargs.py'))
need, read, args = (PE[k] for k in ('require', 'read', 'args'))
ORIGINAL = 'a216a263890ef21530d13fb67de3d38308f9b46d4b54358ea3b6dd0db4797be4'
LINE = 'd6ad66a79dd76b6d0ff6e52a079ad1c771229cf13bbcf91cafd520355fbff48f'
GOP = '60146a70e04a5f97089ae1563228b6a8b4832d6310c70e1f8796c3615d660830'
REMOVE = ('ca-free-wakeup=1', 'nx-writer=1', 'nx-ub=1', 'nx-j=1', 'offline-legacy-validate=1')
ADD = ('offline-legacy-register=1', 'offline-legacy-phase=4')
# All four defaults belong to the official LegacyDisplay implementation.
LOCAL = ('offline-legacy-gop', 'offline-legacy-validate', 'offline-legacy-pm', 'offline-legacy-transfer')


def generate(original):
    need(sha256(original.encode()).hexdigest() == ORIGINAL, 'Expected boot30')
    before = args(original)
    need(all(original.split().count(k) == 1 for k in REMOVE), 'Wrong parent options')
    line = ' '.join([v for v in original.split() if v not in REMOVE] + list(ADD))
    parsed = args(line)
    expected = {k: v for k, v in before.items() if k not in args(' '.join(REMOVE))}
    need(parsed == expected | args(' '.join(ADD)), 'Unexpected option change')
    verify(line)
    return line


def verify(line):
    values = args(line)
    need(sha256(line.encode()).hexdigest() == LINE, 'Unreviewed command line')
    need(len(line.encode('ascii')) + len(PE['SUFFIX']) <= PE['CAPACITY'], 'DarwinBoot overflow')
    need((set(PE['BCL_INPUTS']) | {PE['BCL'], *ADD, 'nx-irq=1', 'nx-clock=1', 'vsync=120',
         'nx-dpu=2', 'fb-gpu=1', 'nx769j-gpu-display-vote=1'}) <= set(line.split()), 'Lost board input')
    need(not values.keys() & {*LOCAL, 'fb-bgra', 'ca-free-wakeup', 'nx769j-a2d-mini',
                              'nx-writer', 'nx-j', 'nx-ub', 'gop-hw-vblank'}, 'Non-native override')
    need(tomllib.loads(PE['LOADER']['configuration'](line).decode())['entry'][0]['args'] == line,
         'UEFI menu mismatch')
    return values


def consumers(files, display):
    text = read(display/'NativeLegacyDisplay.cpp', GOP).decode()
    for key in LOCAL:
        expr = r'unsigned enabled=1;\s*PE_parse_boot_argn\("' + key + r'",&enabled,sizeof\(enabled\)\);'
        need(len(re.findall(expr, text)) == (2 if key.endswith('validate') else 1), 'Changed default ' + key)
    need('unsigned hwVb=1;PE_parse_boot_argn("gop-hw-vblank"' in text, 'Missing upstream VBlank')
    need('PE_parse_boot_argn("offline-legacy-phase", &phase' in (display/'LegacyDisplayProbe.cpp').read_text(),
         'Missing phase gate')
    found = {}
    for f in files:
        raw = f.read_bytes()
        for key in (*LOCAL, 'offline-legacy-register', 'offline-legacy-phase'):
            if key.encode() + b'\0' in raw:
                found.setdefault(key, []).append(f.name)
    for key in LOCAL:
        need(found.get(key) == ['libNativeLegacyDisplay.late.a'], 'Review other consumer of ' + key)
    need(sorted(found['offline-legacy-register']) == ['bsd_init.o', 'libNativeLegacyDisplay.late.a'] and
         found['offline-legacy-phase'] == ['libNativeLegacyDisplay.late.a'], 'Missing boot owner')
    return found


def replay(tree, line):
    values = verify(line)
    obj = tree/PE['OBJ']/'pexpert/DEVELOPMENT/bootargs.o'
    raw = read(obj, PE['STOCK'])
    need(all(key.encode() not in raw for key in (*LOCAL, 'offline-legacy-register',
         'offline-legacy-phase', 'nx769j_prelink_display_default')), 'Extra PExpert policy')
    recipe = json.loads(read(obj.with_suffix('.o.json'), PE['RECIPE']).decode().strip().rstrip(','))
    text = read(Path(recipe['file']), PE['ORIGINAL']).decode()
    start = text.index('typedef boolean_t (*argsep_func_t)')
    end = text.index('boolean_t\nPE_imgsrc_mount_supported', start)
    # Select the target ARM parser branch on the Linux x86 host.
    parser = text[start:end].replace('defined(__x86_64__)', 'defined(NX_TEST_X86)')
    checks = []
    for key, value in values.items():
        number = int(value, 0) if value else 1
        checks.append(f'assert(PE_parse_boot_argn("{key}",&n,sizeof(n)) && n=={number}u);')
    checks.append('assert(PE_parse_boot_argn("nx769j-fw",&n,sizeof(n)) && n==0x360047ffu);')
    for key in (*LOCAL, 'nx769j-a2d-mini', 'ca-free-wakeup', 'nx-j', 'nx-writer', 'nx-ub'):
        checks.append(f'n=1; assert(!PE_parse_boot_argn("{key}",&n,sizeof(n)) && n==1);')
    for key in ('offline-legacy-register', 'offline-legacy-phase'):
        short = ' '.join(v for v in line.split() if not v.startswith(key+'='))
        checks.append('cmd=' + json.dumps(short) + ';')
        checks.append(f'assert(!PE_parse_boot_argn("{key}",&n,sizeof(n)));')
    model = '''#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#define TRUE 1
#define FALSE 0
typedef int boolean_t;
static char *cmd;
static char *PE_boot_args(void){return cmd;}
''' + parser + '\nint main(void){uint32_t n=0;\ncmd=' + json.dumps(line+' nx769j-fw=0x360047FF') + ';\n'
    with tempfile.TemporaryDirectory(prefix='direct-pe-') as temp:
        host = Path(temp)/'parser'
        subprocess.run(['/usr/bin/cc','-B/usr/bin/', '-std=gnu11','-O2','-UNDEBUG','-Wall','-Werror',
                        '-Wno-unused-function','-x','c','-','-o',host],
                       input=model+'\n'.join(checks)+'\nreturn 0;}\n', text=True, check=True)
        subprocess.run([host], check=True, timeout=10)
    return obj, dict(positive=len(values)+1, absent=9, missing_required=2,
                     stock_object=PE['STOCK'], stock_source=PE['ORIGINAL'], bytes=len(line),
                     free=PE['CAPACITY']-len(PE['SUFFIX'])-len(line), line_sha256=LINE)
