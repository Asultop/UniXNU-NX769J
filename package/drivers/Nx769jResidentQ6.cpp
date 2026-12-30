// SPDX-License-Identifier: BSD-2-Clause-Patent
// One supervised AP endpoint on the resident 24A446 profile.
#include <IOKit/IOLib.h>
#include <kern/clock.h>
#include <kern/thread_call.h>
#include <mach/mach_time.h>
#include <mach/vm_prot.h>
#include "../battery/adsp/Drv2.h"
#include "../battery/transport/SmemArbiter.h"
#include "Nx769jQ6Session.h"
#include "Nx769jSupervisedData.h"
#ifdef NX769J_TCS_CONTROL
#include "Nx769jTouchReadback.h"
#endif
#ifdef NX769J_LPASS_CONTROL
#include "Nx769jLpassOwner.h"
#endif
extern "C" {
#include "../usb/Nx769jObserverUsb.h"
vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);
void nx769j_q6_offer(void);
void nx769j_q6_observe(unsigned mv, bool coherent, uint64_t sampledMs);
unsigned nx769j_pmic_rail_sense(void);
extern struct nx_resident_page nx769j_resident_page;
extern unsigned processor_count;
extern uint32_t processor_avail_count;
extern volatile uint32_t armcpu_boot_mpidr, armcpu_smp_requested, armcpu_smp_conduit, armcpu_gic_ready;
extern volatile uint32_t armcpu_smp_step[8], armcpu_smp_fail[8], armcpu_smp_mpidr[8];
extern volatile uint32_t armcpu_smp_seen_mpidr[8], armcpu_core_timer[8];
extern volatile int32_t armcpu_smp_psci_rc[8];
}

namespace nx769j_smem { unsigned localOwner; }

namespace {
using namespace nx769j_power;
static unsigned offered, started;
static nx_q6::Supply supply;
static thread_call_t work;
static nx_q6::Cpu0Sample priorCpu, currentCpu;

static void sampleCpu0(nx_q6::Cpu0Sample &sample)
{
    nx_resident_smp::Snapshot s{};
    s.count=processor_count;
    s.available=__atomic_load_n(&processor_avail_count,__ATOMIC_ACQUIRE);
    s.boot=armcpu_boot_mpidr;
    for (unsigned i=0; i<nx_resident_smp::cores; ++i) {
        s.step[i]=armcpu_smp_step[i];
        s.fail[i]=armcpu_smp_fail[i];
        s.target[i]=armcpu_smp_mpidr[i];
        s.seen[i]=armcpu_smp_seen_mpidr[i];
        s.psci[i]=armcpu_smp_psci_rc[i];
    }
    s.timer[0]=armcpu_core_timer[0];
    sample.record(s,nx769j_resident_page,
        armcpu_smp_requested==1 && armcpu_smp_conduit==1 && armcpu_gic_ready==1);
}

static uint64_t milliseconds()
{
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000000;
}

struct BoardBus {
    volatile uint32_t *ram = nullptr, *sender = nullptr, *mutex = nullptr;
    uint32_t connection = 0;
    uint64_t deadline = 0;
    bool notified = false;

