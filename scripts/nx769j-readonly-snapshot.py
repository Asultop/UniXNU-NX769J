#!/usr/bin/env python3
"""Back up the active A-slot boot pair, GPT and recovery without programming."""
import argparse
import json
from pathlib import Path
import runpy

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--location',required=True)
    p.add_argument('--out',required=True,type=Path)
    a=p.parse_args()
    loop=runpy.run_path(str(Path(__file__).with_name('nx769j-9008-loop.py')))
    port=loop['require_edl'](a.location)
    kit=loop['find_toolkit'](None)
    prog=loop['find_programmer'](None)
    a.out.mkdir(parents=True,exist_ok=False)
    loop['attach_and_configure'](kit,port,prog,a.out)
    g=loop['read_partitions'](kit,port,a.out,'geometry',[('PrimaryGPT',4,0,6,'gpt.bin')])/'gpt.bin'
    table=loop['parse_gpt4'](g.read_bytes())
    if loop['resolve_active_slot'](table)[0]!='a':raise ValueError('Expected active A slot')
    loop['validate_boot_extent'](table,'a')
    parts=[]
    for name in ('boot_a','vendor_boot_a','recovery_a'):
        e=table['entries'][name]
        parts.append((name,4,e['first_lba'],e['sectors'],name+'.img'))
    d=loop['read_partitions'](kit,port,a.out,'backup',parts)
    record={'usb_location':a.location,'port':port.device,'utc':loop['utc_now'](),
            'gpt_sha256':loop['sha256'](g),'partition_write':False,
            'images':{n:{'sha256':loop['sha256'](d/f),'bytes':(d/f).stat().st_size,
                         'lun':lun,'lba':start,'sectors':count} for n,lun,start,count,f in parts}}
    (a.out/'record.json').write_text(json.dumps(record,indent=2)+'\n')
    print(json.dumps(record,indent=2))

if __name__=='__main__':main()
