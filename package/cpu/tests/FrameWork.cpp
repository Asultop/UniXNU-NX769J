// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../FrameReadDemand.h"
#include "../../gpu/FrameWork.h"
#include "../../storage/FrameReadCadence.h"
#include <cassert>
#include <cstdio>
#include <initializer_list>

using namespace nx769j_frame;

static void scan() {
    nx769j_bcl::Guard supply{};
    supply.enabled = true;
    supply.band = nx769j_bcl::Normal;
    supply.banks[1].mv = 4000;
    supply.good = 8;
    int temp[] = {420, 410, 420, 390, 400};
    int busy[] = {100, 59, 60, 95};
    Demand frame{};
    ReadDemand scan{};
    auto tick = [&](bool eligible) {
        frame.update(supply, temp, true, busy, false, false);
        scan.update(frame, busy, eligible);
        assert(frame.ceiling[0] == 0 && frame.l3KHz == 0);
        assert(frame.ceiling[1] == BaseKHz);
    };
    tick(true);
    assert(frame.ceiling[2] == BaseKHz);
    tick(true);
    assert(frame.ceiling[2] == MidKHz && frame.ceiling[3] == MidKHz);
    busy[2] = 45;
    busy[3] = 44;
    tick(true);
    assert(frame.ceiling[2] == MidKHz && frame.ceiling[3] == BaseKHz);
    assert(scan.admitted[2] == 2 && scan.admitted[3] == 1);
    tick(false);
    assert(frame.ceiling[2] == BaseKHz);
    busy[2] = -1;
    busy[3] = 101;
    tick(true);
    assert(!scan.streak[2] && !scan.streak[3]);
    busy[2] = 100;
    supply.banks[1].mv = 3650;
    tick(true);
    tick(true);
    assert(!scan.streak[2] && frame.ceiling[2] == BaseKHz);
}

static void bandwidth() {
    WorkBandwidth bw{};
    uint64_t ns = 1000000, ticks = 1, jobs = 1;
    auto work = [&](unsigned ms, unsigned gpuTicks, unsigned mv = 4100, int temp = 410) {
        ns += ms * 1000000ull;
        ticks += gpuTicks;
        ++jobs;
        return bw.demand(Vote::Render, mv, temp, ns, ns, jobs, ticks);
    };
    assert(!work(8, 38400));
    assert(!work(8, 38400));
    assert(!bw.demand(Vote::Render, 4100, 410, ns+1, ns, jobs, ticks));
    assert(work(8, 38400));
    assert(bw.intervals == 2 && bw.qualified == 1);
    assert(bw.demand(Vote::Render, 4100, 410, ns+1, ns, jobs, ticks));
    assert(bw.qualified == 1 && bw.lastBusy == ns);
    assert(!work(32, 38400));
    assert(!work(16, 76799) && !work(16, 76800)); // just below 25%
    assert(work(16, 76800));
    assert(!work(8, 76800, 3650));
    assert(!work(8, 76800) && !work(8, 76800) && work(8, 76800));
    assert(!work(8, 76800, 4100, 550));
    assert(!work(1, 614400) && !work(1, 614400) && !work(1, 614400));
    assert(!work(8, 614401));
    assert(!work(8, 96000) && work(8, 96000));
    assert(!bw.demand(Vote::Floor, 4100, 410, ns, ns, jobs, ticks));
    assert(!bw.lastBusy && !bw.priorTicks);
    assert(!work(4, 1) && !work(4, 172800) && !work(4, 19199));
    assert(!bw.demand(Vote::Render, 4100, 410, ns, ns+1, jobs, ticks));
    assert(!work(8, 38400) && !work(8, 38400) && work(8, 38400));
    for (unsigned i=0; i<7; ++i) assert(work(8, 1));
    assert(!work(8, 1));
}

static void cadence() {
    NxRootCadence c;
    for (unsigned i=0; i<8; ++i) {
        assert(!c.inlineOnly());
        c.joined(true);
    }
    unsigned phase=1;
    for (unsigned gap : {3u,5u,7u,7u,7u}) {
        for (unsigned n=1; n<gap; ++n) assert(c.inlineOnly());
        assert(!c.inlineOnly());
        assert(((phase+gap)&1) != (phase&1));
        phase+=gap;
        c.joined(true);
    }
    for (unsigned n=1; n<7; ++n) assert(c.inlineOnly());
    assert(!c.inlineOnly());
    c.joined(false);
    assert(!c.inlineOnly());
}

int main() {
    scan();
    bandwidth();
    cadence();
    puts("PASS Frame 10 scan limits, GPU busy intervals and alternating UFS probes");
}
