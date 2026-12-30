"""Receipt-only post-mount review. Never open image payloads or a device."""
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import nx769j_hfs_postmount as post

pair, g = post.pair, post.g
ORIGINAL_BINDING = '1ab93b40f41e23d2486498d706d80d97b42c4193063784bea776b40fc7116e22'


class PostMount(unittest.TestCase):
    def use(self, guard):
        obj = guard.start()
        self.addCleanup(guard.stop)
        return obj

    def setUp(self):
        for owner, names in (
                (pair, ('open_pair', 'inspect_pair', '_verify_rollback')),
                (pair.edl, ('open_session', '_bound_session', 'windows_arrival')),
                (pair.edl.vendor, ('require_exact_edl', 'load_workflow')),
                (g, ('read_plan', 'commit'))):
            for name in names:
                self.use(patch.object(owner, name, side_effect=AssertionError(name)))
        self.chunks = tuple(g.sha(bytes([i])) for i in range(32))
        self.old = {k: g.sha(k.encode()) for k in pair.ORDER}

    def assert_offline(self, report):
        for field in ('device_access', 'data_written', 'payloads_rehashed',
                      'live_backup_verified', 'restore_authorized', 'boot_authorized',
                      'inverse_delta_allowed', 'ready_to_restore'):
            self.assertIs(report[field], False)
        self.assertTrue(report['rehearsal']['synthetic'])
        self.assertFalse(report['rehearsal']['automatic_merge'])
        self.assertTrue(report['rehearsal']['inverse_would_overwrite_later_change'])
        self.assertTrue(report['rehearsal']['inverse_would_leave_later_bytes'])

    def test_later_generation(self):
        def attempt(saved):
            return post.simulate(self.chunks, self.old, saved, list(self.chunks), self.old.copy())
        for item in post.EXAMPLE:
            with self.subTest(omitted=item):
                saved = post.EXAMPLE.copy()
                del saved[item]
                with self.assertRaisesRegex(ValueError, 'not preserved'):
                    attempt(saved)
        for saved in (post.EXAMPLE, dict(post.EXAMPLE, wal=('changes-8', 'different-group')),
                      dict(post.EXAMPLE, modified=('revised-content', 'missing-attributes'))):
            with self.assertRaisesRegex(ValueError, 'not preserved'):
                attempt(saved)
        self.assertEqual(attempt(post.EXAMPLE.copy())['preserved_records'], 6)

    def test_incomplete_source_or_pair(self):
        for staged in (self.chunks[:6], self.chunks[:-1], self.chunks[::-1],
                       self.chunks[:13]+('foreign',)+self.chunks[14:]):
            with self.assertRaisesRegex(ValueError, 'incomplete or reordered'):
                post.simulate(self.chunks, self.old, post.EXAMPLE.copy(), staged, self.old.copy())
        for bad in ({}, {'boot_a': self.old['boot_a']}, dict(self.old, vendor_boot_a='different')):
            with self.assertRaisesRegex(ValueError, 'old boot pair'):
                post.simulate(self.chunks, self.old, post.EXAMPLE.copy(), self.chunks, bad)

    def test_coverage(self):
        delta = dict(rows=[dict(lba=g.FIRST+g.CHUNK-1, sectors=2)],
                     changed_extent_bytes=2*g.PAGE, unchanged_bytes=(g.END-g.FIRST-2)*g.PAGE)
        report = post.rehearse(delta, self.chunks, self.old)
        self.assertEqual(report['coverage_chunks'], {'partial': 2, 'outside': 30})
        delta['unchanged_bytes'] -= g.PAGE
        with self.assertRaisesRegex(ValueError, 'coverage'):
            post.rehearse(delta, self.chunks, self.old)

    def test_receipt_guards(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            with self.assertRaisesRegex(ValueError, 'distinct'):
                post.review(root, root, root, root, ORIGINAL_BINDING)
            with self.assertRaisesRegex(ValueError, 'local archive'):
                post.directory(Path('relative'))
            marker = root/'survey.json'
            marker.write_bytes(b'{}')
            with self.assertRaisesRegex(ValueError, 'survey mismatch'):
                post.read_layout(root, root)
            marker.write_bytes(bytes(post.MAX_RECEIPT+1))
            with self.assertRaisesRegex(ValueError, 'length'):
                post.receipt(marker)

    def test_pair_cross_checks(self):
        previous, candidate = Path('original'), Path('grown')
        target = {part: g.sha(part.encode()+b'new') for part in pair.ORDER}
        gpt = bytes(pair.EXTENTS['PrimaryGPT'][1]*g.PAGE)
        info = dict(plan=g.PLAN, previous=self.old, previous_kernel=g.sha(b'old'),
                    target=target, kernel=g.sha(b'new'), recovery=g.sha(b'recovery'),
                    gpt=g.sha(gpt), host_report=g.sha(b'host'), source_list=g.sha(b'source'))
        digest = g.sha(pair._bytes(info))
        record = dict(verified=True, reset=False, partition_write=list(pair.ORDER),
                      candidate=self.old, backup={'recovery_a': info['recovery']},
                      readback=dict(self.old, recovery_a=info['recovery']))
        record['gpt-before'] = record['gpt-after'] = info['gpt']
        docs = {
            candidate/'logs/pair-binding.json': dict(info, binding=digest),
            previous/'handset/install-record.json': record,
            previous/'handset/gpt-after/gpt.bin': gpt,
            candidate/'preflight.log': b'host\r\n',
            candidate/'logs/source.sha': b'source',
        }
        for path, mode, images, kernel in (
                (previous, 'shadow', self.old, info['previous_kernel']),
                (candidate, 'persistent-16g', target, info['kernel'])):
            docs[path/'candidate/manifest.json'] = dict(
                inputs=dict(target=post.PROFILE, hfs_mode=mode, app_namespace='alias',
                            members=dict(kernel=kernel), kernel=dict(sha256=kernel)),
                output_sha256=images['boot_a'],
                vendor_boot_a=dict(output_sha256=images['vendor_boot_a']))
        self.use(patch.object(post, 'receipt', side_effect=lambda p:
                             docs[p] if isinstance(docs[p], bytes) else pair._bytes(docs[p])))
        self.use(patch.object(pair, '_file', side_effect=lambda path,size: self.assertGreater(size, 0)))
        self.assertEqual(post.read_pair(previous, candidate, digest), info)
        with self.assertRaisesRegex(ValueError, 'binding'):
            post.read_pair(previous, candidate, 'f'*64)
        for obj, key, changed in (
                (record, 'verified', False), (record, 'gpt-after', 'other'),
                (record['readback'], 'vendor_boot_a', 'other'),
                (docs[previous/'candidate/manifest.json']['inputs'], 'hfs_mode', 'persistent-16g'),
                (docs, candidate/'logs/source.sha', b'other'),
                (docs, candidate/'preflight.log', b'other')):
            with patch.dict(obj, {key: changed}), self.assertRaises(ValueError):
                post.read_pair(previous, candidate, digest)

    @unittest.skipUnless(os.getenv('NX769J_POSTMOUNT_ROOT'), 'private archive root not selected')
    def test_recorded_pair(self):
        root = Path(os.environ['NX769J_POSTMOUNT_ROOT'])
        opened = []
        original = Path.open

        def read_only(path, mode='r', *args, **kwargs):
            self.assertEqual(mode, 'rb')
            self.assertIn(path.name, {'survey.json', 'delta.json', 'pair-binding.json', 'manifest.json',
                                      'install-record.json', 'gpt.bin', 'source.sha', 'preflight.log'})
            opened.append(path)
            return original(path, mode, *args, **kwargs)

        with patch.object(Path, 'open', read_only):
            report = post.review(root/'r295-reader/rollback', root/'r315-growth/plan',
                                 root/'r334-park', root/'r335-data16', ORIGINAL_BINDING)
        self.assertEqual(len(opened), 9)
        self.assertEqual(report['rehearsal']['coverage_chunks'], {'partial': 13, 'outside': 19})
        self.assertEqual(sum(report['previous_layout_bytes'].values()), 16 << 30)
        self.assert_offline(report)


if __name__ == '__main__':
    unittest.main()
