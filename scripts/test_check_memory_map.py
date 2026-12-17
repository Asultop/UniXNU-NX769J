#!/usr/bin/env python3
"""Tests for scripts/check-memory-map.py.

The memory map is the one table where a wrong answer corrupts a boot rather
than failing a build, so the comparison it drives is tested rather than
assumed. The cases below are the four ways the map can be wrong: a reservation
nobody covers, two entries fighting over the same range, an entry covering
nothing, and an entry reaching outside DRAM.

Run: python3 scripts/test_check_memory_map.py -v
"""
from __future__ import annotations

import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

spec = importlib.util.spec_from_file_location('check_memory_map',
                                              HERE / 'check-memory-map.py')
memory_map = importlib.util.module_from_spec(spec)
spec.loader.exec_module(memory_map)

Region = memory_map.Region
UEFI_REGIONS = memory_map.UEFI_REGIONS

DRAM = Region('DRAM', 0x80000000, 0x80000000, 'test')


def dram_region(name: str, address: int, length: int) -> Region:
    return Region(name, address, length, 'map', 'SYS_MEM')


def high_banks() -> list[Region]:
    return [dram_region('High_RAM0', 0x880000000, 0x2F700000),
            dram_region('High_RAM1', 0x8B0000000, 0x08F00000),
            dram_region('High_RAM2', 0x8C0000000, 0x140000000),
            dram_region('High_RAM3', 0xA00000000, 0x200000000)]


def audit_low(descriptors, reservations):
    return memory_map.audit(descriptors + high_banks(), reservations, DRAM)


