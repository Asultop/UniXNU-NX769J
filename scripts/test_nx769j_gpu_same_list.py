"""Check GPU table path and unmap search changes against the pinned ArmSmmu4K fixture."""
import csv
from hashlib import sha256
import io
import os
from pathlib import Path
import runpy
import shutil
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
SUPPORT = runpy.run_path(str(ROOT/'scripts/test_nx769j_gpu_mainline.py'))
PINS = SUPPORT['PINS']
PIN = PINS['smmu_same_list']
ON = dict(SUPPORT['ENV'], NX769J_GPU_SMMU_SAME_LIST='1')
FIXTURE_SHA = 'c61af6bcbe92088cde1f60c5fd278dcf8c7ae14840285eb238ac064aa0cb576e'


def digest(path):
    return sha256(path.read_bytes()).hexdigest()


def fixture_source(kit):
    fixture = kit/'test_live.c'
    if digest(fixture) != FIXTURE_SHA:
        raise ValueError('Unexpected ArmSmmu4K host fixture')
    text = fixture.read_text().split('int main(void)')[0]
    # Expand only the temporary host aperture, preserving its fake MMIO
    # publication, poisoning and completion logic.
    for before, after in (('#define POOL_PAGES 16', '#define POOL_PAGES 160\nstatic size_t bench_pages;'),
                          ('bits,output,root,16', 'bits,output,root,bench_pages'),
                          ('low,4*4096,upper', 'low,bench_pages*4096,upper')):
        if text.count(before) != 1:
            raise ValueError('Unexpected ArmSmmu4K fixture aperture')
        text = text.replace(before, after)
    return text + (ROOT/'package/gpu/tests/SameList.inc').read_text()


