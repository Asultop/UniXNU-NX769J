"""Exercise the installation transaction on a two-page memory-backed disk."""
import hashlib
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import nx769j_hfs_window as window


class Window(unittest.TestCase):
    def test_scope(self):
        parts = window.geometry()
        self.assertEqual(parts[0][0],119807744)
        self.assertEqual(sum(parts[-1]),120594176)
        for bad in ((119807743,1),(120594175,2),(120856320,1),(119807744,0)):
            with self.assertRaises(ValueError):
                window.check_window(*bad)

    def test_install(self):
        for fault in ('', 'nonzero', 'short', 'guard', 'readback', 'seed', 'gpt'):
            with self.subTest(fault=fault),tempfile.TemporaryDirectory() as tmp:
                self.run_install(Path(tmp),fault)

    def run_install(self,out,fault):
        first = window.FIRST
        blank = bytes(4096)
        media = {first:blank, first+1:blank}
        if fault=='nonzero':
            media[first+1]=blank[:-1]+b'x'
        image=out/'source'
        image.write_bytes(b'a'*4096+b'b'*4096)
        sha=lambda b:hashlib.sha256(b).hexdigest()
        rows=[(first+1,1,sha(b'b'*4096)),(first,1,sha(b'a'*4096))]
        written=[]
        def read(name,at,n):
            path=out/name
            data=media.get(at,blank)
            if fault=='guard' and name=='ready-guard1':
                data=b'x'+data[1:]
            if fault=='readback' and name=='verify-0':
                data=blank
            if fault=='short' and name=='backup-1':
                data=data[:-1]
            path.write_bytes(data)
            return path
        def write(i,at,n,data):
            self.assertEqual((at,n,sha(data)),rows[i])
            written.append(at)
            media[at]=data
        report={'sha256':window.digest(image)}
        owner={'nxsb0_xid':5,'gpt_sha256':'bad' if fault=='gpt' else 'gpt'}
        if fault=='seed':
            image.write_bytes(blank*2)
        with patch.multiple(window,STEP=1,BLOCKS=2,ZERO=sha(blank),MANIFEST=sha(blank)), \
             patch.object(window,'geometry',return_value=[(first,1),(first+1,1)]), \
             patch.object(window.disk,'table_digest',return_value='gpt'), \
             patch.object(window.disk,'validate_container',return_value=5):
            args=(image,report,rows,out,read,write,owner)
            if fault:
                with self.assertRaises(ValueError):
                    window.transaction(*args)
            else:
                self.assertTrue(window.transaction(*args)['verified'])
        self.assertEqual(written,[first+1,first] if fault in ('','readback') else [])
        self.assertEqual((out/'verified.json').exists(),not fault)
