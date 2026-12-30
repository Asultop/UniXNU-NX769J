#!/usr/bin/env python3
"""Extract the reviewed R93b ADT template for NX769J resident-loader work."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import tempfile
import zlib

from pyfatfs.PyFatFS import PyFatFS
from nx769j_data_adt import parse_node

R93B = '2c907cca7f3280ea22015241096ca90567e7557393f2dd037bd9a9ee6f419bff'
MEMBER = '/EFI/UniXNU/Payloads/kernel.macho.adt'


def extract(source, output):
    report_path = output.with_suffix('.json')
    if output.exists() or report_path.exists() or output.resolve() == source.resolve():
        raise ValueError('extraction requires new output and report paths')
    image = source.read_bytes()
    if hashlib.sha256(image).hexdigest() != R93B:
        raise ValueError('source does not match the reviewed R93b rollback')
    if len(image) != 100663296 or image[:8] != b'ANDROID!' or struct.unpack_from('<I',image,40)[0] != 4:
        raise ValueError('source is not the complete Android v4 partition image')
    length = struct.unpack_from('<I',image,8)[0]
    stream = zlib.decompressobj(31)
    bundle = stream.decompress(image[4096:4096+length], 0x2b21000+(128<<20)+1)
    if not stream.eof or len(bundle) != 0x2b21000+(128<<20) or not stream.unused_data:
        raise ValueError('unexpected R93b bundle geometry')
    with tempfile.TemporaryDirectory() as name:
        fat = Path(name)/'payload.img'
        fat.write_bytes(bundle[0x2b21000:])
        with PyFatFS(str(fat),read_only=True) as fs:
            blob = fs.readbytes(MEMBER)
    end, tree = parse_node(blob,0)
    if end != len(blob) or tree['props'].get('model') != b'iPhone17,2\0':
        raise ValueError('source ADT target or extent differs')
    chosen, = [c for c in tree['children'] if c['name']=='chosen']
    slots = {key:chosen['props'][key] for key in ('darwinboot-memory-excluded','darwinboot-memory-outside')}
    if any(len(value)!=1024 or any(value) for value in slots.values()):
        raise ValueError('review the changed runtime exclusion placeholders')
    report={'device':'NX769J','target':'ios-27.0.1-24A446','role':'ADT template',
        'source':str(source.resolve()),'source_sha256':R93B,'member':MEMBER,
        'bytes':len(blob),'sha256':hashlib.sha256(blob).hexdigest(),
        'runtime_memory_slots_populated':False,'runtime_qualified':False}
    output.parent.mkdir(parents=True,exist_ok=True)
    output.write_bytes(blob)
    report_path.write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
    print(f'R93b ADT template {len(blob)} bytes sha256={report["sha256"]}')
    return report


if __name__=='__main__':
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument('--source',type=Path,required=True)
    cli.add_argument('--output',type=Path,required=True)
    args=cli.parse_args()
    try: extract(args.source,args.output)
    except (ValueError,OSError) as error: cli.error(str(error))
