"""Check the real NX769J firmware member and reject mixed boot inputs."""
from pathlib import Path
import os
import runpy
import shutil
import subprocess
import tempfile
import unittest

DEVICE = Path(__file__).resolve().parents[1]
TOOL = runpy.run_path(str(DEVICE/'scripts/nx769j_adsp_payload.py'))


class AdspPayload(unittest.TestCase):
    def test_remote_map_pair(self):
        build=runpy.run_path(str(DEVICE/'scripts/build-nx769j-resident-image.py'))
        check=build['check_remote_map']
        name=build['REMOTE_MAP']
        kernel=build['REMOTE_MARKER']
        loader=b'NX769J EFI remote reservations observed'
        prop={name:bytes(64)}
        manifest={'remote_map':True}
        check(kernel,prop,manifest,loader,True)
        check(b'',{},{},b'',False)
        for args in [(kernel,prop,manifest,loader,False), (kernel,prop,manifest,b'',True),
                     (kernel,prop,{},loader,True), (kernel,{},manifest,loader,True),
                     (b'',prop,manifest,loader,True), (kernel,prop,{'remote_map':1},loader,True),
                     (kernel,{name:bytes(63)},manifest,loader,True),
                     (kernel,{name:b'x'+bytes(63)},manifest,loader,True)]:
            with self.assertRaises(ValueError):
                check(*args)

    def test_touch_readback_binding(self):
        check = runpy.run_path(str(DEVICE/'scripts/build-nx769j-resident-image.py'))['check_tcs_control']
        tags = [b'NX769J TCS0 l14b rc=', b'NX769J TCS0 early=',
                b'NX769J COOLING owner=local', b'NX769J VREG stable=']
        kernel = b''.join(tags)
        check(kernel, True, True, True)
        check(b'', False, False, False)
        votes = b'NX769J VOTES rc=NX769J VOTES i='
        check(kernel+votes,True,True,True,True)
        lp = b'NX769J LPASS control='
        check(kernel+votes+lp,True,True,True,True,True)
        for blob, survey, select in [(kernel+lp,False,True),(kernel+votes,True,True),
                                      (kernel+votes+lp,True,False),(kernel+votes+lp,True,1)]:
            with self.assertRaisesRegex(ValueError,'LPASS'):
                check(blob,True,True,True,survey,select)
        with self.assertRaises(ValueError):
            check(votes,False,False,False,True)
        for tag in (b'NX769J VOTES rc=',b'NX769J VOTES i='):
            with self.assertRaises(ValueError):
                check(kernel+tag,True,True,True,True)
        with self.assertRaises(ValueError):
            check(kernel+votes,True,True,True)
        for tag in tags:
            with self.assertRaises(ValueError):
                check(kernel.replace(tag,b''), True, True, True)
        for args in [(True,True,False), (False,True,True), (True,False,True), (True,True,1)]:
            with self.assertRaises(ValueError):
                check(kernel,*args)

    def test_q6_mixed_pair(self):
        build = runpy.run_path(str(DEVICE/'scripts/build-nx769j-resident-image.py'))
        check = build['check_q6_binding']
        tags = [b'_nx769j_q6_observe\0', b'_nx769j_q6_offer\0', b'NX769J Q6 qmp=',
                b'NX769J Q6 stage=', b'NX769J ADSP passive pas_checked=', b'_nx769j_hfs_shadow_active\0']
        enabled = b''.join(tags)
        check(enabled, True, True)
        check(b'', False, False)
        with self.assertRaises(ValueError):
            check(enabled, False, True)
        with self.assertRaises(ValueError):
            check(enabled, True, False)
        for tag in tags:
            with self.assertRaises(ValueError):
                check(enabled.replace(tag,b''),True,True)

    def test_pinned_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            modem = Path(tmp)/'modem.img'
            modem.write_bytes(bytes(4096))
            with self.assertRaisesRegex(ValueError,'expected NX769J'):
                TOOL['build'](modem)

    def test_unpaired_inputs(self):
        build = runpy.run_path(str(DEVICE/'scripts/build-nx769j-resident-image.py'))
        prop = {'AdspFirmware':bytes(16)}
        node = lambda p: {'children':[{'name':'memory-map', 'props':p}]}
        check = build['check_adsp_member']
        check({'kernel':b'old'}, node({}), {}, b'')
        kernel = b'_nx769j_resident_adsp_prepare\0 NX769J ADSP resident rc='
        for items, props, manifest in [
            ({'kernel':kernel}, {}, {}),
            ({'kernel':b'old'}, prop, {}),
            ({'kernel':b'old', 'adsp-pair':b'x'}, prop, {'adsp_stage':{}}),
            ({'kernel':kernel, 'adsp-pair':b'x'}, prop, {'adsp_stage':{}}),
            ({'kernel':kernel, 'adsp-pair':b'x', 'driver-pack':b'y'}, prop,
             {'adsp_stage':{}, 'hfs_mode':'persistent', 'local_power_estimate':True})]:
            with self.assertRaises(ValueError):
                check(items, node(props), manifest, b'stage=adsp private=1 submitted=0')

    @unittest.skipUnless(os.getenv('NX769J_ADSP_MEMBER'), 'provide the private adsp-pair fixture')
    def test_real_member(self):
        blob = Path(os.environ['NX769J_ADSP_MEMBER']).read_bytes()
        result = TOOL['validate'](blob)
        self.assertEqual(result['copied'],24287528)
        self.assertEqual(result['nonempty_loads'],54)
        self.assertEqual(result['blocks'],402)
        for offset in (0,8,12,16,4096,8192,20480,20496,len(blob)-1):
            changed = bytearray(blob)
            changed[offset] ^= 0x80
            with self.assertRaises(ValueError):
                TOOL['validate'](changed)
        with self.assertRaises(ValueError):
            TOOL['validate'](blob[:-1])

    @unittest.skipUnless(os.getenv('NX769J_ADSP_MEMBER') and os.name=='posix',
                         'provide the private adsp-pair fixture and Linux toolchain')
    def test_kernel_format(self):
        cxx = shutil.which('c++')
        if not cxx:
            self.skipTest('C++ compiler required')
        with tempfile.TemporaryDirectory() as tmp:
            exe = Path(tmp)/'test'
            subprocess.run([cxx,'-std=c++17','-O2','-Wall','-Wextra','-Werror',
                            DEVICE/'package/tests/Nx769jAdspPayload.cpp','-lcrypto','-l:liblz4.so.1',
                            '-o',exe],check=True)
            subprocess.run([exe,os.environ['NX769J_ADSP_MEMBER']],check=True,timeout=60)


if __name__=='__main__':
    unittest.main()
