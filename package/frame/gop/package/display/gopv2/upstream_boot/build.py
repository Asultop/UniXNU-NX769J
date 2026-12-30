#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage the upstream D94AP GOP command. Never modify the parent or a boot image."""
import argparse
from hashlib import sha256
import json
from pathlib import Path
import runpy
import tomllib


HERE = Path(__file__).resolve().parent
V2 = HERE.parent
PREVIOUS = runpy.run_path(str(V2/'boot/build.py'))
BOOT = PREVIOUS['BOOT']
BOARD = PREVIOUS['BOARD']
need, read, args, diff = [PREVIOUS[k] for k in ('need', 'read', 'args', 'diff')]
REMOVED = ('nx-writer=1', 'nx-ub=1', 'nx-j=1')
ADDED = 'fb-bgra=1'
PREVIEW = 'nx769j-a2d-mini=1'
PARENT = '5c5ad3939c8398da58b79c27020c69b2b2d0427b736bed8912969c5168ca20fd'
PARENT_LINE = 'a216a263890ef21530d13fb67de3d38308f9b46d4b54358ea3b6dd0db4797be4'
LINE = 'e2610f856eb9efc8efb1a1afc0645ca7fa8c161ffc36edd017f510ccd78cb068'
PAIR = 'e69c22adf4658d9d480fbeac6215066a1ecd303d9423f46c97590d4149b82882'
PLUGIN = '9a0f9295ab308d5950927ce736d69aa40f46f4ff62afe03f17be69a920923331'


def generate(original):
    parent = PREVIOUS['generate'](original)
    need(sha256(parent.encode()).hexdigest() == PARENT_LINE and
         all(parent.split().count(t) == 1 for t in REMOVED), 'Wrong parent command')
    return ' '.join([t for t in parent.split() if t not in REMOVED] + [ADDED, PREVIEW])


def check_line(line, original):
    need(line == generate(original) and sha256(line.encode()).hexdigest() == LINE,
         'Unexpected upstream command')
    parent = PREVIOUS['generate'](original)
    expected = PREVIOUS['check_line'](parent, original, True, True, True, True)
    for token in REMOVED:
        need(expected.pop(token.partition('=')[0]) == '1', 'Unexpected previous flag')
    expected['fb-bgra'] = expected['nx769j-a2d-mini'] = '1'
    effective = args(line) | args(' '.join(BOOT['DEFAULTS']))
    need(expected == effective and len(line.encode('ascii')) + len(BOOT['SUFFIX']) <= BOOT['CAPACITY'],
         'Inconsistent PExpert defaults or boot argument overflow')
    need(set(BOOT['BCL_INPUTS']) | {BOOT['BCL'], ADDED, 'ca-free-wakeup=1', 'fb-gpu=1',
         'nx-dpu=2', 'outside-splash-tail=0', 'nx-clock=1', 'nx-irq=1'} <= set(line.split()),
         'Lost power, storage, display or safety option')
    menu = BOOT['LOADER']['configuration'](line)
    need(tomllib.loads(menu.decode('ascii'))['entry'][0]['args'] == line, 'Changed EFI handoff')
    return effective


def check_plugin(plugin,expected=PLUGIN):
    current='0efe7e2f94bab952c1074ed7ca091605f881cbfe1b897ff7e2d8707b9e51284d'
    empty='bab3a09ffec249ab02a219346eb7543b19c4b257238c877a42637f28bf91ad96'
    handoff='a0d442c951865fb6fd4e8ea674ceac08c7c839233cacdd1ee455cc80c1687ae2'
    preflight='964ebbf31cd4fe301ea4ae4044e54aad02c5bb51d5000fb053147805d6234716'
    if expected in (current,empty,handoff,preflight):
        need(all(s in plugin for s in (b'_wsDrainSlot',b'initBLControl:',b'physical brightness control selected')),
             'Missing D94AP physical display or queue implementation')
    need(expected in (PLUGIN,current,empty,handoff,preflight,'3d33f21d73f734bb7c495cef83c070428874e161ad76230dd32b53bf0b509558') and
         sha256(plugin).hexdigest() == expected, 'Wrong signed NativeMetal binary')
    PREVIOUS['no_aop'](plugin, 'plugin')
    for name in ('kern.bootargs', 'backboardd', 'ca-free-wakeup=1', 'fb-bgra=1',
                 'beginExternalUpdate:usingSoftwareRenderer:', 'finishExternalUpdate:withFlags:debugInfo:',
                 'nextWakeupTime', 'framebufferFormat', 'hw.unixnu_dpu_ubwc_scanout',
                 'NM_DISABLE_UBWC_SCANOUT', 'NativeAdrenoMetal.publish'):
        need(name.encode() + b'\0' in plugin, 'Missing signed consumer ' + name)
    need(not any(t.encode() in plugin for t in REMOVED), 'Legacy presenter in plugin')


