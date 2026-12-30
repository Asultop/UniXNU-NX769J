// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <IOKit/IOLib.h>
#include <mach/vm_prot.h>
#include "Survey.h"
#include <pexpert/pexpert.h>
#include "ProxyBus.h"
#include "../transport/Smp2pBoot.h"
#include "../transport/SmemArbiter.h"
#include "../transport/GlinkAdapter.h"
#include "../transport/PilService.h"
#include "../../../firmware/charger/Nx769jChargerMailbox.h"
#include "../Nx769jBatteryTransport.h"
#include <kern/cpu_data.h>
#include <mach/mach_time.h>
#include <kern/clock.h>

extern "C" vm_offset_t ml_io_map_with_prot(vm_offset_t, vm_size_t, vm_prot_t);
extern "C" void nx769j_adsp_survey(void);
extern "C" void Nx769jBatteryBoot(void);
// Same declaration as MACH_KERNEL_PRIVATE mach/arm/vm_param.h. The
// driver compile record does not expose the private pmap declarations.
extern "C" unsigned long gPhysBase, gPhysSize;

namespace {
using namespace nx769j_power;
BootGrant grant{};
volatile uint32_t *base;
const volatile uint32_t *commandDb;
Resource cx{}, mx{}, xo{};
unsigned pairVerified;
struct AopBus {
    volatile uint32_t *ram, *ipcc, *mutex;
    uint64_t deadline;
    bool writable, masterNotified;
    uint32_t read(unsigned off) const {
        const uint32_t v = ram[off / 4];
        __asm__ volatile("dmb oshld" ::: "memory");
        return v;
    }
    bool mapSender(bool write = true) {
        writable = write;
        ipcc = reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(
            AopLink::Ipcc, 0x1000, write ? VM_PROT_READ | VM_PROT_WRITE : VM_PROT_READ));
        if (!ipcc) writable = false;
        return ipcc != nullptr;
    }
    void openChannel() {
        if (!writable || !ram) return;
        ram[AopLink::Channel / 4] = Aoss::Up;
        __asm__ volatile("dsb sy" ::: "memory");
    }
    bool ring(uint32_t message) {
        if (!writable || !ipcc ||
            (message != AopLink::AopQmp && message != 0x30000u && message != 0x30002u)) return false;
        __asm__ volatile("dsb sy" ::: "memory");
        ipcc[AopLink::Send / 4] = message;
        __asm__ volatile("dsb sy" ::: "memory");
        if (message == 0x30002u) masterNotified = true;
        return true;
    }
    void kick() {
        if (!writable || !ram || !ipcc) return;
        clock_interval_to_deadline(100, kMillisecondScale, &deadline);
        ring(AopLink::AopQmp);
    }
    void writeBox(unsigned offset, uint32_t value) {
        if (!writable || !ram || (offset & 3) || offset > Aoss::Size - sizeof(uint32_t)) return;
        ram[offset / 4] = value;
        __asm__ volatile("dsb sy" ::: "memory");
    }
    void messageKick() { kick(); }
    bool open() const {
        Aoss current = {};
        return ram && ipcc && current.inspect([this](unsigned at) { return read(at); }) == Aoss::Open &&
               AopLink::idle(current);
    }
    bool mapMutex() {
        mutex = reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(
            Smp2pBoot<AopBus>::Address, 0x1000, VM_PROT_READ | VM_PROT_WRITE));
        return mutex != nullptr;
    }
    bool enter() const { return nx769j_smem::enter(nx769j_smem::Survey); }
    void leave() const { nx769j_smem::leave(); }
    uint32_t lockRead() const {
        const uint32_t v = *mutex;
        __asm__ volatile("dmb osh" ::: "memory");
        return v;
    }
    void lockWrite(uint32_t v) const {
        __asm__ volatile("dsb sy" ::: "memory");
        *mutex = v;
        __asm__ volatile("dsb sy" ::: "memory");
    }
    bool wait(unsigned poll) const {
        if (mach_absolute_time() >= deadline) return false;
        if (poll < 16) IODelay(10);
        else IOSleep(1);
        return mach_absolute_time() < deadline;
    }
};
AopBus bus{};
using Q6 = Smp2pBoot<AopBus>;
// One cold publication per supervised boot. The release/acquire pair in
// BootGrant transfers this exact owner to UFS, never an inherited item.
constexpr uint64_t Generation = 1;
Q6 *binding;

