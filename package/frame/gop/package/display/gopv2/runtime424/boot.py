#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Pair the original R423 command line and signed client with the new hardware records."""
from pathlib import Path
import json
import runpy

HERE=Path(__file__).resolve().parent
OLD=runpy.run_path(str(HERE.parent/'runtime423/profile.py'))
DISPLAY='e06a72d9dfbd2edec80676ec131b3a657f43fa8de5cb0c0694d7cccc49cadcba'
GPU='55798d64302f418ca98eb9c3af12040f25214d5dffb421075227c5cab3e74fc0'
POWER='e1f13b04074b56964743996478f9bd0183519f018de98c41e33512bd037d5f61'
POWER_RECEIPT='12f92eefc5bdc10e046ce3bf7898e8e23b32c9da8ac0234606851572fa085fbc'
need,sha,read=(OLD[k] for k in ('need','sha','read'))


def prepare():
    stage=OLD['CLIENT']['BASE']['STAGE']
    src=stage/'runtime423/boot44'
    dest=stage/'runtime424/boot45'
    need(sha(src/'bootargs.json')==OLD['BOOT'] and not dest.exists(),'Wrong boot parent or output')
    data=read(src/'bootargs.json')
    v=data['upstream_gop']
    policy=OLD['api']('sdr_boot/build.py')
    need(data['stock_pexpert'] and data['slot']==1030 and data['bytes']==988 and
         sha(src/'bootargs.o')==data['object_sha256']==data['stock_sha256']==policy['PE']['STOCK'] and
         sha(src/'bootargs.txt')==policy['LINE'] and v['pair']==OLD['PAIR'] and
         v['plugin']==OLD['PLUGIN'] and v['d94_nits'] and v['empty_imports'] and
         v['scan']==OLD['DISPLAY'] and v['gpu']==OLD['GPU'] and
         sha(stage/'runtime423/boot/source.json')==OLD['APP'],'Wrong boot or signed client')
    policy['verify']((src/'bootargs.txt').read_text('ascii'))
    need(sha(dest.parent/'scan-c/official.json')==DISPLAY and
         sha(stage/'perf425/gpu-c/upstream.json')==GPU and
         sha(HERE.parents[2]/'audio/native424/offline/battery.json')==POWER_RECEIPT,
         'Wrong driver group')
    v.update(scan=DISPLAY,gpu=GPU,parent=OLD['BOOT'],profile_source=sha(HERE/'boot.py'),
             owned_civac=True,counter_first=True,backlight_slots=169)
    data['hardware_tested']=False
    dest.mkdir()
    for name in ('bootargs.txt','bootargs.o'):
        (dest/name).write_bytes((src/name).read_bytes())
    (dest/'bootargs.json').write_text(json.dumps(data,indent=2,sort_keys=True)+'\n')
    print(sha(dest/'bootargs.json'))


if __name__=='__main__':
    prepare()