class SameList(unittest.TestCase):
    def test_default_and_gitlink(self):
        sources = SUPPORT['builder']()['smmu_sources']
        self.assertEqual(digest(ROOT/'package/gpu/ArmSmmu4K-same-list.patch'), PIN['patch_sha256'])
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, SUPPORT['ENV']):
            root = Path(folder)
            kit = root/'kits/ArmSmmu4K'
            kit.mkdir(parents=True)
            live = kit/'ArmSmmu4KLive.c'
            live.write_text('unexpected')
            self.assertEqual(sources(root, root, PINS), ([live], None))
            with patch.dict(os.environ, ON), patch.object(subprocess, 'check_output', return_value='bad'):
                with self.assertRaisesRegex(ValueError, 'gitlink'):
                    sources(root, root, PINS)
            with patch.dict(os.environ, ON), patch.object(subprocess, 'check_output', side_effect=[
                    '160000 commit '+PIN['revision']+'\tkits/ArmSmmu4K', PIN['revision']]):
                with self.assertRaisesRegex(ValueError, 'digest'):
                    sources(root, root, PINS)
            self.assertFalse((root/'gpu-smmu').exists())
            self.assertEqual(live.read_text(), 'unexpected')

    @unittest.skipUnless(os.environ.get('NX769J_GPU_TREE'), 'set NX769J_GPU_TREE to the resolved tree')
    def test_reject_stale_inputs(self):
        catalog = (Path(os.environ['NX769J_GPU_TREE'])/'components.toml').resolve().parent
        kit = catalog/'kits/ArmSmmu4K'
        sources = SUPPORT['builder']()['smmu_sources']
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, ON):
            root = Path(folder)
            for key in ('revision', 'source_sha256', 'patch_sha256', 'output_sha256'):
                wrong = dict(PINS, smmu_same_list=dict(PIN, **{key: '0'*len(PIN[key])}))
                with self.subTest(key=key), self.assertRaises(ValueError):
                    sources(catalog, root, wrong)
            self.assertFalse((root/'gpu-smmu/ArmSmmu4KLive.c').exists())
            (root/'gpu-smmu/ArmSmmu4KLive.h').touch()
            with self.assertRaisesRegex(ValueError, 'private'):
                sources(catalog, root, PINS)
            self.assertEqual(digest(kit/'ArmSmmu4KLive.c'), PIN['source_sha256'])

    @unittest.skipUnless(os.environ.get('NX769J_GPU_TREE'), 'set NX769J_GPU_TREE to the resolved tree')
    def test_full_partial_and_failure(self):
        cc = shutil.which('gcc')
        if not cc:
            self.skipTest('GNU host compiler required')
        catalog = (Path(os.environ['NX769J_GPU_TREE'])/'components.toml').resolve().parent
        kit = catalog/'kits/ArmSmmu4K'
        live = kit/'ArmSmmu4KLive.c'
        sources = SUPPORT['builder']()['smmu_sources']
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, ON):
            root = Path(folder)
            selected, receipt = sources(catalog, root, PINS)
            local = root/receipt['path']
            self.assertEqual([local], [p for p in selected if p.name == live.name])
            self.assertEqual(digest(live), PIN['source_sha256'])
            self.assertEqual(digest(local), PIN['output_sha256'])
            bench = root/'bench.c'
            bench.write_text(fixture_source(kit))
            deps = [kit/f'ArmSmmu4K{part}.c' for part in ('Context', 'Program', 'Streams')]
            flags = ['-O2']
            if os.getenv('NX769J_DRIVER_SANITIZERS') == '1':
                flags = ['-O1', '-fsanitize=address,undefined', '-fno-sanitize-recover=all']
            def run(file):
                exe = root/'bench'
                subprocess.run([cc, '-std=c11', '-D_POSIX_C_SOURCE=200809L', *flags,
                                '-ffunction-sections', '-fdata-sections', '-no-pie', '-Wl,--gc-sections',
                                '-I', kit, bench, file, *deps, '-o', exe], cwd=root, timeout=90, check=True)
                output = subprocess.check_output([exe, '1'], cwd=root, text=True, timeout=60)
                rows = list(csv.DictReader(io.StringIO(output)))
                for row in rows:
                    del row['ns']
                return rows
            reference, actual = run(live), run(local)
            self.assertEqual(len(actual), 416)
            # These rows count provider lookups in the sample field. Compare
            # the exact descriptor reads and every other result as before.
            counted = 0
            for before, after in zip(reference, actual, strict=True):
                if before['mode'] in ('map', 'remap', 'unmap', 'reunmap'):
                    reduced, original = int(after.pop('sample')), int(before.pop('sample'))
                    self.assertGreater(reduced, 0)
                    self.assertLess(reduced, original)
                    counted += 1
            self.assertEqual(counted, 8)
            self.assertEqual(reference, actual)
            self.assertEqual(sum(r['mode']=='capacity' and r['poisoned']=='0' for r in actual), 6)
            self.assertEqual(sum(r['mode']=='retry' and r['complete']=='1' for r in actual), 6)
            self.assertEqual(sum(r['mode']=='parent' and r['poisoned']=='1' for r in actual), 5)
            self.assertEqual(sum(r['mode']=='publication' and r['poisoned']=='1' for r in actual), 8)
            self.assertEqual(sum(r['mode']=='corrupt' and r['poisoned']=='1' for r in actual), 3)
            self.assertEqual(sum(r['mode']=='mixed' and r['complete']=='1' for r in actual), 136)
            self.assertEqual(sum(r['mode']=='mismatch' and r['retain']=='1' for r in actual), 8)
            bad = [r for r in actual if r['mode']=='invalid']
            self.assertEqual(len(bad), 128)
            self.assertEqual(sum(r['pages']=='20992' and r['skew']=='20991' for r in bad), 4)
            self.assertTrue(all(r['retain']=='1' and r['writes']==r['published']==r['io']=='0' for r in bad))
            measured = [r for r in actual if r['pages']=='20992' and r['mode']=='same']
            self.assertEqual(len(measured), 38)
            self.assertTrue(all(r['asid_tlbi']=='1' and r['sync']=='1' for r in measured))
            self.assertEqual(digest(live), PIN['source_sha256'])


if __name__ == '__main__':
    unittest.main()