    // These four mappings have kernel lifetime. No RPMh register or DSP
    // code window is mapped here. Only the board-defined ranges are allowed.
    static volatile uint32_t *map(uint32_t base, uint32_t size) {
        return reinterpret_cast<volatile uint32_t *>(
            ml_io_map_with_prot(base, size, VM_PROT_READ | VM_PROT_WRITE));
    }
    static bool observer(nx_observer_usb_status &s) {
        const unsigned expected = NX_OBSERVER_USB_LIVE | NX_OBSERVER_USB_CONFIGURED |
            NX_OBSERVER_USB_DTR | NX_OBSERVER_USB_XNU_WD | NX_OBSERVER_USB_EDL;
        return nx769j_cdc_observer_status(&s) && s.state == expected && !s.error &&
            s.kernel_heartbeat && s.kernel_heartbeat != UINT32_MAX &&
            !s.thermal_flags && s.peak_dC > 0 && s.peak_dC < 650;
    }
    bool live() const {
        nx_observer_usb_status status{};
        return supply.ready(milliseconds()) && observer(status) &&
            status.rx_generation == connection && appsDrv2.owned(Drv2::ResidentQ6) &&
            supply.ready(milliseconds());
    }
    uint32_t read(unsigned offset) const {
        if (!ram || (offset & 3) || offset > Aoss::Size - 4) return UINT32_MAX;
        uint32_t value = ram[offset / 4];
        __asm__ volatile("dmb oshld" ::: "memory");
        return value;
    }
    bool mapSender() const { return sender && live(); }
    bool mapMutex() const { return mutex && live(); }
    bool open() const {
        Aoss desc{};
        return sender && ram && desc.inspect([this](unsigned off) {return read(off);}) == Aoss::Open &&
               AopLink::idle(desc);
    }
    template<class Ready>
    bool openChannel(Ready ready) {
        if (!ram || !live() || !ready()) return false;
        ram[AopLink::Channel / 4] = Aoss::Up;
        __asm__ volatile("dsb sy" ::: "memory");
        return true;
    }
private:
    template<uint32_t Word>
    void send() {
        static_assert(Word == AopLink::AopQmp || Word == 0x30002u);
        __asm__ volatile("dsb sy" ::: "memory");
        sender[AopLink::Send / 4] = Word;
        __asm__ volatile("dsb sy" ::: "memory");
    }
public:
    void ring(uint32_t word) {
        if (word != 0x30002u || !sender || !live()) return;
        send<0x30002u>();
        notified = true;
    }
    template<class Ready>
    bool kick(Ready ready) {
        clock_interval_to_deadline(100, kMillisecondScale, &deadline);
        if (!sender || !live() || !ready()) return false;
        send<AopLink::AopQmp>();
        return true;
    }
    bool wait(unsigned step) const {
        if (!live() || mach_absolute_time() >= deadline) return false;
        if (step < 16) IODelay(10);
        else IOSleep(1);
        return mach_absolute_time() < deadline;
    }
    bool enter() const { return nx769j_smem::enter(nx769j_smem::Survey); }
    void leave() const { nx769j_smem::leave(); }
    uint32_t lockRead() const {
        uint32_t v = *mutex;
        __asm__ volatile("dmb osh" ::: "memory");
        return v;
    }
    void lockWrite(uint32_t value) const {
        __asm__ volatile("dsb sy" ::: "memory");
        *mutex = value;
        __asm__ volatile("dsb sy" ::: "memory");
    }
    uint64_t nowMs() const { return milliseconds(); }
    void sleepMs(unsigned ms) const { IOSleep(ms); }
};
static BoardBus bus;
static nx_q6::Session<BoardBus> owner(bus, appsDrv2);

#ifdef NX769J_TCS_CONTROL
// Borrow the existing single AP reservation. Only the control adapter
// programs TCS0. Retain the full state on a timeout or ownership loss.
struct ControlPort {
    volatile uint32_t *regs = nullptr;
    bool owned() const { return appsDrv2.owned(Drv2::ResidentQ6); }
    uint64_t observationStamp() const { return owner.observationStamp(); }
    unsigned touchAddress() const { return appsDrv2.touchAddress; }
    bool live() const { return regs && bus.live(); }
    uint32_t read(unsigned at) const {
        if (!regs || (at & 3) || at >= AppsRsc::Size || !owned()) return UINT32_MAX;
        uint32_t value = regs[at/4];
        __asm__ volatile("dmb oshld" ::: "memory");
        return value;
    }
    void write(unsigned at, uint32_t value) const {
        if (!regs || (at & 3) || at >= AppsRsc::Size || !owned()) return;
        regs[at/4] = value;
        __asm__ volatile("dsb sy" ::: "memory");
    }
    void delay(unsigned us) const { IODelay(us); }
};
static ControlPort controlPort;
static nx_touch_readback::Control<ControlPort> control(controlPort);
#ifdef NX769J_LPASS_CONTROL
static nx_lpass::Owner<ControlPort,decltype(control)> lpass(controlPort,control);
#endif
#endif

static void prepare(thread_call_param_t, thread_call_param_t)
{
    nx_observer_usb_status usb{};
    if (__atomic_exchange_n(&started, 1u, __ATOMIC_ACQ_REL)) return;
    if (!__atomic_load_n(&offered, __ATOMIC_ACQUIRE) || !BoardBus::observer(usb) ||
        !nx769j_supervised_data()) {
        IOLog("NX769J Q6 skipped link=%x thermal=%x peak=%d\n", usb.state, usb.thermal_flags, usb.peak_dC);
        return;
    }
    bus.connection = usb.rx_generation;
    // Acquire mappings before the AP reservation and before disabling preemption.
    bus.ram = BoardBus::map(Aoss::Base, Aoss::Size);
    bus.sender = BoardBus::map(AopLink::Ipcc, 4096);
    bus.mutex = BoardBus::map(nx769j_smem::Mutex::Address, 4096);
    auto *smem = BoardBus::map(SmemBase, SmemSize);
#ifdef NX769J_TCS_CONTROL
    controlPort.regs = BoardBus::map(AppsRsc::Base, AppsRsc::Size);
#ifdef NX769J_VOTE_SNAPSHOT
    const auto *cmd = reinterpret_cast<const volatile uint32_t *>(
        ml_io_map_with_prot(CmdDbBase, CmdDbSize, VM_PROT_READ));
#endif
#endif
    if (!bus.ram || !bus.sender || !bus.mutex || !smem) {
        IOLog("NX769J Q6 skipped mappings\n");
        return;
    }
    // The known Goodix vote proves its transaction retired on this boot.
    // It grants no previous DSP voltage or shared bandwidth value.
    const uint64_t gen = mach_absolute_time();
    const auto result = owner.prepare(gen, smem);
    if (result == nx_q6::Status::Busy) {
        IOLog("NX769J Q6 skipped AP reservation\n");
        return;
    }
    bool held = false;
    if (result == nx_q6::Status::Prepared && owner.verify()) {
#ifdef NX769J_TCS_CONTROL
        const unsigned sense = nx769j_pmic_rail_sense();
        const auto rc = control.run(sense == 0x7ff && owner.verify());
        held = control.held();
        const auto &v = control.check;
        IOLog("NX769J TCS0 l14b rc=%u issued=%u done=%u match=%x held=%u writes_data=0\n",
            unsigned(rc),control.issued,v.completed,v.matches,unsigned(held));
        IOLog("NX769J TCS0 early=%x,%x,%x final=%x,%x,%x samples=%u\n",
            control.early[0],control.early[1],control.early[2],v.raw[0],v.raw[1],v.raw[2],control.observed);
#ifdef NX769J_VOTE_SNAPSHOT
        const auto survey = rc == AdspRailResult::Ok && !held && cmd && owner.verify() ?
            control.capture(cmd) : AdspRailResult::Invalid;
        held = control.held();
        IOLog("NX769J VOTES rc=%u issued=%u observed=%u held=%u writes_data=0\n",
              unsigned(survey),control.issued,control.observed,unsigned(held));
        nx_touch_readback::AmcFloor::Summary floor{};
        const bool observed = survey==AdspRailResult::Ok && control.amcFloor(gen,floor);
        const auto &mc = floor.bcm[AdspBandwidth::MC0];
        const auto &sh = floor.bcm[AdspBandwidth::SH0];
        IOLog("NX769J AMC observed=%u active=%x mc0=%u,%u sh0=%u,%u acv=%x wcn_zero=%x votes_owned=0\n",
            unsigned(observed),floor.active,unsigned(mc.x),unsigned(mc.y),unsigned(sh.x),unsigned(sh.y),
            unsigned(floor.bcm[AdspBandwidth::ACV].y),floor.wcnZeroPairs);
        if (!held && control.observed == 3 + 2 * nx_touch_readback::Survey::count) {
            const auto &r = control.values();
            for (unsigned i=0;i<nx_touch_readback::Survey::count;++i) {
                IOLog("NX769J VOTES i=%u addr=%x raw=%x,%x irq=%x,%x\n",
                    i,r.address[i],r.first[i],r.second[i],control.early[3+i],
                    control.early[3+nx_touch_readback::Survey::count+i]);
            }
        }
#ifdef NX769J_LPASS_CONTROL
        const auto trial = survey==AdspRailResult::Ok && !held && owner.verify() ?
            lpass.run() : nx_lpass::Result::Skipped;
        held = held || lpass.held();
        IOLog("NX769J LPASS control=%u issued=%u active=%x after=%x transport=%u held=%u shared=0\n",
            unsigned(trial),lpass.issued,lpass.active,lpass.after,unsigned(lpass.status),unsigned(held));
#endif
#endif
#else
        nx769j_pmic_rail_sense();
#endif
    }
    const auto closed = owner.close(gen, held);
    const bool verified = closed == nx_q6::Close::Verified;
    const bool released = verified || closed == nx_q6::Close::Unverified;
    const auto &q6 = owner.endpoint();
    IOLog("NX769J Q6 qmp=%u before=%x,%x after=%x,%x kicks=%u polls=%u\n",
        unsigned(owner.result), owner.link.first.channel, owner.link.first.ack,
        owner.link.last.channel, owner.link.last.ack, owner.link.kicks, owner.link.polls);
    IOLog("NX769J Q6 close=%u aoss=%u channel=%x ack=%x pending=%u peer=%u observed=%u\n",
        unsigned(closed), unsigned(owner.finalState), owner.finalMail.channel, owner.finalMail.ack,
        owner.finalMail.pending, owner.finalMail.peerPending, unsigned(owner.finalObserved));
    IOLog("NX769J Q6 stage=%u prepare=%u check=%u mutex=%x,%x,%x bell=%u verified=%u release=%u submitted=0\n",
        unsigned(result), unsigned(owner.prepared), unsigned(owner.checked), q6.before, q6.claim, q6.after,
        unsigned(bus.notified), unsigned(verified), unsigned(released));
    IOLog("NX769J Q6 physical_cpu=0 slot=0 target=%x seen=%x boot=%x step=%u psci=%d fail=%u ready=%x resident=%u timer=%u,%u progressed=%u\n",
        currentCpu.target,currentCpu.seen,currentCpu.boot,currentCpu.step,currentCpu.psci,currentCpu.fail,
        currentCpu.ready,unsigned(currentCpu.resident),priorCpu.timer,currentCpu.timer,
        unsigned(currentCpu.progressed(priorCpu)));
}
}

