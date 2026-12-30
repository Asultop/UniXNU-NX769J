import json,sys,unittest
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/'scripts'))
import nx769j_frame_cost as fc

class FrameCostAnalysis(unittest.TestCase):
    def test_uint32_delta(self):
        self.assertEqual(fc.u32_delta(2,0xffffffff),3)

    def test_echo_removal_and_exact_tl_association(self):
        raw=(b"[ 1.0]: NX769J TL s id=7 swap=1 n=10 begin=100 end=120 q=130 store=150 observed=160 jobs=1 cp=2\n"
             b"NX769J TL s id=7 swap=1 n=10 begin=100 end=120 q=130 store=150 observed=160 jobs=1 cp=2\n"
             b"[ 1.1]: NX769J COST seq=10 us=140 q=1 cold=2 compile=10 lock=3 drain=4 scheduled=5 shadow=6 writer=7 timeout=8\n"
             b"NX769J COST seq=10 us=140 q=1 cold=2 compile=10 lock=3 drain=4 scheduled=5 shadow=6 writer=7 timeout=8\n")
        # swap_timing needs a complete touch capture, so test the lower-level parsers here.
        console=fc.timeline_console(raw)
        costs,rawc,dupc=fc.records(console,fc.COST_RE,("seq","us",*fc.COST_FIELDS))
        swaps,raws,dups=fc.records(console,fc.SWAP_RE,("id","swap","n","begin","end","q","store","observed","jobs","cp"))
        self.assertEqual((rawc,dupc,len(costs)),(2,1,1)); self.assertEqual((raws,dups,len(swaps)),(2,1,1))
        assoc=fc.associate(swaps,fc.cost_deltas(costs)); self.assertEqual(assoc[0]["association"],"unique_interval")
        self.assertEqual(assoc[0]["cost_seq"],10)
        self.assertEqual(assoc[0]["cost_minus_end_us"],20)
        self.assertEqual(assoc[0]["store_minus_previous_cost_us"],10)

    def test_tl_retire_n_is_independent_from_gc_sequence(self):
        swaps=[{"id":1,"swap":2,"n":900,"begin":100,"end":120,"q":130,"store":150,"observed":160,"jobs":0,"cp":0}]
        costs=[{"seq":7,"us":140,**{k:0 for k in fc.COST_FIELDS}}]
        row=fc.associate(swaps,fc.cost_deltas(costs))[0]
        self.assertEqual(row["association"],"unique_interval")
        self.assertEqual(row["cost_seq"],7)
        self.assertNotEqual(swaps[0]["n"],row["cost_seq"])

    def test_overlapping_cost_interval_is_ambiguous_and_spans_are_separate(self):
        swaps=[{"id":1,"swap":2,"n":900,"begin":100,"end":120,"q":130,"store":200,"observed":210,"jobs":0,"cp":0}]
        costs=[{"seq":7,"us":140,**{k:0 for k in fc.COST_FIELDS}}, {"seq":8,"us":180,**{k:0 for k in fc.COST_FIELDS}}, {"seq":9,"us":240,**{k:0 for k in fc.COST_FIELDS}}]
        row=fc.associate(swaps,fc.cost_deltas(costs))[0]
        self.assertEqual(row["association"],"overlap_ambiguous")
        self.assertEqual(row["overlap_cost_seqs"],[7,8])
        self.assertEqual(row["previous_cost_seq"],8)
        self.assertEqual(row["next_cost_seq"],9)
        self.assertEqual(row["store_minus_previous_cost_us"],20)
        self.assertEqual(row["next_cost_minus_store_us"],40)

    def test_missing_cost_is_reported(self):
        swaps=[{"id":1,"swap":1,"n":4,"begin":10,"end":20,"q":30,"store":25,"observed":35,"jobs":0,"cp":0}]
        self.assertEqual(fc.associate(swaps,[])[0]["association"],"missing_interval")

    def test_skip_interval_from_before_gesture_or_after_release(self):
        samples = [
            dict(seq=i, us=us, **{k:n for k in fc.COST_FIELDS})
            for i,(us,n) in enumerate([(45,0), (130,99), (180,103), (220,119)], 1)
        ]
        swaps = [dict(id=7, n=n, begin=t-12, end=t-10, q=t-9, store=t+1)
                 for n,t in enumerate([130,180,220], 20)]
        gestures = [dict(id=7,down_us=100,up_us=200,stop_us=250)]
        rows = fc.associate(swaps,fc.cost_deltas(samples))
        g = fc.gesture_costs(7,swaps,rows,gestures)
        self.assertEqual(g["compile_delta_internal_us"], 4)
        self.assertEqual(g["sampled_interval_us"], 50)
        self.assertEqual(g["covered_intervals"], 1)
        empty = fc.gesture_costs(7,swaps[:1],rows[:1],gestures)
        self.assertIsNone(empty["compile_delta_internal_us"])

    def test_previous_copy_disambiguates_serial_worker(self):
        samples = [dict(seq=i, us=t, **{k:0 for k in fc.COST_FIELDS})
                   for i,t in enumerate([140,168], 1)]
        swaps = [dict(id=1,n=1,begin=100,end=109,q=110,store=150),
                 dict(id=1,n=2,begin=110,end=123,q=124,store=190)]
        rows = fc.associate(swaps,fc.cost_deltas(samples))
        self.assertEqual([r['cost_seq'] for r in rows],[1,2])

    def test_overlap_statement_is_present(self):
        self.assertIn("must not be summed",fc.gesture_costs(1,[],[],[])["overlap_note"])

if __name__=="__main__": unittest.main()

