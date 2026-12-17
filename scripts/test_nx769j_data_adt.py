#!/usr/bin/env python3
import hashlib
import runpy
import struct
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
boot = runpy.run_path(str(HERE / 'build-power-on-image.py'))
adt = runpy.run_path(str(HERE / 'nx769j_data_adt.py'))
add_marker = adt['add_scratch_data_marker']
check_marker = adt['check_scratch_data_marker']


def node(props, *children):
    result = struct.pack('<II', len(props), len(children))
    for name, value in props.items():
        result += struct.pack('<32sI', name.encode(), len(value)) + value + bytes(-len(value) % 4)
    return result + b''.join(children)


def marker(value=struct.pack('<I', 1), name=b'filesystems\0', children=()):
    return node({'name': name, 'DoNotUseSEP': value}, *children)


def sample():
    owned = 2 << 30
    root = {'name': b'device-tree\0', 'model': b'iPhone17,2\0', 'compatible': b'D94AP\0nubia,nx769j\0'}
    defaults = node({'name': b'defaults\0', 'kern.maxvnodes': struct.pack('<I', owned // 65536 + 1024)})
    chosen = {
        'name': b'chosen\0', 'chip-id': struct.pack('<I', 0x8140),
        'board-id': struct.pack('<I', 14), 'dram-base': struct.pack('<Q', 0x80000000),
        'dram-size': struct.pack('<Q', 0xb80000000), 'random-seed': bytes(256),
        'unique-chip-id': struct.pack('<Q', 1), 'darwinboot-memory-size': struct.pack('<Q', owned),
        'darwinboot-memory-excluded': bytes(16 * 64), 'darwinboot-memory-outside': bytes(16 * 64),
    }
    memory = {'name': b'memory-map\0', 'PackedRAMDisk': bytes(16), 'TrustCache': bytes(16)}
    chosen_node = node(chosen, node(memory))
    return root, defaults, chosen_node


class DataAdtTests(unittest.TestCase):
    def test_adds_only_the_filesystems_marker(self):
        root, defaults, chosen = sample()
        original = node(root, defaults, chosen)
        expected = node(root, defaults, chosen, marker())
        marked = boot['scratch_data_adt'](original)
        self.assertEqual(marked, expected)
        self.assertEqual(add_marker(marked), marked)
        self.assertEqual(hashlib.sha256(marked).hexdigest(), hashlib.sha256(expected).hexdigest())
        end, tree = adt['parse_node'](marked, 0)
        self.assertEqual((end, tree['name'], tree['children'][-1]['name']),
                         (len(marked), 'device-tree', 'filesystems'))
        check_marker(marked)

    def test_rejects_missing_duplicate_or_corrupt_markers(self):
        root, defaults, chosen = sample()
        original = node(root, defaults, chosen)
        with self.assertRaisesRegex(ValueError, 'filesystems'):
            check_marker(original)
        duplicate = node(root, defaults, chosen, marker(), marker())
        with self.assertRaisesRegex(ValueError, 'Duplicate'):
            add_marker(duplicate)
        for bad in (
            node(root, defaults, chosen, marker(value=b'')),
            node(root, defaults, chosen, marker(value=bytes(4))),
            node(root, defaults, chosen, marker(name=b'other\0')),
            node(root, defaults, chosen, marker(children=(b'x',))),
            add_marker(original)[:-1],
            add_marker(original) + b'\0',
        ):
            with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                check_marker(bad)
                add_marker(bad)

    def test_builder_requires_the_marker_for_direct_data(self):
        source = (HERE / 'build-power-on-image.py').read_text(encoding='utf-8')
        self.assertIn('updated = scratch_data_adt(updated)', source)
        self.assertIn("require('nx-data=1' in spec['kernel_args'], 'Scratch Data marker requires nx-data=1')", source)
        self.assertIn('check_scratch_data_marker(changed)', source)
        root, defaults, chosen = sample()
        original = node(root, defaults, chosen)
        self.assertEqual(boot['scratch_data_adt'](original), node(root, defaults, chosen, marker()))


if __name__ == '__main__':
    unittest.main()

