# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay the stock target ARM parser for a verified command and named policy."""
# Adapted from ../native_boot/boot.py. Keep the R415 profile unchanged.
from hashlib import sha256
import json
from pathlib import Path
import subprocess
import tempfile


def replay(tree, line, *, verify, line_sha256, local, pe):
    values = verify(line)
    read, need = pe["read"], pe["require"]
    need(sha256(line.encode("ascii")).hexdigest() == line_sha256, "Wrong parser input")
    obj = tree/pe['OBJ']/'pexpert/DEVELOPMENT/bootargs.o'
    raw = read(obj, pe['STOCK'])
    need(all(key.encode() not in raw for key in (*local, 'offline-legacy-register',
         'offline-legacy-phase', 'nx769j_prelink_display_default')), 'Extra PExpert policy')
    recipe = json.loads(read(obj.with_suffix('.o.json'), pe['RECIPE']).decode().strip().rstrip(','))
    text = read(Path(recipe['file']), pe['ORIGINAL']).decode()
    start = text.index('typedef boolean_t (*argsep_func_t)')
    end = text.index('boolean_t\nPE_imgsrc_mount_supported', start)
    # Select the target ARM parser branch on the Linux x86 host.
    parser = text[start:end].replace('defined(__x86_64__)', 'defined(NX_TEST_X86)')
    checks = []
    for key, value in values.items():
        number = int(value, 0) if value else 1
        checks.append(f'assert(PE_parse_boot_argn("{key}",&n,sizeof(n)) && n=={number}u);')
    checks.append('assert(PE_parse_boot_argn("nx769j-fw",&n,sizeof(n)) && n==0x360047ffu);')
    for key in (*local, 'nx769j-a2d-mini', 'ca-free-wakeup', 'nx-j', 'nx-writer', 'nx-ub'):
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
                     stock_object=pe['STOCK'], stock_source=pe['ORIGINAL'], bytes=len(line),
                     free=pe['CAPACITY']-len(pe['SUFFIX'])-len(line), line_sha256=line_sha256)
