"""Exercise a lost latch wake and refused family activation on the real overlap state."""
from pathlib import Path
import runpy
import unittest


WAKE = runpy.run_path(str(Path(__file__).with_name("test_nx769j_display_wake.py")))
REFERENCE = WAKE["REFERENCE"]
between, compile_run = WAKE["between"], WAKE["compile_run"]

PARKED = r"""
static void park(Display &d) {
    d.nxPosted={&d.a,d.a.generation};
    d.nxTryNext();
    assert(!d.nxGuardPolls && d.gpuRequest && d.timer.delay==250000);
    d.finishGpuSwap(0);
    assert(!d.gpuRequest && d.nxNext.done && d.nxGuardPolls==1 && d.timer.delay==4000);
}
int main() {
    // A timeout or an incomplete hardware proof must never promote the next frame.
    Display d;
    park(d);
    d.checkGuard();
    d.flushed=true;d.checkGuard();
    d.matched=true;d.checkGuard();
    assert(!d.flips && !d.activations && !d.nxGuardHits);
    d.advanced=true;d.checkGuard();
    assert(d.flips==1 && d.activations==1 && d.proofs==1 && d.nxGuardHits==1);
    assert(!d.nxNext.request && !d.nxGuardPolls);
    d.checkGuard();
    assert(d.flips==1 && d.activations==1 && d.proofs==1);

    Display stale;
    park(stale);
    ++stale.a.generation;
    stale.confirm();
    stale.checkGuard();
    assert(!stale.flips && !stale.activations && !stale.proofs && stale.nxGuardDrops==1);
    Display reused;
    park(reused);
    ++reused.b.generation;
    reused.confirm();
    reused.checkGuard();
    assert(!reused.flips && !reused.activations && !reused.proofs && reused.nxGuardDrops==1);
    Display pending;
    park(pending);
    for(unsigned n=0;n<20;++n)pending.checkGuard();
    assert(pending.checks==12 && pending.nxGuardDrops==1 && !pending.flips && !pending.proofs);
    // The ordinary latch timer remains authoritative after guard exhaustion.
    pending.confirm();pending.latchTick();
    assert(pending.flips==1);

    // A new deadline set by the successor during reentrant promotion is untouched.
    Display promoted;
    park(promoted);
    promoted.confirm();
    promoted.nxPollGuard([&] {
        promoted.latchTick();
        promoted.timer.delay=250000;
        promoted.nxPosted={&promoted.b,promoted.b.generation};
    });
    assert(promoted.flips==1 && promoted.timer.delay==250000);

    Display cancelled;
    park(cancelled);
    cancelled.nxResetGuard();
    cancelled.nxCancelNext();
    cancelled.confirm();cancelled.checkGuard();
    assert(!cancelled.activations && !cancelled.flips && !cancelled.timer.delay);

    // Activation retry must consume the original proof exactly once. Missing
    // acknowledgments never become GPU completions as a result of the retry.
    Display delayed;
    park(delayed);
    delayed.confirm();delayed.failures=2;delayed.checkGuard();
    assert(delayed.nxHeld.attempts==1 && delayed.latch.delay==1000 && !delayed.flips);
    delayed.latchTick();delayed.latchTick();delayed.latchTick();
    assert(delayed.proofs==1 && delayed.activations==3 && delayed.flips==1);
    assert(delayed.nxActivateRecovered==1 && delayed.nxActivateFaults==2);
    Display inflight;
    inflight.nxPosted={&inflight.a,inflight.a.generation};
    inflight.nxTryNext();inflight.confirm();inflight.failures=1;
    inflight.latchTick();inflight.latchTick();
    assert(inflight.gpuRequest && !inflight.flips && inflight.timer.delay==250000);
    inflight.finishGpuSwap(0);
    assert(inflight.flips==1 && inflight.proofs==1);
    Display old;
    park(old);
    old.confirm();old.failures=1;old.checkGuard();++old.a.generation;
    old.latchTick();
    assert(old.activations==1 && old.proofs==1 && !old.flips);
    Display blocked;
    park(blocked);
    blocked.confirm();blocked.failures=100;blocked.checkGuard();
    for(unsigned n=0;n<9;++n)blocked.latchTick();
    assert(blocked.activations==5 && blocked.nxHeld.exhausted);
    assert(!blocked.flips && blocked.proofs==1 && !blocked.nxActivateRecovered);
}
"""


@unittest.skipUnless(REFERENCE.is_file(), "pinned GOP source unavailable")
class DisplayGuard(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.text = WAKE["LEGACY"]["MODULE"].patch(REFERENCE.read_text(encoding="utf-8"))

    def test_parked_reply_and_confirmed_retry(self):
        text = self.text
        completion = between(text, "    void finishGpuSwap(int status) {", "            nxGpuDone=mach_absolute_time();")
        timer = between(text, "    void fenceTick(bool fromIrq=false) {", "        if(!fenceFor")
        retry = between(text, "    void latchTick() {", "        if(!latchRequest)return;")
        first = between(text, "        if(nxSplash && (nxPosted.request!=request", "        if(stagedRequest) {")
        fixture = WAKE["OVERLAP"]["HARNESS"].split("int main()")[0]
        fixture = fixture.replace('#include "completion.inc"', completion.split("\n", 1)[1] + "\n        }")
        fixture = fixture.replace('#include "timer.inc"', timer.split("\n", 1)[1])
        fixture = fixture.replace("struct Pin {", "struct Pin {bool active() const {return deferred;}")
        fixture = fixture.replace("    void retire() {", """
        Timer latch,*latchTimer=&latch;
        bool timedKickDeferred=false,advanced=false,flushed=false,matched=false;
        unsigned failures=0,checks=0,proofs=0,activations=0;
        void confirm() {advanced=flushed=matched=true;}
        bool retireSwap(Req req,bool force,uint64_t at) {
            assert(req==&a && head==req && force && at==10101 && proofs==1);
            ++activations;
            if(failures){--failures;return false;}
            head=queued;return true;
        }
        void checkGuard(){nxPollGuard([this]{latchTick();});}
        """ + retry + """
            if(!latchRequest)return;
            ++checks;
            if(!advanced || !flushed || !matched)return;
            ++proofs;
            nxDropGuard();
            Req request=latchRequest;latchRequest=nullptr;
            uint64_t confirmedTime=10101;
        """ + first + """
            transferred=false;kickSwapQueue();
        }
        void retire() {""")
        compile_run(fixture + PARKED)

    def test_both_timers_share_one_latch_proof(self):
        text = self.text
        action = between(text, "    void fenceTick(bool fromIrq=false)", "    void flipStagedNow()")
        self.assertIn("nxPollGuard([this] { latchTick(); })", action)
        self.assertNotIn("retireSwap(", action)
        self.assertLess(action.index("if(gpuRequest && nxOffered)"), action.index("nxPollGuard("))
        latch = between(text, "    void latchTick()", "    void directToBoot()")
        self.assertLess(latch.index("if(nxLatchPending(flush,late))"), latch.index("nxDropGuard();"))
        self.assertLess(latch.index("nxDropGuard();"), latch.index("if(!retireSwap(request,true,confirmedTime))"))
        self.assertIn("if(!nxHeldLive())", latch)
        self.assertIn("retireSwap(held.head.request,true,held.confirmed)", latch)
        self.assertIn("d->nxResetGuard();", text)
        self.assertIn("d->nxHoldRetire(req,rel.retireTime)", text)


if __name__ == "__main__":
    unittest.main()
