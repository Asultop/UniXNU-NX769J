#!/usr/bin/env python3
"""Audit the standalone NX769J kernel's self-relocation handoff metadata."""
import argparse
import hashlib
import json
from pathlib import Path
import struct


def audit(path):
    blob=path.read_bytes()
    if len(blob)<32: raise ValueError('truncated Mach-O')
    magic,cpu,subtype,kind,ncmds,size=struct.unpack_from('<6I',blob)
    if (magic,cpu,kind)!=(0xfeedfacf,0x100000c,2) or subtype not in (0x80000002,0xc0000002):
        raise ValueError('requires standalone arm64e MH_EXECUTE')
    if size>len(blob)-32 or ncmds>size//8: raise ValueError('invalid command bounds')
    at=32;sections=[];segments=[];symbols=None;threaded=[];chained=[]
    for _ in range(ncmds):
        if at+8>32+size:raise ValueError('truncated command')
        cmd,length=struct.unpack_from('<II',blob,at)
        if length<8 or length%8 or length>32+size-at:raise ValueError('invalid command size')
        if cmd==0x80000035:raise ValueError('fileset entry in standalone image')
        if cmd==0x80000034:chained.append(struct.unpack_from('<II',blob,at+8))
        if cmd==0x19:
            if length<72:raise ValueError('truncated segment')
            name=blob[at+8:at+24].split(b'\0')[0].decode('ascii')
            va,span,off,filebytes=struct.unpack_from('<4Q',blob,at+24)
            nsects=struct.unpack_from('<I',blob,at+64)[0]
            if nsects>(length-72)//80 or off>len(blob) or filebytes>len(blob)-off or filebytes>span:
                raise ValueError('invalid segment extent')
            segments.append(dict(name=name,va=va,span=span,offset=off,filebytes=filebytes))
            for i in range(nsects):
                row=at+72+i*80;section=blob[row:row+16].split(b'\0')[0].decode('ascii')
                addr,bytes_,offset=struct.unpack_from('<QQI',blob,row+32)
                if section=='__thread_starts':
                    if bytes_<4 or bytes_%4 or offset>len(blob) or bytes_>len(blob)-offset:
                        raise ValueError('invalid threaded-start table')
                    if addr<va or addr-va>filebytes or bytes_>filebytes-(addr-va) or offset!=off+addr-va:
                        raise ValueError('threaded-start table not file-backed in its segment')
                    threaded.append(dict(address=addr,bytes=bytes_,offset=offset))
                sections.append(dict(segment=name,name=section,address=addr,bytes=bytes_))
        if cmd==2:
            if length!=24 or symbols:raise ValueError('invalid symbol table command')
            symbols=struct.unpack_from('<4I',blob,at+8)
        at+=length
    if at!=32+size or chained or len(threaded)!=1 or not symbols:
        raise ValueError('standalone kernel requires one threaded-start table and no chained-fixups command')
    symoff,count,stroff,strbytes=symbols
    if symoff>len(blob) or count>(len(blob)-symoff)//16 or stroff>len(blob) or strbytes>len(blob)-stroff:
        raise ValueError('symbol table outside image')
    keys=[]
    for i in range(count):
        index,type_,section,desc,value=struct.unpack_from('<IBBHQ',blob,symoff+i*16)
        if index>=strbytes:raise ValueError('symbol name outside string table')
        end=blob.find(b'\0',stroff+index,stroff+strbytes)
        if end<0:raise ValueError('unterminated symbol')
        if blob[stroff+index:end]==b'_native_pac_keys' and not type_&0xe0:
            if type_&0xe!=0xe:raise ValueError('PAC storage is not a defined section symbol')
            keys.append(value)
    if len(keys)!=1:raise ValueError('requires one defined native_pac_keys symbol')
    owner=[s for s in segments if keys[0]>=s['va'] and keys[0]-s['va']+88<=s['filebytes']]
    if len(owner)!=1:raise ValueError('PAC storage is not completely file-backed')
    offset=owner[0]['offset']+keys[0]-owner[0]['va']
    if any(blob[offset:offset+88]):raise ValueError('fresh kernel PAC storage must be uninitialized')
    row=threaded[0];words=struct.unpack_from('<'+'I'*(row['bytes']//4),blob,row['offset'])
    return {'role':'standalone-kernel-metadata-audit','sha256':hashlib.sha256(blob).hexdigest(),
        'bytes':len(blob),'subtype':hex(subtype),'threaded_starts':row,
        'threaded_table_words':len(words),'native_pac_storage':{'address':hex(keys[0]),'bytes':88,'uninitialized':True},
        'chained_fixups_commands':len(chained),'requires_kernel_self_relocation':True,
        'runtime_qualified':False,'kernel_entry_executed':False}


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--kernel',type=Path,required=True)
    cli.add_argument('--report',type=Path,required=True)
    args=cli.parse_args()
    try:
        if args.report.exists():raise ValueError('report must be new')
        result=audit(args.kernel)
        args.report.write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
        print(json.dumps(result,indent=2))
    except (ValueError,OSError,struct.error) as error:cli.error(str(error))
