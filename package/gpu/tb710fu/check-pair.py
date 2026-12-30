#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Inspect TB710FU hook consumers, providers and display owner receipts."""
from pathlib import Path
from hashlib import sha256
import argparse
import json
import re
import subprocess

def run(*args):
    return subprocess.check_output(args, text=True)
def check(condition, message):
    if not condition:
        raise ValueError(message)
def digest(path):
    return sha256(path.read_bytes()).hexdigest()
def strong(obj,names):
    rows=run('llvm-nm','-gm',obj).splitlines()
    for name in names:
        matches=[s for s in rows if s.endswith(' _'+name)]
        check(len(matches)==1 and ') external ' in matches[0] and '(undefined)' not in matches[0]
              and 'weak' not in matches[0], 'Missing strong definition '+name+' in '+str(obj))
def calls(obj, expected):
    asm=run('llvm-objdump','--macho','-d',obj)
    for sym,count in expected.items():
        found=len(re.findall(r'\bb(?:l)?\s+_'+re.escape(sym)+r'\s*$',asm,re.M))
        check(found>=count, f'{obj.name} calls {sym} {found} times, expected at least {count}')
def verify(args):
    gpu=args.gpu.resolve()
    display=args.display.resolve()
    src=Path(__file__).resolve().parent/'hooks'
    bridge='Tb710fuBridge.cpp'
    hooks=['tb710fu_'+n for n in ('power_mode','interaction_started','backlight_is_off','governor_wait','touch_last_mach')]
    exports=hooks+['nx769j_tb_vote_receipt','nx769j_tb_latch']
    receipt=json.loads((gpu/'gpu-build.json').read_text())
    check(receipt['target']=='arm64e-apple-ios27.0','Wrong target')
    for name in [bridge,'apply_power.py']:
        check([v for k,v in receipt['bridge_inputs'].items() if Path(k).name==name]==[digest(src/name)],
              'Wrong '+name+' fingerprint')
    index='object_hashes' if isinstance(receipt['objects'],list) else 'objects'
    if index=='object_hashes':
        check(receipt['tb_bridge'] is True and receipt['objects'].count('GpuPower.o')==1 and
              receipt['objects'].count('Tb710fuBridge.o')==1,'Missing live bridge or duplicate unit')
    if not args.objects_only:
        check(receipt.get('qualified_for_pair_check') is True and index=='object_hashes',
              'Only paired candidates can be checked with a display receipt')
    for container,name in [(index,'GpuPower.o'),(index,'Tb710fuBridge.o'),
                           ('archive','NX769JGpu.combined.o'),('archive','libNX769JGpu.a')]:
        check([v for k,v in receipt[container].items() if Path(k).name==name]==[digest(gpu/name)],
              'Wrong '+name+' fingerprint')
    combined=gpu/'NX769JGpu.combined.o'
    strong(combined,exports)
    check('(undefined) external _nx769j_last_touch_abs' in run('llvm-nm','-gm',combined),
          'GPU did not require a strong Goodix provider')
    calls(gpu/'GpuPower.o',{'tb710fu_touch_last_mach':1,'tb710fu_governor_wait':1})
    calls(gpu/'Tb710fuBridge.o',{'nx769j_last_touch_abs':1,'nx769j_tb_vote_receipt':1,
          'tb710fu_backlight_is_off':1,'tb710fu_power_mode':1,'thread_wakeup_prim':1,
          'ml_at_interrupt_context':1,'ml_get_interrupts_enabled':1,'get_preemption_level':1,
          'assert_wait_timeout':1,'clear_wait':1,'thread_block':1})
    strong(display/'GoodixTouch.o',['nx769j_last_touch_abs'])
    calls(display/'GoodixTouch.o',{'tb710fu_interaction_started':2})
    calls(display/'Nx769jResidentPresenter.o',{'nx769j_tb_latch':2})
    if not args.objects_only:
        r=json.loads((display/'gop-mainline.json').read_text())
        check(r['direct'] and r['writer_report'] and r['gop_client_close'],'Display mode mismatch')
        for entry,obj in [('touch_obj','GoodixTouch.o'),('presenter_obj','Nx769jResidentPresenter.o')]:
            check(r['tb_bridge'][entry]==digest(display/obj),'Wrong '+obj+' receipt')
            check(subprocess.check_output(['llvm-ar','p',display/'libNX769JDisplay.a',obj])==(display/obj).read_bytes(),
                  'Unexpected archive member '+obj)
        check(r['archive_sha256']==digest(display/'libNX769JDisplay.a'),'Display archive mismatch')
        if args.device:
            root=args.device/'package'
            check(r['tb_bridge']['touch']==digest(root/'touch/GoodixTouch.cpp') and
                  r['board_source']==digest(root/'display/Nx769jResidentPresenter.cpp') and
                  r['scanout_sha256']==digest(root/'display/Nx769jResidentScanout.inc'),
                  'Display source mismatch')
    if args.kernel:
        strong(args.kernel,exports+['nx769j_last_touch_abs','nx769j_dpu_pipe_mask','nx769j_producer_closed'])
    print('PASS TB710FU bridge calls and strong definitions',
          'units only' if args.objects_only else 'with display receipts',
          'plus unstripped kernel' if args.kernel else 'without kernel')
if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--gpu',type=Path,required=True)
    p.add_argument('--display',type=Path,required=True)
    p.add_argument('--device',type=Path)
    p.add_argument('--kernel',type=Path)
    p.add_argument('--objects-only',action='store_true')
    verify(p.parse_args())