/* Only the launch owner may bind the low slave baseline. Publish the
 * initialized adapter to the battery worker once and retire it on loss.
 * The worker must never read the cold survey or proxy's binding pointer. */
static GlinkAdapter batteryLink;
// DarwinBoot can populate this file-backed slot exactly once in RAM.
// A partial handoff excludes both the cold survey and the PIL service.
alignas(64) static volatile NX769J_CHARGER_MAILBOX chargerBox = {NX_CHARGE_TAG, 0, 0, 0, {}};
static unsigned pilAttempt;
static unsigned batteryActive;
static bool batteryRefresh;
static unsigned batteryPolls, batterySamples, batteryRejects;

static bool
batteryOwns(void *context, uint64_t generation)
{
    auto *owner = static_cast<Q6 *>(context);
    return owner && generation == Generation && bus.writable && bus.ipcc && bus.masterNotified &&
        owner->checkGlink(generation, !batteryLink.bound());
}

static bool
batteryDoorbell(void *, uint32_t client, uint32_t signal)
{
    // A suppressed store after cursor publication is terminal, even when
    // the sender is mapped for the read-only survey.
    return client == 3 && signal == 0 && batteryLink.bound() && bus.ring((client << 16) | signal);
}

static void
batteryReset(const char *reason)
{
    batteryLink.disconnect(Generation);
    __atomic_store_n(&batteryActive, 0u, __ATOMIC_RELEASE);
    batteryRefresh = false;
    if (reason != nullptr)
        printf("NX769J BATT adsp reset reason=%s polls=%u samples=%u rejects=%u\n",
            reason, batteryPolls, batterySamples, batteryRejects);
}

static bool
batteryTryBind()
{
    if (binding == nullptr || base == nullptr) return false;
    GlinkAdapter::Owner owner{base, SmemSize, binding, batteryOwns, batteryDoorbell};
    if (!batteryLink.bind(Generation, owner)) {
        ++batteryRejects;
        return false;
    }
    batteryRefresh = false;
    printf("NX769J BATT adsp start gen=%llu\n", (unsigned long long) Generation);
    return true;
}

