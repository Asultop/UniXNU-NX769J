#!/usr/bin/env python3
"""Exercise the actual loader ADT reader against generated and R93b trees."""
from pathlib import Path
import shutil
import struct
import subprocess
import tempfile
import unittest
ROOT = Path(__file__).resolve().parents[1]

def node(props, children=()):
    result = struct.pack('<II',len(props),len(children))
    for key,value in props.items():
        result += struct.pack('<32sI',key.encode(),len(value))+value+bytes(-len(value)%4)
    return result+b''.join(children)

def fixture(adsp=False):
    cpus = [node({'name':f'cpu{i}'.encode()+b'\0','device_type':b'cpu\0',
                  'reg':struct.pack('<I',i<<8)}) for i in range(8)]
    memory = node({'name':b'memory-map\0','TrustCache':bytes(16),
                   'PackedRAMDisk':bytes(16),'GpuAddon':bytes(16),
                   'DriverPack':bytes(16), **({'AdspFirmware':bytes(16)} if adsp else {})})
    chosen = node({'name':b'chosen\0','darwinboot-memory-excluded':bytes(1024),
                   'darwinboot-memory-outside':bytes(1024)}, [memory])
    return node({'name':b'device-tree\0','model':b'iPhone17,2\0','target-type':b'D94\0',
                 'target-sub-type':b'D94AP\0','compatible':b'D94AP\0nubia,nx769j\0'},
                [chosen,node({'name':b'cpus\0'},cpus)])

class AdtTests(unittest.TestCase):
    def test_driver_pack_memory_map(self):
        cc=shutil.which('gcc') or shutil.which('clang')
        if not cc: self.skipTest('C compiler required')
        with tempfile.TemporaryDirectory() as name:
            work=Path(name); tree=work/'fixture.adt'; tree.write_bytes(fixture()); exe=work/'map.exe'
            subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-I',str(ROOT/'firmware/xnup'),
                            str(ROOT/'package/tests/Nx769jPayloadMap.c'),'-o',str(exe)],check=True)
            fw=work/'adsp.adt';fw.write_bytes(fixture(adsp=True))
            result=subprocess.run([str(exe),str(tree),str(fw)],capture_output=True,check=True,text=True)
            self.assertIn('DriverPack memory-map mapping passed',result.stdout)

    def test_reader_and_board_rejections(self):
        cc=shutil.which('gcc') or shutil.which('clang')
        if not cc: self.skipTest('C compiler required')
        good=fixture()
        bad_count=bytearray(good);struct.pack_into('<I',bad_count,0,0xffffffff)
        bad_length=bytearray(good);struct.pack_into('<I',bad_length,40,0x7fffffff)
        foreign=good.replace(b'nubia,nx769j',b'nubia,nx789j')
        identity=good.replace(b'iPhone17,2',b'iPhone18,1')
        duplicate_cpu=good.replace(struct.pack('<I',0x700),struct.pack('<I',0x600))
        deep=node({'name':b'leaf\0'})
        for _ in range(26): deep=node({'name':b'branch\0'},[deep])
        deep=node({'name':b'device-tree\0'},[deep])
        duplicate=bytearray(node({'name':b'device-tree\0'}))
        struct.pack_into('<I',duplicate,0,2)
        duplicate.extend(duplicate[8:])
        cases=[(deep,'format=0 board=0'),(bytes(duplicate),'format=0 board=0'),
               (node({'other':b'x\0'}),'format=0 board=0'),
               (good,'format=1 board=1'),(bytes(bad_count),'format=0 board=0'),
               (bytes(bad_length),'format=0 board=0'),(foreign,'format=1 board=0'),
               (identity,'format=1 board=0'),(duplicate_cpu,'format=0 board=0'),
               (good+b'x','format=0 board=0'),(good[:-1],'format=0 board=0')]
        with tempfile.TemporaryDirectory() as name:
            work=Path(name);exe=work/'adt.exe'
            subprocess.run([cc,'-std=c11','-O2','-Wall','-Wextra','-Werror','-I',str(ROOT/'firmware/xnup'),
                            str(ROOT/'package/tests/Nx769jAdt.c'),'-o',str(exe)],check=True)
            for index,(data,expected) in enumerate(cases):
                path=work/f'{index}.adt';path.write_bytes(data)
                result=subprocess.run([str(exe),str(path)],capture_output=True,check=True,text=True)
                self.assertIn(expected,result.stdout,(index,result.stdout))
            actual=Path('D:/Unixnu-build/out/r110-adt/r93b.adt')
            if actual.is_file():
                result=subprocess.run([str(exe),str(actual)],capture_output=True,check=True,text=True)
                self.assertIn('format=1 board=1',result.stdout)
                print('R93b ADT',result.stdout.strip())

if __name__=='__main__': unittest.main()
