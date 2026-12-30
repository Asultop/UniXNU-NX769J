"""Exercise the growth transaction without a serial port or a 16 GiB buffer."""
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/'tools'))
import nx769j_hfs_growth as growth


class Delta(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.ledger = Path(tmp.name)/'events'
        self.positions = (growth.FIRST+1, growth.FIRST+1048576, growth.END-1, growth.FIRST)
        self.a = [bytes([i])*growth.PAGE for i in range(4)]
        self.b = [bytes([i+16])*growth.PAGE for i in range(4)]
        self.rows = [dict(lba=p, sectors=1, offset=i*growth.PAGE,
                          old=growth.sha(self.a[i]), new=growth.sha(self.b[i]))
                     for i, p in enumerate(self.positions)]
        self.media = dict(zip(self.positions, self.a))
        self.log = []
        self.session = {'session': 'fixture-stop-1', 'never_mounted': True}
        # Use a four-page plan only inside this test. The deployed callback
        # API accepts only the fingerprint of the real 92-row plan.
        compact = json.dumps(self.rows, sort_keys=True, separators=(',', ':')).encode()
        pin = patch.object(growth, 'EXPECTED_ROWS', (len(self.rows), growth.sha(compact)))
        pin.start()
        self.addCleanup(pin.stop)

    def checkpoint(self, phase):
        self.log.append(phase)
        return self.session

    def compare(self, phase, i, start, count):
        self.assertEqual((start, count), (self.positions[i], 1))
        return self.media[start]

    def program(self, i, start, count, buf):
        self.assertEqual((start, count), (self.positions[i], 1))
        self.log.append(i)
        self.media[start] = buf

    def transfer(self, *, reverse=False, compare=None, program=None, checkpoint=None):
        return growth.apply_delta(self.rows, io.BytesIO(b''.join(self.a if reverse else self.b)),
                                  compare or self.compare, program or self.program,
                                  checkpoint or self.checkpoint, reverse=reverse, ledger=self.ledger)

    def undo(self, *, compare=None, program=None, checkpoint=None, grown=True):
        return growth.undo_interrupted(self.rows, io.BytesIO(b''.join(self.a)),
                                       compare or self.compare, program or self.program,
                                       checkpoint or self.checkpoint, self.ledger,
                                       grown=io.BytesIO(b''.join(self.b)) if grown else None)

    def cut(self, index, length):
        def writer(i, lba, n, data):
            if i == index:
                self.media[lba] = data[:length] + self.media[lba][length:]
                raise OSError('interrupted')
            self.program(i, lba, n, data)
        return writer

    def test_roundtrip(self):
        for reverse in (False, True):
            result = self.transfer(reverse=reverse)
            self.assertEqual(list(self.media.values()), self.a if reverse else self.b)
            self.assertEqual(result['readback_bytes'], 4*growth.PAGE)
            self.assertFalse(result['full_readback'])
            self.assertEqual(self.log, ['before', 'ready', 'program', 0, 'program', 1,
                                        'program', 2, 'precommit', 3, 'after'])
            self.log.clear()

    def test_wrong_preimage_blocks_all_writes(self):
        self.media[growth.FIRST] = self.b[-1]
        with self.assertRaisesRegex(ValueError, 'changed source'):
            self.transfer()
        self.assertEqual(self.log, ['before'])

    def test_failed_readback_stops_before_primary(self):
        def compare(phase, i, *args):
            return self.a[i] if phase == 'verify' and i == 1 else self.compare(phase, i, *args)
        with self.assertRaisesRegex(ValueError, 'readback mismatch'):
            self.transfer(compare=compare)
        self.assertEqual(self.log, ['before', 'ready', 'program', 0, 'program', 1])
        self.assertEqual(self.media[growth.FIRST], self.a[-1])
        self.media[self.positions[1]] = self.a[1][:64]+self.b[1][64:]
        self.assertEqual(self.undo(), [0, 1])
        self.assertEqual(list(self.media.values()), self.a)

    def test_foreign_tail_rejected_before_undo(self):
        def fail(phase, i, *args):
            return self.a[i] if phase == 'verify' and i == 0 else self.compare(phase, i, *args)
        with self.assertRaisesRegex(ValueError, 'readback mismatch'):
            self.transfer(compare=fail)
        self.media[self.positions[2]] = self.b[2]
        with self.assertRaisesRegex(ValueError, 'unexpected data'):
            self.undo()
        self.assertEqual(self.log[-1], 'recover-before')

    def test_completed_migration_cannot_be_undone_as_interrupted(self):
        self.transfer()
        with self.assertRaisesRegex(ValueError, 'completed'):
            self.undo()

    def test_two_torn_extents_and_repeated_recovery(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(3, 157))
        with self.assertRaises(OSError):
            self.undo(program=self.cut(1, 123))
        self.assertEqual(self.media[self.positions[0]], self.a[0])
        self.assertNotIn(self.media[self.positions[1]], (self.a[1], self.b[1]))
        self.assertNotIn(self.media[self.positions[3]], (self.a[3], self.b[3]))
        with self.assertRaises(OSError):
            self.undo(program=self.cut(1, 788))
        self.assertEqual(self.undo(), [1, 2, 3])
        self.assertEqual(list(self.media.values()), self.a)
        self.assertEqual(self.log[-3:], ['recover-precommit', 3, 'recover-after'])
        for fn in (self.undo, lambda: self.transfer(reverse=True), lambda: growth.mark_mounted(self.ledger)):
            with self.assertRaisesRegex(ValueError, 'closed'):
                fn()

    def test_done_but_unconfirmed_write_is_not_repeated(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(2, 0))
        with self.assertRaises(OSError):
            self.undo(program=self.cut(0, growth.PAGE))
        self.assertEqual(self.undo(), [1])
        self.assertEqual(list(self.media.values()), self.a)

    def test_original_torn_extent_frozen_during_undo(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(2, 17))
        with self.assertRaises(OSError):
            self.undo(program=self.cut(0, 78))
        # Even an otherwise valid old/new mix is unexpected here. The
        # in-flight undo targeted row zero, leaving row two untouched.
        self.media[self.positions[2]] = self.b[2][:50] + self.a[2][50:]
        self.log.clear()
        with self.assertRaisesRegex(ValueError, 'extent changed during recovery'):
            self.undo()
        self.assertEqual(self.log, ['recover-before'])

    def test_reverse_then_interrupted_recovery(self):
        self.transfer()
        self.log.clear()
        with self.assertRaises(OSError):
            self.transfer(reverse=True, program=self.cut(1, 514))
        with self.assertRaisesRegex(ValueError, 'reversing'):
            growth.mark_mounted(self.ledger)
        with self.assertRaisesRegex(ValueError, 'unmounted growth'):
            self.transfer(reverse=True)
        with self.assertRaises(OSError):
            self.undo(program=self.cut(2, 99))
        self.assertEqual(self.undo(), [2, 3])
        self.assertEqual(list(self.media.values()), self.a)
        self.assertEqual([i for i in self.log if type(i) is int], [0, 1, 2, 3])

    def test_reverse_interrupted_after_primary(self):
        self.transfer()
        with self.assertRaises(OSError):
            self.transfer(reverse=True, program=self.cut(3, growth.PAGE))
        self.assertEqual(self.undo(), [])
        self.assertEqual(list(self.media.values()), self.a)

    def test_torn_bytes_must_come_from_exact_position(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(2, 64))
        with self.assertRaisesRegex(ValueError, 'both staging'):
            self.undo(grown=False)
        self.media[self.positions[2]] = self.b[1][:1] + self.a[2][1:]
        self.log.clear()
        with self.assertRaisesRegex(ValueError, 'foreign bytes'):
            self.undo()
        self.assertEqual(self.log, ['recover-before'])

    def test_short_read_digest_and_malformed_return_rejected(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(1, 224))
        for bad in (None, False, 'f'*64, self.rows[1]['old'], b'z'*64,
                    self.a[1][:-1], self.b[1]+b'0', bytearray(self.a[1])):
            def wrong(phase, i, *args):
                return bad if i == 1 else self.compare(phase, i, *args)
            self.log.clear()
            with self.assertRaisesRegex(ValueError, 'complete read'):
                self.undo(compare=wrong)
            self.assertEqual(self.log, ['recover-before'])
        self.assertEqual(self.undo(), [0, 1])

    def test_corrupt_restored_prefix_or_untouched_tail(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(2, 189))
        with self.assertRaises(OSError):
            self.undo(program=self.cut(1, 87))
        for i in (0, 3):
            self.media[self.positions[i]] = self.b[i]
            self.log.clear()
            with self.assertRaisesRegex(ValueError, 'unexpected data'):
                self.undo()
            self.assertEqual(self.log, ['recover-before'])
            self.media[self.positions[i]] = self.a[i]
        self.assertEqual(self.undo(), [1, 2])

    def test_mount_and_reverse_are_mutually_exclusive(self):
        self.transfer()
        growth.mark_mounted(self.ledger)
        self.log.clear()
        for fn in (self.undo, lambda: self.transfer(reverse=True), lambda: growth.mark_mounted(self.ledger)):
            with self.assertRaisesRegex(ValueError, 'mounted'):
                fn()
        self.assertFalse(self.log)
        self.assertEqual(list(self.media.values()), self.b)

    def test_handoff_lock_allows_only_one_operation(self):
        self.transfer()
        with growth.exclusive(self.ledger):
            with self.assertRaises(OSError):
                growth.mark_mounted(self.ledger)
            with self.assertRaises(OSError):
                self.transfer(reverse=True)
        growth.mark_mounted(self.ledger)

    def test_restore_rechecks_mount_before_every_program(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(3, 117))
        def booted(phase):
            return {**self.session, 'never_mounted': not (phase == 'recover-program' and 0 in self.log)}
        self.log.clear()
        with self.assertRaisesRegex(ValueError, 'unmounted'):
            self.undo(checkpoint=booted)
        self.assertEqual([i for i in self.log if type(i) is int], [0])
        with self.assertRaisesRegex(ValueError, 'mounted'):
            self.undo()

    def test_wrong_session_and_mount_evidence(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(1, 128))
        with self.assertRaisesRegex(ValueError, 'incomplete'):
            growth.mark_mounted(self.ledger)
        for state in (None, {}, {'session': '', 'never_mounted': True},
                      {'session': 'new-stop', 'never_mounted': True},
                      {**self.session, 'mounted': True},
                      {**self.session, 'never_mounted': 1}, {'session': 'fixture-stop-1'}):
            with self.assertRaises(ValueError):
                self.undo(checkpoint=lambda phase: state)
        with self.assertRaisesRegex(ValueError, 'unmounted'):
            self.undo(checkpoint=lambda phase: {**self.session, 'never_mounted': False})
        with self.assertRaisesRegex(ValueError, 'mounted'):
            self.undo()

    def test_writer_error_keeps_intent_and_never_advances(self):
        with self.assertRaisesRegex(ValueError, 'program failed'):
            self.transfer(program=lambda *unused: False)
        self.assertTrue((self.ledger/'000-intent').is_file())
        self.assertFalse((self.ledger/'000-verified').exists())
        self.assertEqual(self.undo(), [])

    def test_precommit_gate_rechecked_before_primary(self):
        def moved(phase):
            return {**self.session, 'session': 'new-stop'} if phase == 'precommit' else self.session
        with self.assertRaisesRegex(ValueError, 'session changed'):
            self.transfer(checkpoint=moved)
        self.assertEqual(self.media[growth.FIRST], self.a[-1])
        self.assertEqual(self.undo(), [0, 1, 2])

    def test_failed_restore_verification_reconciled(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(2, 11))
        def fail(phase, i, *args):
            return b'' if phase == 'restored' and i == 1 else self.compare(phase, i, *args)
        with self.assertRaisesRegex(ValueError, 'complete read'):
            self.undo(compare=fail)
        self.assertEqual(self.undo(), [2])
        self.assertEqual(list(self.media.values()), self.a)

    def test_torn_journal_and_out_of_order_rejected(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(2, 99))
        issued = self.ledger/'001-intent'
        original = issued.read_bytes()
        issued.write_bytes(original[:-1])
        with self.assertRaisesRegex(ValueError, 'incomplete journal'):
            self.undo()
        issued.write_bytes(original)
        growth.journal(self.ledger, 'verified', 3)
        with self.assertRaisesRegex(ValueError, 'out-of-order'):
            self.undo()

    def test_unpublished_journal_record_is_inert(self):
        with self.assertRaises(OSError):
            self.transfer(program=self.cut(0, 128))
        (self.ledger/'.pending').write_bytes(b'short')
        self.assertEqual(self.undo(), [0])

    def test_plan_mutation_rejected_before_device_callback(self):
        self.rows[0]['new'] = 'a'*64
        with self.assertRaisesRegex(ValueError, 'unexpected migration rows'):
            self.transfer()
        self.assertFalse(self.log)

    def test_layout(self):
        for i, kw in ((0, dict(lba=growth.FIRST)), (0, dict(lba=growth.FIRST-1)),
                      (1, dict(lba=growth.FIRST+1)), (1, dict(sectors=0)),
                      (1, dict(sectors=growth.BATCH+1)), (1, dict(offset=1)),
                      (2, dict(lba=growth.END)), (3, dict(sectors=2))):
            rows = [dict(r) for r in self.rows]
            rows[i].update(kw)
            with self.assertRaises(ValueError):
                growth.validate(rows)

    def test_synthetic_changes(self):
        page = growth.PAGE
        count = 3*growth.UNIT
        a = bytes(page*count)
        b = bytearray(a)
        b[0], b[page], b[-1] = 1, 2, 3
        before, after = io.BytesIO(), io.BytesIO()
        with patch.object(growth, 'END', growth.FIRST+count), \
                patch.object(growth, 'validate', side_effect=lambda rows: before.tell()):
            changes = growth.diff([(growth.FIRST, a)], io.BytesIO(b), before, after)
            self.assertEqual(len(changes), 3)
            self.assertEqual(changes[-1]['lba'], growth.FIRST)
            out = bytearray(a)
            for r in changes:
                pos = (r['lba']-growth.FIRST)*page
                size = r['sectors']*page
                out[pos:pos+size] = after.getvalue()[r['offset']:r['offset']+size]
            self.assertEqual(out, b)
            with self.assertRaises(ValueError):
                growth.diff([(growth.FIRST, a)], io.BytesIO(b[:-1]), before, after)


if __name__ == '__main__':
    unittest.main()