class AuditTest(unittest.TestCase):
    def test_map_covering_every_reservation_has_no_problem(self):
        # Arrange
        descriptors = [dram_region('HYP', 0x80000000, 0x00E00000),
                       dram_region('DXE Heap', 0xB8000000, 0x1FCC0000)]
        reservations = [Region('gunyah_hyp_region', 0x80000000, 0x00E00000, 'dtb'),
                        Region('ramoops', 0xD7E00000, 0x00200000, 'dtb')]
        descriptors.append(dram_region('Ramoops', 0xD7E00000, 0x00200000))

        # Act
        problems, claimed, unexplained = audit_low(descriptors, reservations)

        # Assert
        self.assertEqual(problems, [])
        self.assertEqual(len(claimed), 2)
        self.assertEqual(unexplained, [])

    def test_uncovered_reservation_is_reported(self):
        # Arrange
        descriptors = [dram_region('DXE Heap', 0xB8000000, 0x1FCC0000)]
        reservations = [Region('ramoops', 0xD7E00000, 0x00200000, 'dtb')]

        # Act
        problems, _, _ = audit_low(descriptors, reservations)

        # Assert
        self.assertTrue(any('not covered' in problem for problem in problems), problems)

    def test_partially_covered_reservation_is_reported(self):
        # Arrange: a descriptor that starts inside the reservation and ends
        # inside it leaves both halves of the reservation uncovered.
        descriptors = [dram_region('Ramoops', 0xD7E01000, 0x00001000)]
        reservations = [Region('ramoops', 0xD7E00000, 0x00200000, 'dtb')]

        # Act
        problems, _, _ = audit_low(descriptors, reservations)

        # Assert
        self.assertTrue(any('not covered' in problem for problem in problems), problems)

    def test_overlapping_descriptors_are_reported(self):
        # Arrange
        descriptors = [dram_region('DXE Heap', 0xB8000000, 0x1FCC0000),
                       dram_region('Kernel', 0xD7CB0000, 0x00100000)]

        # Act
        problems, _, _ = audit_low(descriptors, [])

        # Assert
        self.assertTrue(any('descriptors overlap' in problem for problem in problems), problems)

    def test_one_descriptor_may_group_several_reservations(self):
        # Arrange: nx729jPkg groups the device tree's fine-grained nodes.
        descriptors = [dram_region('XBL AOP', 0x81A00000, 0x00260000)]
        reservations = [Region('xbl_dtlog', 0x81A00000, 0x00040000, 'dtb'),
                        Region('xbl_ramdump', 0x81A40000, 0x001C0000, 'dtb'),
                        Region('aop_image', 0x81C00000, 0x00060000, 'dtb')]

        # Act
        problems, claimed, _ = audit_low(descriptors, reservations)

        # Assert
        self.assertEqual(problems, [])
        self.assertEqual(len(claimed), 1)

    def test_descriptor_outside_dram_is_reported(self):
        # Arrange
        descriptors = [dram_region('DDR Hole', 0x100000000, 0x00100000)]

        # Act
        problems, _, _ = audit_low(descriptors, [])

        # Assert
        self.assertTrue(any('not inside the DRAM window' in problem for problem in problems),
                        problems)

    def test_register_region_outside_dram_is_not_reported(self):
        # Arrange
        descriptors = [Region('TLMM', 0x0F000000, 0x01000000, 'map', 'MMAP_IO')]

        # Act
        problems, _, _ = audit_low(descriptors, [])

        # Assert
        self.assertEqual(problems, [])

    def test_uefi_region_covering_nothing_is_accepted(self):
        # Arrange
        descriptors = [dram_region(name, 0xA7000000 + index * 0x1000, 0x1000)
                       for index, name in enumerate(UEFI_REGIONS) if name not in memory_map.HIGH_RAM]

        # Act
        problems, _, unexplained = audit_low(descriptors, [])

        # Assert
        self.assertEqual(problems, [])
        self.assertEqual(unexplained, [])

    def test_high_ram_uses_only_the_four_measured_banks(self):
        high = high_banks()
        self.assertEqual(memory_map.audit(high, [], DRAM)[0], [])
        bands = memory_map.free_bands(DRAM, high)
        self.assertEqual([(b.address, b.length) for b in bands], [(DRAM.address, DRAM.length)])

    def test_every_high_bank_is_required_exactly_once(self):
        for bank in high_banks():
            others = [r for r in high_banks() if r.name != bank.name]
            for copies in (0, 2):
                with self.subTest(bank=bank.name, copies=copies):
                    issues = memory_map.audit(others + [bank] * copies, [], DRAM)[0]
                    self.assertTrue(any(f'exactly one {bank.name} ' in msg for msg in issues))

    def test_high_banks_require_exact_resources_and_extents(self):
        for index in range(4):
            for field in ('address', 'length', 'resource'):
                banks = high_banks()
                bank = banks[index]
                with self.subTest(bank=bank.name, field=field):
                    value = 'MMAP_IO' if field == 'resource' else getattr(bank, field) + 0x1000
                    setattr(bank, field, value)
                    issues = memory_map.audit(banks, [], DRAM)[0]
                    self.assertTrue(any(bank.name in msg and 'must be SYS_MEM' in msg for msg in issues))

    def test_old_and_extra_high_descriptors_are_rejected(self):
        for name in ('High_RAM', 'High_RAM4'):
            with self.subTest(name=name):
                issues = audit_low([dram_region(name, 0x8AF700000, 0x1000)], [])[0]
                self.assertTrue(any('unexpected high RAM' in msg for msg in issues))

    def test_high_bank_cannot_claim_a_reserved_page(self):
        issues = audit_low([], [Region('reserved', 0x880001000, 0x1000, 'dtb')])[0]
        self.assertTrue(any('overlaps allocatable bank High_RAM0' in msg for msg in issues))

    def test_only_empty_fdt_demura_entries_are_placeholders(self):
        for name in ('demura_region_0', 'demura_region_1'):
            with self.subTest(name=name):
                empty = Region(name, 0, 0, 'dtb')
                self.assertTrue(empty.empty_demura)
                self.assertEqual(audit_low([], [empty]), ([], [], []))
                issues = audit_low([], [Region(name, 0, 0x1000, 'dtb')])[0]
                self.assertTrue(any('not covered' in msg for msg in issues))
                issues = audit_low([], [Region(name, DRAM.address, 0, 'dtb')])[0]
                self.assertTrue(any('unexpected empty reservation' in msg for msg in issues))
        for name, source in [('other', 'dtb'), ('demura_region_0', 'boot image')]:
            issues = audit_low([], [Region(name, DRAM.address, 0, source)])[0]
            self.assertTrue(any('unexpected empty reservation' in msg for msg in issues))

    def test_unknown_region_covering_nothing_is_reported(self):
        # Arrange
        descriptors = [dram_region('Mystery', 0xA7000000, 0x1000)]

        # Act
        problems, _, unexplained = audit_low(descriptors, [])

        # Assert
        self.assertEqual([region.name for region in unexplained], ['Mystery'])
        self.assertTrue(any('covers no reservation' in problem for problem in problems), problems)


class MapSourceTest(unittest.TestCase):
    def test_descriptors_are_read_out_of_the_map_source(self):
        # Arrange
        source = HERE.parent / 'firmware/Platforms/ZTE/nx769jPkg/Library/MemoryMapLib/MemoryMapLib.c'

        # Act
        regions = memory_map.map_regions(source)

        # Assert
        self.assertGreater(len(regions), 20)
        by_name = {region.name: region for region in regions}
        vectors = [region for region in regions if region.name == 'CPU_Vectors']
        self.assertEqual([(region.address, region.length, region.resource) for region in vectors],
                         [(0xA7600000, 0x1000, 'SYS_MEM')])
        self.assertIn('DXE Heap', by_name)
        self.assertEqual(by_name['DXE Heap'].address, 0xB8000000)
        # The register regions are MMIO and so stay out of the DRAM audit.
        self.assertFalse(by_name['TLMM'].dram)
        self.assertTrue(by_name['HYP'].dram)

    def test_boot_image_reservations_are_read_out_of_board_toml(self):
        # Arrange
        board = HERE.parent / 'board.toml'

        # Act
        regions = memory_map.boot_image_reservations(board)

        # Assert
        by_name = {region.name: region for region in regions}
        self.assertIn('splash_region', by_name)
        self.assertEqual(by_name['splash_region'].address, 0xE3940000)
        self.assertEqual(by_name['splash_region'].length, 0x2B00000)


if __name__ == '__main__':
    unittest.main()
