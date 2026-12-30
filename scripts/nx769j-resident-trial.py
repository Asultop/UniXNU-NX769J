#!/usr/bin/env python3
"""Install a checked split resident pair with full backup and readback."""
import argparse
import hashlib
import json
from pathlib import Path
import runpy
import subprocess
import sys

def main():
    p=argparse.ArgumentParser(description=__doc__)
    for n in ('candidate','baseline','qemu','out'):p.add_argument('--'+n,type=Path,required=True)
    p.add_argument('--location',required=True)
    p.add_argument('--restore',action='store_true',help='restore the exact baseline pair and leave in EDL')
    a=p.parse_args()
    l=runpy.run_path(str(Path(__file__).with_name('nx769j-9008-loop.py')))
    sha=l['sha256'];require=lambda x,msg: x or (_ for _ in ()).throw(ValueError(msg))
    m=json.loads((a.candidate/'manifest.json').read_bytes())
    q=json.loads(a.qemu.read_bytes())
    require(len(q['cases'])==2 and all(c['passed'] for c in q['cases']),'candidate QEMU incomplete')
    require(q['cases'][1]['kernel_sha256']==sha(a.candidate/'kernel.macho'),'QEMU kernel mismatch')
    pins={'boot_a':m['output_sha256'],'vendor_boot_a':m['vendor_boot_a']['output_sha256']}
    for n,f in [('boot_a','boot.img'),('vendor_boot_a','vendor_boot.img')]:
        require(sha(a.candidate/f)==pins[n] and (a.candidate/f).stat().st_size==96<<20,'candidate '+n)
    expected=json.loads((a.baseline/'record.json').read_bytes())
    port=l['require_edl'](a.location);kit=l['find_toolkit'](None);prog=l['find_programmer'](None)
    a.out.mkdir(parents=True,exist_ok=False)
    l['attach_and_configure'](kit,port,prog,a.out)
    g=l['read_partitions'](kit,port,a.out,'gpt-before',[('PrimaryGPT',4,0,6,'gpt.bin')])/'gpt.bin'
    require(sha(g)==expected['gpt_sha256'],'GPT changed')
    t=l['parse_gpt4'](g.read_bytes());require(l['resolve_active_slot'](t)[0]=='a','slot')
    parts=[]
    for n in ('boot_a','vendor_boot_a','recovery_a'):
        e=t['entries'][n];prev=expected['images'][n]
        require(e['first_lba']==prev['lba'] and e['sectors']==prev['sectors'],'extent '+n)
        parts.append((n,4,e['first_lba'],e['sectors'],n+'.img'))
    backup=l['read_partitions'](kit,port,a.out,'backup',parts)
    if a.restore:
        require(all(sha(backup/f)==pins.get(n,expected['images'][n]['sha256']) for n,_,_,_,f in parts),'unexpected installed candidate')
        for n in ('vendor_boot_a','boot_a'):
            old=a.baseline/'backup'/(n+'.img');e=t['entries'][n]
            require(sha(old)==expected['images'][n]['sha256'],'baseline backup mismatch')
            l['write_partition'](kit,port,a.out,'restore-'+n,old,n,e['first_lba'],e['sectors'])
        after=l['read_partitions'](kit,port,a.out,'restored-readback',parts)
        require(all(sha(after/f)==expected['images'][n]['sha256'] for n,_,_,_,f in parts),'rollback readback mismatch')
        gp=l['read_partitions'](kit,port,a.out,'gpt-after',[('PrimaryGPT',4,0,6,'gpt.bin')])/'gpt.bin'
        require(sha(gp)==sha(g),'rollback GPT mismatch')
        record={'restored':True,'reset':False,'partition_write':['boot_a','vendor_boot_a'],
                'readback':{n:sha(after/f) for n,_,_,_,f in parts},'gpt_sha256':sha(gp)}
        (a.out/'record.json').write_text(json.dumps(record,indent=2)+'\n')
        print('Rollback full readback, GPT and recovery verified; left in EDL.')
        return
    require(all(sha(backup/f)==expected['images'][n]['sha256'] for n,_,_,_,f in parts),'installed pair changed')
    record={'before':expected,'candidate':pins,'watchdog':'XNU','host_feed':False}
    def save(): (a.out/'record.json').write_text(json.dumps(record,indent=2)+'\n')
    save()
    for n,f in [('vendor_boot_a','vendor_boot.img'),('boot_a','boot.img')]:
        require(l['require_edl'](a.location).device==port.device,'USB changed')
        e=t['entries'][n]
        l['write_partition'](kit,port,a.out,'install-'+n,a.candidate/f,n,e['first_lba'],e['sectors'])
    after=l['read_partitions'](kit,port,a.out,'readback',parts)
    record['readback']={n:sha(after/f) for n,_,_,_,f in parts};save()
    require(all(record['readback'][n]==pins.get(n,expected['images'][n]['sha256']) for n,_,_,_,_ in parts),'readback mismatch')
    gp=l['read_partitions'](kit,port,a.out,'gpt-after',[('PrimaryGPT',4,0,6,'gpt.bin')])/'gpt.bin'
    require(sha(gp)==sha(g),'GPT mismatch')
    record['verified']=True;save()
    with (a.out/'console.log').open('xb') as log:
        collector=subprocess.Popen([sys.executable,'-B','-u',str(Path(__file__).with_name('probe-usb-console.py')),
            '--usb-id','1209:316e','--port','COM31','--seconds','180','--out',str(a.out/'cdc.raw')],stdout=log,stderr=subprocess.STDOUT)
    record['collector_pid']=collector.pid;save()
    l['reset_device'](kit,port,a.out/'reset')
    print('Verified full pair, recovery and GPT; reset for passive CDC capture.')

if __name__=='__main__':main()
