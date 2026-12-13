"""Exercise the 20F66 prelink gate without redistributing a kernelcache."""
import runpy
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace


verify = runpy.run_path(str(Path(__file__).with_name('emit-prelink-nx769j.py')))['verify_pmgr_vtable']


class ProviderTableTest(unittest.TestCase):
    def setUp(self):
        # Minimal LC_SYMTAB, stock and derived vtables. Only overrides have
        # symbols, just as the inline methods are local in the linked kernel.
        self.image = {'commands': [(2, 0, 24)], 'segments': []}
        self.names = {32: ['__ZTV6IOPMGR'], 1408: ['__ZTV19Nx769jPlatformPower']}
        self.kit = SimpleNamespace(backed_offset=lambda segments, va, length, size: va)
        inherited = [0x10000 + slot * 4 for slot in range(168)]
        provider = inherited + [0] * (325 - len(inherited))
        cpu = ['13enableCPUCoreEjy', '13enableCPUCoreEj', '14disableCPUCoreEj',
               '16enableCPUClusterEj', '17disableCPUClusterEj', '11initCPUIdleEP17ml_processor_info',
               '12enterCPUIdleEPy', '11exitCPUIdleEPy', '13updateCPUIdleEPy']
        overrides = {0: 'D1Ev', 1: 'D0Ev', 7: '12getMetaClassEv', **dict(enumerate(cpu, 168))}
        overrides.update({i: f'9opaque{i}Ev' for i in range(177, 324)})
        overrides.update({311: '7readAonEv', 312: '8writeAonEy'})
        strings, symbols = bytearray(b'\0'), bytearray()
        for slot, method in overrides.items():
            provider[slot] = 0x20000 + slot * 4
            kind = 0x0f if slot < 168 else 0x0e
            symbols.extend(struct.pack('<IBBHQ', len(strings), kind, 1, 0, provider[slot]))
            prefix = '__ZNK' if slot == 7 else '__ZN'
            strings.extend((prefix + '19Nx769jPlatformPower' + method).encode() + b'\0')
        self.data = bytearray(4096) + symbols + strings
        struct.pack_into('<4I', self.data, 8, 4096, len(overrides), 4096 + len(symbols), len(strings))
        struct.pack_into('<168Q', self.data, 48, *inherited)
        struct.pack_into('<325Q', self.data, 1424, *provider)

    def test_local_methods(self):
        verify(self.data, self.image, self.names, self.kit)

    def test_misplaced_slots(self):
        for slot in (0, 7, 167, 168, 173, 177, 311, 323):
            with self.subTest(slot=slot), self.assertRaises(SystemExit):
                data = self.data.copy()
                offset = 1424 + slot * 8
                a, b = struct.unpack_from('<2Q', data, offset)
                struct.pack_into('<2Q', data, offset, b, a)
                verify(data, self.image, self.names, self.kit)

    def test_debug_symbols_cannot_qualify_a_method(self):
        self.data[4096 + 4] = 0x24
        with self.assertRaisesRegex(SystemExit, 'slot 0'):
            verify(self.data, self.image, self.names, self.kit)


if __name__ == '__main__':
    unittest.main()
