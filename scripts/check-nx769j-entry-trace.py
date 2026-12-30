#!/usr/bin/env python3
"""Compare executed native text with its linked VM addresses, without guessing symbols."""
import argparse
import json
from pathlib import Path
import re
import struct


def check(kernel, trace):
    blob=kernel.read_bytes(); at=32; executable=[]
    if len(blob)<32 or struct.unpack_from('<I',blob)[0]!=0xfeedfacf:
        raise ValueError('native Mach-O required')
    for _ in range(struct.unpack_from('<I',blob,16)[0]):
        cmd,size=struct.unpack_from('<II',blob,at)
        if size<8 or at+size>len(blob):raise ValueError('bad load commands')
        if cmd==0x19:
            va,span,off,filebytes=struct.unpack_from('<4Q',blob,at+24)
            if struct.unpack_from('<I',blob,at+60)[0]&4:executable.append((va,off,filebytes))
        at+=size
    lines=trace.read_text(errors='replace').splitlines(); observations=[]
    for i,line in enumerate(lines[:-2]):
        m=re.match(r'0x([0-9a-f]+):\s+([0-9a-f]{8})\s',line)
        if not m:continue
        pc=int(m[1],16)
        if pc<0xffff000000000000:continue
        words=[int(m[2],16)]
        for j in (1,2):
            n=re.match(r'0x([0-9a-f]+):\s+([0-9a-f]{8})\s',lines[i+j])
            if not n or int(n[1],16)!=pc+4*j:break
            words.append(int(n[2],16))
        if len(words)!=3:continue
        pattern=struct.pack('<3I',*words); candidates=[]
        for va,off,filebytes in executable:
            found=blob.find(pattern,off,off+filebytes)
            if found>=0:
                if blob.find(pattern,found+1,off+filebytes)>=0:candidates.extend([0,0]);break
                candidates.append(va+found-off)
        if len(candidates)==1:
            observations.append({'executed_pc':hex(pc),'linked_pc':hex(candidates[0]),
                                 'slide':hex(pc-candidates[0])})
        if len(observations)==64:break
    if not observations:raise ValueError('no unique native instruction blocks in trace')
    slides=sorted({o['slide'] for o in observations})
    return {'scope':'linked-address consistency of executed native text',
            'samples':len(observations),'slides':slides,'passed':slides==['0x0'],
            'observations':observations}


if __name__=='__main__':
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--kernel',type=Path,required=True);p.add_argument('--trace',type=Path,required=True)
    p.add_argument('--report',type=Path)
    a=p.parse_args();r=check(a.kernel,a.trace)
    if a.report:a.report.write_text(json.dumps(r,indent=2)+'\n')
    print(f"native text address check: samples={r['samples']} slides={r['slides']} passed={r['passed']}")
    raise SystemExit(0 if r['passed'] else 1)
