#!/usr/bin/env python3
"""Prepare and verify the 24A446 fileset arguments and the local PExpert object.

Use --tree for the R87 tree, --out for prelink-revival/release and --check
to verify an existing output without rewriting it. The EFI suffix includes
the separating space and the final NUL. No boot image is edited.
--bcl reuses the verified PExpert build from the sibling release directory.
Only the capped EPSS observer consumes this fileset-specific option.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import runpy
import subprocess
import sys
import tempfile
import tomllib

BOARD = Path(__file__).resolve().parents[1]
if str(BOARD/'scripts') not in sys.path:
    sys.path.insert(0, str(BOARD/'scripts'))
LOADER = runpy.run_path(str(BOARD/'scripts/build-nx769j-prelink-uefi.py'))
OBJ = 'build/xnu/ios-obj/DEVELOPMENT_ARM64_BCM2837'
ORIGINAL = 'd1e3aba9f4e36ae257b1c034be43aa7b0f5d132be9b10ea615c59b25fde47abf'
STOCK = 'bb40c093867b8783bbaa88a82b23913b21094f02155bb7f9f039cfd7423e2b83'
RECIPE = '6794b7b01bd3bc5b369aca51b7a26a1ae0e7f1eca6c1355ad5e9c64015c51b37'
LEGACY = '1957fd950fa0bb31b2034a2de551d42460d480deb59019984f6725d76479cbe5'
DISPLAY = '316f595cca002c340391252d3a826eb9d31e0af0a11b838519a732fa774c9cd0'
MENU = 'ce9549abe35af74b98f97a73efeaefcd71ed88ed6d24070461f8f0ac039a25a2'
R136 = 'ae2b30e8762df327adee40cd60f31e595f063d422c6b07d4f2dbd70b4413561d'
R385 = '0dba04248786a47d9b66ddb6197d5928bd62c3d1615add7d5b9e757d04f6bdb1'
SUFFIX = b' nx769j-fw=0x00000000\0'
CAPACITY = 1024
BCL = 'nx-pl-bcl=1'
BCL_MARKER = b'NX769J BCL prelink enabled=%u period_ms=50 good=8 max_mv=4650\n'
BCL_INPUTS = ('nx-pl=1', 'nx-hfs=1', 'nx769j-keys=1', 'nx769j-power-ro=1', 'nx769j-kick=1',
              'nx769j-epss=1', 'nx769j-pmic-ro=1', 'nx769j-cdc-wd=1', 'nx769j-cdc-early=1',
              'nx769j-ufs-ro=1', 'native-ufs-root=1', 'nx769j-batt=2')
DEFAULTS = ('offline-legacy-register=1', 'offline-legacy-phase=4', 'offline-legacy-gop=1',
            'offline-legacy-pm=1', 'offline-legacy-transfer=1')
EXTRA = ('nx-hfs=1', 'nx-irq=1', 'nx769j-pmic-ro=1', 'nx769j-plain-clock=1',
         'nx769j-gpu-display-vote=1', 'nx-writer=1', 'nx-pl=1')
GATES = ('nx-pl', 'nx-hfs', 'offline-mobile-graphics-load', 'offline-legacy-validate',
         'offline-legacy-cpu-present')
INCLUDE = 'Nx769jPrelinkBootArgs.inc'


def require(ok, why):
    if not ok:
        raise ValueError(why)


def digest(raw):
    return hashlib.sha256(raw).hexdigest()


def read(path, pin=None):
    require(path.is_file() and not path.is_symlink(), 'Missing or redirected input ' + str(path))
    data = path.read_bytes()
    require(pin is None or digest(data) == pin, 'Changed input ' + str(path))
    return data


def args(line):
    require(line.isascii() and line.isprintable() and ' '.join(line.split()) == line, 'Noncanonical command line')
    result = {}
    for token in line.split():
        name, _, value = token.partition('=')
        require(name not in result, 'Repeated kernel argument ' + name)
        result[name] = value
    return result


def generate(original, bcl=False, ubwc=False, board_smmu=False, joint=False):
    require(digest(original.encode()) == R136 and len(original) == 1002, 'Not the R136 command line')
    require(set(DEFAULTS) <= set(original.split()), 'Legacy default missing from R136')
    tokens = [token for token in original.split() if token not in DEFAULTS] + list(EXTRA)
    if bcl:
        require(set(BCL_INPUTS) <= set(tokens), 'Missing prelink power input')
        tokens.append(BCL)
    if ubwc:
        require(bcl and tokens.count('nx769j-plain-clock=1') == 1 and 'nx-writer=1' in tokens,
                'UBWC requires the supervised BCL and writer profile')
        # Only the paired kern_exec clock consumer uses the shorter spelling.
        # The signed plugin reads the literal nx-ub token via kern.bootargs.
        tokens[tokens.index('nx769j-plain-clock=1')] = 'nx-clock=1'
        tokens.append('nx-ub=1')
    if board_smmu:
        require(ubwc and tokens.count('dpu-scanout=2')==1,'Require a single NX display owner')
        tokens[tokens.index('dpu-scanout=2')]='nx-dpu=2'
    if joint:
        require(board_smmu and ubwc and bcl, 'Joint submission requires the paired board and signed GPU profile')
        tokens.append('nx-j=1')
    return ' '.join(tokens)


def check_line(line, original, bcl=False, ubwc=False, board_smmu=False, joint=False):
    require(len(line.encode('ascii')) + len(SUFFIX) <= CAPACITY, 'DarwinBoot argument overflow')
    tokens = args(line)
    require(line == generate(original, bcl, ubwc, board_smmu, joint), 'Unexpected handoff, security or display option')
    if ubwc:
        require(tokens.get('nx-ub')=='1' and tokens.get('nx-clock')=='1' and
                'nx769j-plain-clock' not in tokens, 'Missing compressed scanout and clock options')
    else:
        require('nx-ub' not in tokens and 'nx-clock' not in tokens,'Unexpected compressed scanout')
    require(not (tokens.keys() & {'cpus', 'nx769j-fw', 'nx-rgb', 'platform-sleep',
                                  'nx769j-opp-ro', 'log', 'gpu-addon'}), 'Reserved or unsupported option')
    require(all(tokens.get(k) == '1' for k in GATES), 'Display defaults unavailable')
    effective = tokens | args(' '.join(DEFAULTS))
    original_values=args(original)
    if board_smmu:
        # Keep the legacy UFS parser dark. It owns only a four-slot table.
        require(original_values.pop('dpu-scanout')=='2' and tokens.get('nx-dpu')=='2' and
                not tokens.keys() & {'dpu','dpu-scanout','nx769j-display-smmu'},
                'No second SMMU publisher may see a mode')
    require(all(effective.get(k) == v for k,v in original_values.items()), 'Changed R136 semantics')
    menu = LOADER['configuration'](line)
    require(tomllib.loads(menu.decode('ascii'))['entry'][0]['args'] == line, 'Menu round-trip changed arguments')
    return effective


def check_bcl_consumer(kernel):
    # Preserve the global BCL key for other profiles. Only the isolated
    # prelink worker uses this token. An old EPSS archive must fail pairing.
    for marker in (BCL_MARKER, b'nx-pl-bcl\0', b'NX769J BCL routes sid1=',
                   b'NX769J PLPOWER source=sid7', b'NX769J BCL window samples='):
        require(marker in kernel, 'Missing prelink BCL consumer or live power owner')


def transform(raw):
    old = b'boolean_t\nPE_parse_boot_argn(\n'
    body = b'\treturn PE_parse_boot_argn_internal(PE_boot_args(), arg_string, arg_ptr, max_len, FALSE);'
    require(digest(raw) == ORIGINAL and raw.count(old) == raw.count(body) == 1, 'Wrong PExpert parser')
    return raw.replace(old, b'#include "Nx769jPrelinkBootArgs.inc"\n\n'+old).replace(body,
        b'\tchar *args = PE_boot_args();\n'
        b'\tif (PE_parse_boot_argn_internal(args, arg_string, arg_ptr, max_len, FALSE)) return TRUE;\n'
        b'\treturn nx769j_prelink_display_default(args, arg_string, arg_ptr, max_len);')


def replay(source, header, line, effective):
    """Exercise the original numeric and string parser with the staged fallback."""
    begin = source.index('typedef boolean_t (*argsep_func_t)')
    end = source.index('boolean_t\nPE_imgsrc_mount_supported')
    code = source[begin:end].replace('#include "Nx769jPrelinkBootArgs.inc"', header)
    code = code.replace('defined(__x86_64__)', 'defined(NX_TEST_X86)')
    checks = []
    for key,value in effective.items():
        number = int(value, 0) if value else 1
        checks.append(f'    assert(query("{key}") == {number}u);')
    tests = [
        '    assert(query("nx769j-fw") == 0x360047ffU);',
        '    assert(!PE_parse_boot_argn("offline-legacy-retire",&n,sizeof(n)));',
        '    assert(!PE_parse_boot_argn("offline-legacy-register",NULL,0));',
        '    assert(!PE_parse_boot_argn("offline-legacy-phase",&wide,sizeof(wide)));',
        '    assert(!PE_parse_boot_arg_str("offline-legacy-phase",s,sizeof(s)));',
        '    assert(query("nx-ub")==1 && query("nx-clock")==1);' if 'nx-ub' in effective
        else '    assert(!PE_parse_boot_argn("nx-ub",&n,sizeof(n)));',
    ]
    if 'nx-dpu' in effective:
        tests.extend(['    assert(!PE_parse_boot_argn("dpu-scanout",&n,sizeof(n)));',
                      '    assert(!PE_parse_boot_argn("dpu",&n,sizeof(n)));',
                      '    assert(query("nx-dpu")==2);'])
    for gate in GATES:
        other = ' '.join(x for x in line.split() if x.partition('=')[0] != gate)
        for variant in (other, other+' '+gate+'=0'):
            tests += ['    cmd='+json.dumps(variant)+';',
                      '    assert(!PE_parse_boot_argn("offline-legacy-phase",&n,sizeof(n)));']
    tests += ['    cmd='+json.dumps(' '.join(k+'=1' for k in GATES)+' offline-legacy-phase=2 offline-legacy-pm=0')+';',
              '    assert(query("offline-legacy-phase")==2 && query("offline-legacy-pm")==0);',
              '    cmd="nx-pl=1"; assert(!PE_parse_boot_argn("offline-legacy-register",&n,sizeof(n)));']
    model = '''#include <assert.h>
#include <stdint.h>
#include <stdbool.h>
#include <string.h>
#define TRUE 1
#define FALSE 0
typedef int boolean_t;
static char *cmd;
static char *PE_boot_args(void){return cmd;}
'''
    model += code + '''
static uint32_t query(const char *key){
    uint32_t n=0; assert(PE_parse_boot_argn(key,&n,sizeof(n))); return n;
}
int main(void){
    char s[16]; uint32_t n=0; uint64_t wide=0;
    cmd=''' + json.dumps(line+' nx769j-fw=0x360047FF') + ';\n'
    model += '\n'.join(checks+tests)+'\n    return 0;\n}\n'
    with tempfile.TemporaryDirectory() as tmp:
        host = Path(tmp)/'parser'
        subprocess.run(['cc','-std=gnu11','-O2','-UNDEBUG','-Wall','-Werror','-Wno-unused-function',
                        '-x','c','-','-o',host],input=model,text=True,check=True)
        subprocess.run([host], check=True, timeout=10)
    return dict(integer_reads=len(checks)+1, missing_or_disabled_gates=2*len(GATES),
                explicit_overrides=2, string_and_size_checks=True)


def difference(before, after):
    return dict(added=sorted(f'{k}={after[k]}' for k in after.keys()-before.keys()),
                omitted=sorted(f'{k}={before[k]}' for k in before.keys()-after.keys()),
                changed={k:[before[k],after[k]] for k in sorted(before.keys() & after.keys()) if before[k]!=after[k]})


def build(tree, out, check=False, bcl=False, ubwc=False, board_smmu=False, joint=False):
    tree = tree.resolve()
    require(not out.is_symlink() and not out.resolve().is_relative_to(tree), 'Isolate the output directory')
    out = out.resolve()
    parent = out.parent
    history = parent.parent
    raw_menu = read(parent/'uefi/menu136.toml', MENU)
    original = tomllib.loads(raw_menu.decode())['entry'][0]['args']
    evidence = history/'r136-r103-ufs'
    require(json.loads(read(evidence/'candidate/repack.json'))['kernel_args'] == original, 'R136 receipt mismatch')
    capture = read(evidence/'handset/cdc.raw')
    require(capture.count(b'args '+original.encode()+b' nx769j-fw=0x360047FF\r') == 1, 'R136 CDC line mismatch')
    prior = read(history/'r385-dpu/inputs/cmdline',R385)
    require(prior[-1:] == b'\0' and prior.count(b'\0') == 1, 'Incorrect R385 command encoding')
    resident = prior[:-1].decode('ascii')
    baseline = args(resident)
    require(all(token in resident.split() for token in EXTRA[:-1]), 'R385 options changed')
    driver = read(parent/'uefi/staging/DarwinBootPkg/Driver/DarwinBoot.c')
    require(all(s in driver for s in (b'CommandLine[1024];', b'sizeof (" nx769j-fw=0x00000000")',
                b'" nx769j-fw=0x%02x"', b'Index >= sizeof (CommandLine) - 1')) and
                not any(token.partition('=')[0].encode() in driver for token in DEFAULTS),
            'Changed firmware handoff or moved a firmware option')
    legacy = read(tree/'build/native-legacy-display/NativeLegacyDisplay.cpp',LEGACY)
    read(parent/'display/NativeLegacyDisplay.late.o',DISPLAY)
    for token in DEFAULTS:
        name = token.partition('=')[0]
        require(('PE_parse_boot_argn("'+name+'"').encode() in legacy, 'Missing legacy consumer '+name)
    line = generate(original,bcl,ubwc,board_smmu,joint)
    effective = check_line(line,original,bcl,ubwc,board_smmu,joint)
    original_source = tree/'.cache/xnu-work/pexpert/gen/bootargs.c'
    source = transform(read(original_source,ORIGINAL))
    header = read(BOARD/'package/cpu'/INCLUDE)
    tests = replay(source.decode(),header.decode(),line,effective)
    root = tree/OBJ
    stock = root/'pexpert/DEVELOPMENT/bootargs.o'
    read(stock,STOCK)
    recipe = json.loads(read(stock.with_suffix('.o.json'),RECIPE).decode().strip().rstrip(','))
    slots = (root/'link.filelist').read_text().splitlines()
    require(slots.count(str(stock)) == 1 and sum(Path(p).name == stock.name for p in slots)==1,
            'Missing unique PExpert slot')
    cmd = recipe['arguments'].copy()
    require(recipe['directory'] == str(stock.parent) and '-mkernel' in cmd and
            cmd[1:6] == ['-xc',str(original_source),'-o','bootargs.o','--target=arm64e-apple-ios27.0'] and
            not any('RESIDENT_IO' in s or s.startswith(('-M','@')) for s in cmd), 'Unexpected R87 recipe')
    obj = out/'bootargs.o'
    cmd[2], cmd[4] = str(out/'bootargs.c'), str(obj)
    cmd.extend(['-iquote',str(original_source.parent)])
    expected = {'bootargs.c':source, INCLUDE:header, 'bootargs.txt':line.encode('ascii')}
    if bcl:
        # The policy is explicit on the wire. Slot 1030 never gets a new
        # default or depends on a second compilation's debug path.
        prior_release = parent/'release'
        require(out != prior_release.resolve(), 'Keep the original PExpert build')
        build(tree, prior_release, check=True)
        receipt = json.loads(read(prior_release/'bootargs.json'))
        require(receipt['slot'] == slots.index(str(stock)) == 1030 and
                receipt['source_sha256'] == digest(source) and receipt['header_sha256'] == digest(header),
                'PExpert baseline mismatch')
        expected['bootargs.o'] = read(prior_release/'bootargs.o',receipt['object_sha256'])
        cmd = receipt['cmd']
    if not check:
        out.mkdir(parents=True,exist_ok=True)
        require(not any(os.path.lexists(out/f) for f in (*expected,'bootargs.log','bootargs.json','bootargs.o')),
                'An output already exists. Verify it with --check')
        for name,data in expected.items():
            with (out/name).open('xb') as stream:
                stream.write(data)
        if not bcl:
            with (out/'bootargs.log').open('xb') as log:
                subprocess.run(cmd,cwd=stock.parent,stdout=log,stderr=subprocess.STDOUT,check=True)
    for name,data in expected.items():
        require(read(out/name)==data,'Changed fileset input '+name)
    blob = read(obj)
    require(blob[:16].hex() == 'cffaedfe0c0000010200008001000000' and
            all((x.partition('=')[0]+'\0').encode() in blob for x in (*DEFAULTS,*GATES)),
            'Missing arm64e PExpert defaults')
    for flag in ('-ju','-jgU'):
        def symbols(file):
            return set(subprocess.check_output(['llvm-nm',flag,file],text=True).splitlines())
        require(symbols(obj)==symbols(stock),'Unexpected PExpert object dependencies')
    report = dict(profile='ios-27.0.1-24A446', format='MH_FILESET', hardware_tested=False,
        r136_menu_sha256=MENU, r136_cmd_sha256=R136, r385_cmd_sha256=R385, loader_sha256=digest(driver),
        r136_bytes=len(original), r385_bytes=len(resident), bytes=len(line), capacity=CAPACITY,
        reserved_suffix_nul=len(SUFFIX), free=CAPACITY-len(SUFFIX)-len(line),
        line_sha256=digest(line.encode()), defaults=DEFAULTS, gates=GATES, parser_replay=tests,
        r136_wire_diff=difference(args(original),args(line)), r136_effective_diff=difference(args(original),effective),
        r385_effective_diff=difference(baseline,effective), slot=slots.index(str(stock)), stock=str(stock),
        source_sha256=digest(source), base_source_sha256=ORIGINAL, header_sha256=digest(header),
        object_sha256=digest(blob), stock_sha256=STOCK, recipe_sha256=RECIPE, cmd=cmd,
        legacy_source_sha256=LEGACY, legacy_object_sha256=DISPLAY,
        decisions=['Keep all R136 integrity, CPU1, watchdog, diagnostics, Data and recovery options.',
                   'Use the prelink EPSS observer, HFSX geometry and verified root policy.',
                   'Keep the original wired verification tables and 524288-page compressor limit.',
                   'The HFSX prelink adapter validates its own Data identity and size.',
                   'The fileset presenter has no qualified direct UBWC lease. Omit nx-ub and nx-rgb.',
                   'The clock requires the EFI stamp and nx769j-pmic-ro. Fan control is compiled into Keys.'])
    if bcl:
        report.update(prelink_bcl=True, reused_pexpert_sha256=digest(read(prior_release/'bootargs.json')))
        report['decisions'].append('Use the existing Keys observer for both BCL banks. No ADSP grant is implied.')
    if ubwc:
        report.update(prelink_ubwc=True)
        report['decisions'][4]='Use nx-ub=1 only with the validated paired display and the nx-clock spelling.'
    if board_smmu:
        report['board_smmu']=True
        report['decisions'].append('Only the board DPU and backboardd mode consumers read nx-dpu. NativeUfs leaves bank 3 untouched.')
    if joint:
        report.update(joint=True)
        report['decisions'].append('Require the signed same-job companion, the three producer hooks and the board-only mapper.')
    result = (json.dumps(report,indent=2)+'\n').encode()
    if not check:
        with (out/'bootargs.json').open('xb') as stream:
            stream.write(result)
    require(read(out/'bootargs.json')==result,'Changed boot argument evidence')
    print(f'R136 {len(original)} B, prelink {len(line)} B, firmware + NUL {len(SUFFIX)} B, free {report["free"]} B')
    print('Verified',obj,'slot',report['slot'],'sha256',report['object_sha256'])


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('--tree',required=True,type=Path)
    p.add_argument('--out',required=True,type=Path)
    p.add_argument('--check',action='store_true')
    p.add_argument('--bcl',action='store_true',help='Require a matching prelink BCL observer')
    p.add_argument('--ubwc',action='store_true',help='Request the gated dual-pipe companion with the paired clock consumer')
    p.add_argument('--board-smmu',action='store_true',help='Select the single board display mapper without arming NativeUfs')
    p.add_argument('--joint',action='store_true',help='One GPU job for the linear and compressed destination')
    build(**vars(p.parse_args()))