extern "C" bool
nx769j_adsp_battery_sample(void *state, unsigned size, uint64_t nowMs)
{
    using namespace nx769j_power;
    auto *out = static_cast<nx769j_battery_state *>(state);
    if (out == nullptr || size != sizeof(*out)) return false;
    const unsigned active = __atomic_load_n(&batteryActive, __ATOMIC_ACQUIRE);
    if (active == 2) return nx769j_pil_service_sample(state, size, nowMs);
    if (active != 1) return false;
    if (batteryRefresh && !batteryLink.refresh(Generation)) {
        batteryReset("refresh");
        return false;
    }
    batteryRefresh = false;
    for (unsigned i = 0; i != 16; ++i) {
        Battmgr::Result event;
        const auto step = batteryLink.service({Generation, nowMs}, event);
        ++batteryPolls;
        if (event == Battmgr::Result::Done) {
            const auto *sample = batteryLink.fresh({Generation, nowMs});
            if (sample == nullptr || !batteryStateFromSample(*sample, nowMs, *out)) {
                if (!batteryLink.up()) batteryReset("sample");
                else {
                    ++batteryRejects;
                    batteryRefresh = true;
                }
                return false;
            }
            ++batterySamples;
            batteryRefresh = true;
            return true;
        }
        if (step == GlinkAdapter::Step::Reconnect || step == GlinkAdapter::Step::Corrupt ||
            step == GlinkAdapter::Step::Stale) {
            batteryReset("step");
            return false;
        }
        if (step != GlinkAdapter::Step::Progress) break;
    }
    return false;
}
static bool preStart(void *, uint64_t gen, Q6::Action action) {
    return gen == Generation && action == Q6::Action::Prepare && bus.writable && bus.ipcc &&
           __atomic_load_n(&pairVerified, __ATOMIC_ACQUIRE);
}
static uint64_t nowMs(void *) {
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000000;
}
static bool bound(unsigned step) {
    const auto rc = binding ? binding->recheck(Generation) : Q6::Result::Stale;
    if (step == 1 || step == 8 || rc != Q6::Result::Ok)
        printf("NX769J ADSP binding step=%u rc=%u gen=%u submitted=0\n",
               step, unsigned(rc), unsigned(Generation));
    return rc == Q6::Result::Ok;
}
static bool requestedProxy() {
    uint32_t opt = 0;
    return PE_parse_boot_argn("nx769j-adsp-proxy", &opt, sizeof(opt)) && opt == 1 &&
           PE_parse_boot_argn("nx769j-smp2p", &opt, sizeof(opt)) && opt == 1 &&
           PE_parse_boot_argn("nx769j-bcl", &opt, sizeof(opt)) && opt == 1;
}
static void proxyPass() {
    if (!bound(1)) {
        printf("NX769J ADSP grant changed=1\n");
        return;
    }
    static RailBus rsc{};
    static AdspRails<RailBus> rails(rsc);
    rsc.regs = reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(
        AppsRsc::Base, AppsRsc::Size, VM_PROT_READ | VM_PROT_WRITE));
    if (!rsc.regs || !bound(2)) return;
    AdspVotes prior{};
    const auto read = rails.snapshot(prior);
    printf("NX769J ADSP votes rc=%u cx=%x mx=%x xo=%x held=%u cmds=%u last=%x status=%x resp=%x\n",
           unsigned(read), prior.cx, prior.mx, prior.xo, unsigned(rails.held()), rsc.triggers,
           rsc.command, rsc.status, rsc.response);
    if (read != AdspRailResult::Ok || !bound(3)) return;
    uint32_t opt = 0;
    if (PE_parse_boot_argn("nx769j-bcm-ro", &opt, sizeof(opt)) && opt == 1) {
        CmdDb db{commandDb, 0};
        AdspBandwidth sample{};
        const auto rc = rails.bandwidth(db, sample);
        printf("NX769J ADSP bcm rc=%u match=%u complete=%u changed=%x held=%u last=%x status=%x resp=%x reads=%u\n",
               unsigned(rc), sample.matched, sample.completed, sample.changed, unsigned(rails.held()),
               rsc.command, rsc.status, rsc.response, db.reads);
        for (unsigned i = 0; i < AdspBandwidth::Count && i < sample.completed; ++i) {
            const auto &e = AdspBandwidth::entries[i];
            printf("NX769J ADSP bcm id=%u name=%s address=%x path=%u raw=%x,%x paired=%u\n", i,
                   e.name, e.address, unsigned(e.paths), sample.raw[i].first, sample.raw[i].second,
                   unsigned(i + AdspBandwidth::Count < sample.completed));
        }
        if (rc != AdspRailResult::Ok || rails.held() || !bound(4)) return;
    }
    if (!probePas() || !bound(5)) return;
    // RAM51 reported zero throughout a completed ARC raise and withdrawal.
    // Do not infer the previous votes or send load_state on this evidence.
    AdspRails<RailBus>::TouchCheck control{};
    const auto rc = rails.touchControl(control);
    printf("NX769J ADSP L14B rc=%u complete=%u raw=%x,%x,%x match=%x held=%u wait=0\n",
           unsigned(rc), control.completed, control.raw[0], control.raw[1], control.raw[2],
           control.matches, unsigned(rails.held()));
    printf("NX769J ADSP rails inhibited=arc-unverified load=0 submitted=0\n");
    if (!rails.held()) bound(8);
}
} // namespace