extern "C" void nx769j_q6_offer(void)
{
    __atomic_store_n(&offered, 1u, __ATOMIC_RELEASE);
}

nx769j_power::AdspSupplyProvider nx_q6::bindSupply(nx769j_power::AdspSupplyReader &reader,
                                                  const nx769j_power::AdspOwnership &grant)
{
    return reader.bind(supply.observations,grant,milliseconds);
}

extern "C" void nx769j_q6_observe(unsigned mv, bool coherent, uint64_t sampledMs)
{
    // Called only by the single key monitor. Sleep and hardware publication
    // run on a separate thread call, never in a thermal or key callback.
    const bool ready=supply.observe(mv,coherent,sampledMs,milliseconds());
    if (__atomic_load_n(&started, __ATOMIC_ACQUIRE)) return;
    // The single key monitor publishes the two snapshots before scheduling
    // the worker. Later supply updates never replace these observations.
    if (!ready) {
        if (!supply.consumed && supply.good==7) sampleCpu0(priorCpu);
        return;
    }
    sampleCpu0(currentCpu);
    work = thread_call_allocate_with_options(prepare, nullptr, THREAD_CALL_PRIORITY_USER,
                                            THREAD_CALL_OPTIONS_ONCE);
    if (work) thread_call_enter(work);
}