def check_consumers(kernel, plugin):
    """Called on the actual linked, uncompressed kernel and the paired Mach-O."""
    check_plugin(plugin)
    PREVIOUS['check_consumers'](kernel, plugin)
    BOOT['check_bcl_consumer'](kernel)
    for name in (b'fb-gpu\0', b'nx-dpu\0', b'NX769J GOP31 active=', b'NX769J GOP31 latch=',
                 b'nx769j-a2d-mini\0', b'NX769J GOP31 A2D n='):
        need(name in kernel, 'Missing kernel consumer ' + repr(name))
    for token in REMOVED:
        key = token.partition('=')[0].encode()
        need(key+b'\0' not in kernel and token.encode() not in kernel,
             'Old presenter key in kernel ' + token)


def build(base, stage, out, check=False):
    need(out == stage/'boot33' and not out.is_relative_to(BOARD) and not out.is_relative_to(base)
         and not out.is_symlink() and (out.is_dir() if check else not out.exists()),
         'Use a new private boot33 directory or --check')
    previous = stage/'boot30'
    workspace = base/'prelink-revival'
    report = json.loads(read(previous/'bootargs.json', PARENT))
    original = tomllib.loads(read(workspace/'uefi/menu136.toml', BOOT['MENU']).decode())['entry'][0]['args']
    resident = read(base/'r385-dpu/inputs/cmdline', BOOT['R385'])[:-1].decode('ascii')
    prior = read(previous/'bootargs.txt', PARENT_LINE).decode('ascii')
    need(prior == PREVIOUS['generate'](original) and report['line_sha256'] == PARENT_LINE and
         report['slot'] == 1030 and report['object_sha256'] == PREVIOUS['OBJ'] and
         report['prelink_bcl'] and report['board_smmu'], 'Changed boot30 binding')
    line = generate(original)
    effective = check_line(line, original)
    change = diff(args(prior), args(line))
    need(change == dict(added=[ADDED, PREVIEW], omitted=sorted(REMOVED), changed={}), 'Wrong option delta')
    release = workspace/'release'
    obj = read(previous/'bootargs.o', PREVIOUS['OBJ'])
    need(read(release/'bootargs.o', report['object_sha256']) == obj, 'PExpert mismatch')
    source = read(release/'bootargs.c', report['source_sha256']).decode()
    header = read(release/BOOT['INCLUDE'], report['header_sha256']).decode()
    replay = BOOT['replay'](source, header, line, effective)
    before = report['parser_replay'].copy()
    before['integer_reads'] -= len(REMOVED) - 2
    need(before == replay, 'PExpert parser coverage mismatch')
    pair = runpy.run_path(str(V2/'upstream_client/pair.py'))
    root = workspace/'compositor31'
    payload = root/'pair'
    signed = json.loads(read(payload/'pair.json', PAIR))
    need(signed == pair['verify_pair'](workspace/'compositor25/pair', root, payload) and
         signed['plugin_sha256'] == PLUGIN, 'Wrong signed build')
    entries = pair['decode_addon'](read(payload/'gpuaddon', signed['gpuaddon_sha256']))
    check_plugin(entries['addons/'+pair['PLUGIN']][1])
    # The final kernel does not exist at this stage. The packer calls
    # check_consumers on its actual MH_FILESET, never on the old kernel.
    report.update(bytes=len(line), free=BOOT['CAPACITY']-len(line)-len(BOOT['SUFFIX']),
                  line_sha256=LINE, parser_replay=replay, prelink_ubwc=False, joint=False,
                  r136_wire_diff=diff(args(original), args(line)),
                  r136_effective_diff=diff(args(original), effective),
                  r385_effective_diff=diff(args(resident), effective),
                  upstream_gop=dict(parent=PARENT, prior_command=PARENT_LINE, delta=change,
                                    pair=PAIR, plugin=PLUGIN, ubwc_mode_source='NativeAdreno QUERY', a2d_mini=True,
                                    requires_linked_consumer_check=True))
    report['decisions'][4] = 'Use the upstream signed BGRA selector and NativeAdreno UBWC negotiation.'
    report['decisions'][8] = 'Keep the official GPU handoff and the single display SMMU owner.'
    report['decisions'].append('Retire the NX writer, companion and joint submission command options.')
    if not check:
        out.mkdir()
    for name, raw in [('bootargs.o', obj), ('bootargs.txt', line.encode('ascii')),
                      ('bootargs.json', (json.dumps(report, indent=2)+'\n').encode())]:
        if not check:
            with (out/name).open('xb') as f:
                f.write(raw)
        need(read(out/name) == raw, 'Inconsistent output ' + name)
    print('PASS', LINE, report['bytes'], report['free'], replay,
          sha256((out/'bootargs.json').read_bytes()).hexdigest())


if __name__ == '__main__':
    cli = argparse.ArgumentParser(description=__doc__)
    for name in ('base', 'stage', 'out'):
        cli.add_argument('--'+name, type=lambda p: Path(p).resolve(), required=True)
    cli.add_argument('--check', action='store_true')
    build(**vars(cli.parse_args()))