extern "C" bool nx769j_adsp_battery_active(void) {
    return __atomic_load_n(&batteryActive, __ATOMIC_ACQUIRE) == 2u;
}

extern "C" bool nx769j_adsp_pil_pending(void) {
    NX769J_CHARGER_PROOF proof{};
    const bool ready = NxChargerRead(&chargerBox, &proof);
    if (!ready)
        printf("NX769J BATT PIL launch unavailable state=%u vacant=%u\n",
               chargerBox.State, unsigned(NxChargerVacant(&chargerBox)));
    // A partial PIL handoff forbids another launch. Inspect only the AP/ADSP
    // metadata so audio can distinguish an absent DSP from an unopened GPR port.
    static unsigned inspected;
    if (!ready && chargerBox.State == NX_CHARGE_PREPARING &&
        !__atomic_exchange_n(&inspected, 1u, __ATOMIC_ACQ_REL)) {
        using namespace nx769j_power;
        SmemWindow smem{reinterpret_cast<const volatile uint32_t *>(
            ml_io_map_with_prot(SmemBase, SmemSize, VM_PROT_READ)), SmemSize};
        auto r = smem.reader();
        Survey audio{};
        const int rc = smem.valid() ? audio.scan(r) : HoujiSmemReadFailed;
        printf("NX769J AUDIO pil=%u smem=%d items=0x%x valid=0x%x slave=%u state=0x%x fifo=%u ro=1\n",
               chargerBox.State, rc, audio.present, audio.valid, unsigned(audio.hasSlave),
               audio.slave, unsigned(audio.fifoLayout()));
    }
    return ready;
}

extern "C" unsigned nx769j_adsp_pair_verified(const nx769j_power::FirmwarePair *pair) {
    static AdspBoot boot{};
    if (!NxChargerVacant(&chargerBox)) {
        if (__atomic_exchange_n(&pilAttempt, 1u, __ATOMIC_ACQ_REL)) return 0;
        NX769J_CHARGER_PROOF proof{};
        uint32_t mode = 0;
        const bool valid = NxChargerRead(&chargerBox, &proof) &&
            PE_parse_boot_argn("nx769j-batt", &mode, sizeof(mode)) && mode == 2 &&
            !PE_parse_boot_argn("nx769j-adsp-proxy", &mode, sizeof(mode)) &&
            pair && pair->family == 2 && boot.inspect(*pair, gPhysBase, gPhysSize);
        const bool started = valid && nx769j_pil_service_start(&proof);
        printf("NX769J BATT PIL launch valid=%u started=%u\n", unsigned(valid), unsigned(started));
        if (started) {
            __atomic_store_n(&batteryActive, 2u, __ATOMIC_RELEASE);
            Nx769jBatteryBoot();
        }
        // PIL owns the running image. No PAS submission retained our audit buffers.
        return 0;
    }
    if (!requestedProxy()) {
        __atomic_store_n(&pairVerified, 1u, __ATOMIC_RELEASE);
        return 0;
    }
    const bool valid = pair && boot.inspect(*pair, gPhysBase, gPhysSize);
    printf("NX769J ADSP grant valid=%u ram=%llx,%llx mdt64=%u,%u\n", unsigned(valid),
           (unsigned long long)gPhysBase, (unsigned long long)gPhysSize,
           unsigned(pair && pair->dtb.physical > UINT32_MAX), unsigned(pair && pair->dsp.physical > UINT32_MAX));
    if (!valid || !grant.offer()) return 0;
    __atomic_store_n(&pairVerified, 1u, __ATOMIC_RELEASE);
    uint64_t deadline;
    clock_interval_to_deadline(18000, kMillisecondScale, &deadline);
    while (grant.state() == BootGrant::Waiting && mach_absolute_time() < deadline) IOSleep(10);
    if (grant.cancel()) printf("NX769J ADSP grant expired=1\n");
    if (grant.take()) {
        // A grant racing the deadline still transfers cleanup responsibility.
        if (mach_absolute_time() < deadline) proxyPass();
        else printf("NX769J ADSP grant expired=1\n");
        // Only a PAS-authenticated begin() and a live Service grant can
        // transfer this generation. The survey-only proxy has neither.
        const bool transferred = batteryTryBind();
        if (!transferred && binding) binding->disconnect(Generation);
        binding = nullptr;
        if (transferred) __atomic_store_n(&batteryActive, 1u, __ATOMIC_RELEASE);
    }
    return 0;
}

