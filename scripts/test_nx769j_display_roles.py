"""Fixtures for the matched swap CPU bounds."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
from nx769j_display_roles import rows, pair, part, ready_bound, ready_records

BEGIN = (b'NX769J GROLE id=369008 v=1 p=0 us=5000000 n=3/0/0/0/0/0 '
         b't=105000/13000/13000 x=602/40000/0/6000/6000 g=30000 drop=0\n')
END = (b'NX769J GROLE id=369008 v=1 p=1 us=5000000 n=3/0/0/0/0/0 '
       b't=100000/16000/16000 x=602/40000/0/10000/10000 g=30000 drop=0\n')
GROUP = dict(id=369008,methods=dict(start_us=5000000,duration_ms=110,dropped=0),
             edge_runtime=dict(gap=dict(samples=3,dropped_edges=0,peak=dict(wall_us=30000)),
                               in_swap=dict(samples=4,dropped_edges=0)))
CLIENTS = [(369008,601,5000000,5009990,5009994),(369008,602,5040000,5049990,5049994)]
LATE = {(369008,602):dict(retirement_status='ok',previous_swap=601,previous_enqueue_us=5009994,
                          begin_us=5040000,previous_post_us=5013000,previous_retirement_log_us=5013004,
                          after_retirement_log_us=26996,after_post_us=27000)}


class Report(unittest.TestCase):
    def test_worker_echoes(self):
        data=BEGIN+END+b'[  5.123456]: '+BEGIN
        summary=pair(GROUP,rows(data),CLIENTS,LATE)
        self.assertEqual(summary['begin']['release_to_begin_floor_us']['off_cpu'],[20994,27000])
        self.assertEqual(summary['end']['gap_floor_us']['off_cpu'],[19999,30000])
        self.assertEqual(summary['end']['current_swap_floor_us']['wall'],[9999,10000])
        self.assertIsNone(pair(GROUP,{},CLIENTS,LATE))
        self.assertIsNone(pair(GROUP,rows(data),CLIENTS,{})['begin']['release_to_begin_floor_us'])

    def test_missing_or_bad_pair(self):
        for data in [BEGIN,BEGIN+END[:-1],BEGIN+END+BEGIN.replace(b'602',b'603'),
                     BEGIN+END.replace(b'602',b'603'),BEGIN+END.replace(b'drop=0',b'drop=1'),
                     BEGIN.replace(b'40000',b'43000')+END,BEGIN+END.replace(b'30000',b'35000'),
                     BEGIN+END.replace(b'/10000/10000',b'/10000/50000'),
                     BEGIN+END.replace(b'5000000',b'5000001')]:
            with self.assertRaises(ValueError):
                pair(GROUP,rows(data),CLIENTS,LATE)

    def test_only_matching_v1_pairs(self):
        for fragment in (BEGIN.replace(b'v=1', b'v=2'), END.replace(b'p=1', b'p=3'),
                         END.replace(b'g=30000', b'g=4294967296'), BEGIN + BEGIN.replace(b'602', b'603')):
            with self.assertRaises(ValueError):
                rows(fragment)
        self.assertEqual(rows(BEGIN.replace(b'GROLE', b'GCPU')), {})

    def test_changed_role(self):
        changed=END.replace(b'n=3/0/0',b'n=2/0/1').replace(b'/0/10000/10000',b'/2/0/0')
        result=pair(GROUP,rows(BEGIN+changed),CLIENTS,LATE)
        self.assertEqual(result['end']['result'],'changed_thread')
        self.assertIsNone(result['end']['peak'])
        self.assertIn('release_to_begin_floor_us',result['begin'])

    def test_fractional_floors(self):
        for dt in range(1,41):
            for busy in range(dt+1):
                for segment in range(dt+1):
                    r=part(dt//4,busy//4,busy//4,segment//4,segment//4)
                    for t in (max(0,segment+busy-dt),min(busy,segment)):
                        for key,n in [('cpu',t),('off_cpu',segment-t)]:
                            self.assertTrue(r[key][0]<=n//4<=r[key][1])


LINE=(b'NX769J GREADY id=369008 v=1 us=5000000 swap=602 b=32000/32000 '
      b'q=2000/2000 sw=1/1 wake=1/8000\n')
END_LINE=(b'NX769J GEND id=369008 v=1 us=5000000 swap=602 b=29000/29000 '
          b'q=1000/1000 sw=4/1 wake=1/4000\n')
ROLE=dict(swap=602,begin=dict(peak=dict(wall_us=40000,cpu_floor_bounds_us=[6000,6000]),
          gap_floor_us=dict(wall=[30000,30000],cpu=[0,6000]),
          release_to_begin_floor_us=dict(wall=[26996,27000],cpu=[0,6000])))

class Ready(unittest.TestCase):
    def test_end_scheduler(self):
        data=LINE+END_LINE+b'[  5.500000]: '+END_LINE
        summary=pair(GROUP,rows(BEGIN+END),CLIENTS,LATE)
        first=ready_bound(ready_records(data)[369008],summary,5000000)
        row=ready_records(data,end=True)[369008]
        last=ready_bound(row,summary,5000000,end=True)
        self.assertEqual(first['last_unblock_to_begin_floor_us'],8000)
        self.assertEqual(last['last_unblock_to_end_floor_us'],4000)
        self.assertEqual(last['last_unblock_relative_to_begin_floor_us'],[5998,6000])
        self.assertEqual(last['release_to_begin_floor_us']['runnable_off_cpu'],[0,1000])
        self.assertEqual(last['current_swap_floor_us']['cpu'],[0,10000])
        self.assertFalse(ready_records(LINE,end=True))
        with self.assertRaises(ValueError):
            ready_bound(row,summary,5000000)
        with self.assertRaises(ValueError):
            ready_records(data+END_LINE.replace(b'602',b'603'),end=True)
        with self.assertRaises(ValueError):
            ready_records(END_LINE[:-1],end=True)
        before=ready_records(END_LINE.replace(b'1/4000',b'1/25000'),end=True)[369008]
        self.assertEqual(ready_bound(before,summary,5000000,end=True)[
            'last_unblock_relative_to_begin_floor_us'],[-15002,-15000])
        earlier=ready_records(END_LINE.replace(b'1/4000',b'0/0'),end=True)[369008]
        self.assertIsNone(ready_bound(earlier,summary,5000000,end=True)[
            'last_unblock_relative_to_begin_floor_us'])

    def test_end_requires_its_own_complete_pair(self):
        summary=pair(GROUP,rows(BEGIN+END),CLIENTS,LATE)
        row=ready_records(END_LINE,end=True)[369008]
        self.assertIsNone(ready_bound(None,summary,5000000,end=True))
        self.assertIsNotNone(ready_bound(row,summary,5000000,end=True))
        changed=END.replace(b'n=3/0/0',b'n=2/0/1').replace(b'/0/10000/10000',b'/2/0/0')
        for role in (None, pair(GROUP,rows(BEGIN+changed),CLIENTS,LATE)):
            with self.assertRaises(ValueError):
                ready_bound(row,role,5000000,end=True)
        for old,new in ((b'v=1',b'v=2'),(b'602',b'603'),(b'5000000',b'5000001'),
                        (b'4/1',b'4/5'),(b'1/4000',b'0/4000'),(b'1/4000',b'1/40001'),
                        (b'29000/29000',b'29001/29001'),(b'1000/1000',b'990/990'),
                        (b'1000/1000',b'0/4294967296')):
            with self.subTest(old=old,new=new), self.assertRaises(ValueError):
                r=ready_records(END_LINE.replace(old,new),end=True)
                ready_bound(r[369008],summary,5000000,end=True)

    def test_bounds(self):
        r=ready_records(LINE+b'[  5.500000]: '+LINE)
        s=ready_bound(r[369008],ROLE,5000000)
        self.assertEqual(s['gap_floor_us']['blocked'],[21999,30000])
        self.assertEqual(s['release_to_begin_floor_us']['runnable_off_cpu'],[0,2000])
        self.assertEqual(s['last_unblock_to_begin_floor_us'],8000)
        self.assertIsNone(ready_bound(None,None,None))

    def test_bad_fields(self):
        for data in (LINE[:-1],LINE+LINE.replace(b'602',b'603'),
                     LINE.replace(b'5000000',b'5000001'),LINE.replace(b'602',b'604'),
                     LINE.replace(b'1/8000',b'0/8000'),LINE.replace(b'1/1',b'1/2'),
                     LINE.replace(b'32000/32000',b'32001/32001'),
                     LINE.replace(b'2000/2000',b'1980/1980')):
            with self.assertRaises(ValueError):
                ready_bound(ready_records(data)[369008],ROLE,5000000)
        with self.assertRaises(ValueError):
            ready_bound(ready_records(LINE)[369008],None,5000000)


if __name__=='__main__':
    unittest.main()