// The SMP worker owns this state. Reuse one mapping and check for late
// remote allocations without acknowledging any IRQ or advancing a FIFO.
extern "C" void nx769j_adsp_survey(void) {
    using namespace nx769j_power;
    static unsigned samples;
    static Aoss initial;
    static bool pending;
    static Smp2p link;
    static bool master, published, coldOnly;
    if (!NxChargerVacant(&chargerBox) || samples >= 12) return;
    if (++samples == 1) {
        uint32_t opt = 0, coldArg = 0;
        coldOnly = PE_parse_boot_argn("nx769j-adsp-cold", &coldArg, sizeof(coldArg)) && coldArg == 1;
        master = !coldOnly &&
                 PE_parse_boot_argn("nx769j-smp2p", &opt, sizeof(opt)) && opt == 1 &&
                 PE_parse_boot_argn("nx769j-aop-link", &opt, sizeof(opt)) && opt == 1;
        base = reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(SmemBase, SmemSize,
            master ? VM_PROT_READ | VM_PROT_WRITE : VM_PROT_READ));
        printf("NX769J ADSP survey smem=%u cold=%u\n", unsigned(base != nullptr), unsigned(coldOnly));
    }
    if (coldOnly) {
        if (samples == 1) {
            static Q6 preflight(bus, nullptr);
            if (!bus.ram)
                bus.ram = reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(
                    Aoss::Base, Aoss::Size, VM_PROT_READ));
            const bool ipcc = bus.mapSender(false);
            const bool attached = base && bus.ram && ipcc && preflight.attach(base);
            const bool layout = attached && preflight.coldReady();
            const bool pas = layout && probePas();
            printf("NX769J ADSP cold ready=%u layout=%u pas=%u smem=%u aoss=%u ipcc=%u attach=%u\n",
                   unsigned(layout && pas), unsigned(layout), unsigned(pas), unsigned(base != nullptr),
                   unsigned(bus.ram != nullptr), unsigned(ipcc), unsigned(attached));
        }
        return;
    }
    SmemWindow window{base, SmemSize};
    auto reader = window.reader();
    Survey survey = {};
    const int rc = base ? survey.scan(reader) : HoujiSmemReadFailed;
    const auto event = survey.observe(link);
    const auto &c = survey.cursors;
    unsigned tx = (survey.valid & 12) == 12 && c.txValid(survey.sizes[3]);
    unsigned rx = (survey.valid & 20) == 20 && c.rxValid(survey.sizes[4]);
    printf("NX769J ADSP link n=%u rc=%d items=0x%x tx=%u,%u,%u rx=%u,%u,%u pending=%u slave=%u state=0x%x ready=%u restart=%u\n",
           samples, rc, survey.valid, tx, c.txTail, c.txHead, rx, c.rxTail, c.rxHead,
           rx ? c.rxBytes(survey.sizes[4]) : 0, unsigned(event.hasSlave), event.value,
           unsigned(event.ready), unsigned(event.restart));
    static bool lastLayout;
    const bool layout = survey.fifoLayout();
    if (samples == 1 || layout != lastLayout) {
        printf("NX769J ADSP fifo n=%u desc=0x%x tx=0x%x rx=0x%x layout=%u ro=1\n", samples,
               survey.offsets[Survey::Desc], survey.offsets[Survey::Tx], survey.offsets[Survey::Rx], unsigned(layout));
        lastLayout = layout;
    }
    if (samples != 1) {
        if (!pending) {
            // EPSS starts after endpoint publication. Wait for its normal
            // eight-sample clearance, then fall back to the no-raise pass.
            if (!published || grant.state() != BootGrant::Waiting) return;
            // Stop on the first discontinuity, including while waiting for
            // supply clearance. Never retry the same cold generation.
            if (!binding || !binding->canTransfer(Generation, rc, survey)) {
                if (grant.cancel()) {
                    if (binding) binding->disconnect(Generation);
                    binding = nullptr;
                    printf("NX769J ADSP grant revoked=1 n=%u rc=%d present=0x%x valid=0x%x\n",
                           samples, rc, survey.present, survey.valid);
                }
                return;
            }
            const unsigned clear = nx769j_adsp_power_ready();
            if ((clear || samples >= 4) && grant.grant())
                printf("NX769J ADSP grant accepted=1 n=%u supply=%u\n", samples, clear);
            return;
        }
        if (!__atomic_load_n(&pairVerified, __ATOMIC_ACQUIRE)) {
            if (samples == 12) printf("NX769J ADSP qmp blocked stage=0\n");
            return;
        }
        pending = false;
        if (rc || !survey.coldTx(false)) {
            printf("NX769J ADSP qmp blocked items=0x%x rc=%d\n", survey.present, rc);
            return;
        }
        // The layout scan is always read-only. Only the explicit pre-start
        // owner can append the AP item after a fresh channel handshake.
        auto edge = window.reader();
        Smp2pLayout slots = {};
        const bool unique = slots.scan(edge) && !slots.in && !slots.out &&
            slots.part.offset == survey.part.offset && slots.part.size == survey.part.size &&
            slots.part.uncached == survey.part.uncached && slots.part.cached == survey.part.cached;
        const unsigned gap = unique ? slots.part.cached - slots.part.uncached : 0;
        printf("NX769J ADSP smp2p unique=%u base=0x%x gap=%u need=%u line=%u reads=%u err=%d ro=1\n",
               unsigned(unique), slots.part.offset, gap, Smp2pLayout::Extent, slots.part.cacheline,
               edge.reads, edge.error);
        AopLink channel = {};
        const auto result = channel.connect(bus, initial);
        printf("NX769J ADSP qmp result=%u before=%x,%x after=%x,%x up=0x%x kicks=%u polls=%u pending=%u,%u\n",
               unsigned(result), channel.first.channel, channel.first.ack, channel.last.channel, channel.last.ack,
               channel.last.up, channel.kicks, channel.polls, channel.last.pending, channel.last.peerPending);
        if (!master) return;
        if (!unique || result != AopLink::Confirmed || channel.first.channel != AopLink::Down) {
            printf("NX769J ADSP master blocked qmp=%u unique=%u\n", unsigned(result), unsigned(unique));
            return;
        }
        static Q6 owner(bus, nullptr);
        if (!owner.attach(base)) return;
        bus.masterNotified = false;
        const auto rcMaster = owner.prepare(Generation, {nullptr, preStart, nowMs,
            [](void *, unsigned ms) { IOSleep(ms); }, nullptr});
        published = rcMaster == Q6::Result::Ok && owner.notified && bus.masterNotified;
        if (published) binding = &owner;
        else owner.disconnect(Generation);
        printf("NX769J ADSP master rc=%u lock=%x,%x,%x bell=%u expected=0x%x\n",
               unsigned(rcMaster), owner.before, owner.claim, owner.after, unsigned(bus.masterNotified), owner.Offset);
        return;
    }
    printf("NX769J ADSP smem rc=%d reads=%u last=0x%x items=0x%x valid=0x%x slave=%u state=0x%x\n",
           rc, reader.reads, reader.last_offset, survey.present, survey.valid, unsigned(survey.hasSlave), survey.slave);
    printf("NX769J ADSP sizes in=%u out=%u desc=%u tx=%u rx=%u\n",
           survey.sizes[0], survey.sizes[1], survey.sizes[2], survey.sizes[3], survey.sizes[4]);
    // Separate budget and result. The global table can be absent even when
    // the private AP/ADSP descriptor is present.
    auto global = window.reader(BootBattery::MaxReads);
    BootBattery battery = {};
    const int status = base ? battery.scan(global) : HoujiSmemReadFailed;
    if (status)
        printf("NX769J BAT boot rc=%d reads=%u reason=%s global=0x%x uncached=%u cached=%u last=0x%x\n",
               status, global.reads, base ? battery.reason : "map-failed", battery.globalOffset,
               battery.headers.uncached, battery.headers.cached, global.last_offset);
    else
        printf("NX769J BAT boot rc=0 reads=%u mv=%d,%d,%d soc=%d,%d,%d\n", global.reads,
               battery.mv[0], battery.mv[1], battery.mv[2], battery.soc[0], battery.soc[1], battery.soc[2]);
    auto db = reinterpret_cast<const volatile uint32_t *>(ml_io_map_with_prot(CmdDbBase, CmdDbSize, VM_PROT_READ));
    commandDb = db;
    CmdDb words = {db, 0};
    const bool ok = words.find("lcx.lvl\0", 3, cx) && words.find("lmx.lvl\0", 3, mx) &&
                    words.find("xo.lvl\0\0", 3, xo);
    printf("NX769J ADSP cmd-db ok=%u reads=%u lcx=%u lmx=%u xo=%u\n",
           unsigned(ok), words.reads, cx.count, mx.count, xo.count);

    uint32_t staging = 0;
    if (!ok || !PE_parse_boot_argn("nx769j-adsp-stage", &staging, sizeof(staging)) || staging != 1) return;
    ProxyPlan plan = {};
    const bool resolved = plan.resolve(cx, mx, xo);
    auto rsc = reinterpret_cast<const volatile uint32_t *>(ml_io_map_with_prot(AppsRsc::Base, AppsRsc::Size, VM_PROT_READ));
    AppsRsc apps = {};
    const bool known = rsc && apps.inspect([rsc](unsigned off) { return rsc[off / 4]; });
    printf("NX769J ADSP proxy ok=%u cx=%x,%u,%u mx=%x,%u,%u xo=%x rsc=%x valid=%u idle=0x%x pending=0x%x\n",
           unsigned(resolved), cx.address, plan.cxIndex, plan.cxLevel, mx.address, plan.mxIndex, plan.mxLevel,
           xo.address, apps.id, unsigned(known), apps.idle, apps.pending);
    uint32_t opt = 0;
    const bool requested = PE_parse_boot_argn("nx769j-aop-link", &opt, sizeof(opt)) && opt == 1;
    const bool enable = requested && resolved && known && apps.id == 0x30200 && !rc &&
        cx.address == 0x30030 && mx.address == 0x30040 && xo.address == 0x300d0 &&
        survey.coldTx(false);
    bus.ram = reinterpret_cast<volatile uint32_t *>(ml_io_map_with_prot(
        Aoss::Base, Aoss::Size, enable ? VM_PROT_READ | VM_PROT_WRITE : VM_PROT_READ));
    const auto state = bus.ram ? initial.inspect([](unsigned off) { return bus.read(off); }) : Aoss::Invalid;
    pending = enable && (state == Aoss::Closed || state == Aoss::Open) && AopLink::idle(initial);
    if (requested && !pending) printf("NX769J ADSP qmp blocked route=%u status=%u\n", unsigned(enable), unsigned(state));
    printf("NX769J ADSP aoss status=%u map=%u magic=%x ver=%u up=0x%x box=0x%x size=%u pending=%u peer=%x,%u,%u feat=%x ch=%x,%x\n",
           unsigned(state), unsigned(bus.ram != nullptr), initial.magic, initial.version, initial.up,
           initial.offset, initial.size, initial.pending, initial.peerOffset, initial.peerSize,
           initial.peerPending, initial.features, initial.channel, initial.ack);
}
