// SPDX-License-Identifier: BSD-2-Clause-Patent
// Read the board handoff before starting any DSP, GLINK or radio owner.
// Only stable metadata is reported. No FIFO data or PCIe registers are read.
#include <IOKit/IODeviceMemory.h>
#include <IOKit/IOLib.h>
#include "../battery/transport/Smp2pLayout.h"
#include "../battery/adsp/ProxyPower.h"
#include "../WifiRadio.h"

#if defined(NX769J_RESIDENT_ADSP) && NX769J_RESIDENT_ADSP
#include "../battery/transport/Smp2pBoot.h"
#include "../battery/adsp/AdspBandwidth.h"
#include "../battery/adsp/AdspScm.h"
#include "../battery/adsp/AopLink.h"
extern "C" bool nx769j_resident_adsp_prepare(void);
#if defined(NX769J_Q6_PREPARE) && NX769J_Q6_PREPARE
extern "C" void nx769j_q6_offer(void);
#endif
#endif

namespace {
template<class Visit>
bool mapped(uint64_t address, unsigned length, Visit visit)
{
    auto *memory = IODeviceMemory::withRange(address, length);
    auto *mapping = memory ? memory->map(kIOMapAnywhere | kIOMapReadOnly | kIOMapInhibitCache) : nullptr;
    bool ok = mapping && mapping->getVirtualAddress() && mapping->getLength() >= length;
    if (ok) visit(reinterpret_cast<const volatile uint32_t *>(mapping->getVirtualAddress()));
    if (mapping) mapping->release();
    if (memory) memory->release();
    return ok;
}

static uint32_t get(const volatile uint32_t *base, unsigned offset)
{
    uint32_t word = base[offset / 4];
    __asm__ volatile("dmb oshld" ::: "memory");
    return word;
}

#if defined(NX769J_RESIDENT_ADSP) && NX769J_RESIDENT_ADSP
// Read-only part of the existing board launch contract. A completed
// inspection cannot grant ownership of inherited votes or DSP RAM.
struct ReadOnlyLink {};

static void inspectCold()
{
    using namespace nx769j_power;
    bool bcm = false, empty = false, qmp = false, q6 = false;
    unsigned matched = 0;
    mapped(CmdDbBase, CmdDbSize, [&](const volatile uint32_t *words) {
        CmdDb db{words,0};
        AdspBandwidth paths{};
        bcm = paths.identify(db);
        matched = paths.matched;
    });
    AppsRsc rsc{};
    mapped(AppsRsc::Base, AppsRsc::Size, [&](const volatile uint32_t *words) {
        empty = rsc.inspect([&](unsigned off) {return get(words, off);}) &&
            rsc.id == 0x30200 && rsc.idle == 7 && !rsc.pending;
    });
    Aoss mail{};
    auto status = Aoss::Invalid;
    mapped(Aoss::Base, Aoss::Size, [&](const volatile uint32_t *words) {
        status = mail.inspect([&](unsigned off) {return get(words, off);});
        qmp = AopLink::idle(mail);
    });
    mapped(SmemBase, SmemSize, [&](const volatile uint32_t *ram) {
        q6 = Smp2pBoot<ReadOnlyLink>::coldLayout(ram);
    });
    IOLog("NX769J ADSP passive bcm=%u matched=%u rsc=%x idle=%x pending=%x empty=%u\n",
        unsigned(bcm), matched, rsc.id, rsc.idle, rsc.pending, unsigned(empty));
    IOLog("NX769J ADSP passive aoss=%u idle=%u up=%x channel=%x ack=%x pending=%u peer=%u cold_layout=%u\n",
        unsigned(status), unsigned(qmp), mail.up, mail.channel, mail.ack, mail.pending, mail.peerPending, unsigned(q6));
    // The only SCM operations here query advertised PAS support. No INIT,
    // SETUP, AUTH, shutdown, TCS write, SMEM publication or channel change.
    AdspScm scm{};
    const bool check = q6 && bcm && empty && qmp && (status == Aoss::Open || status == Aoss::Closed);
    const bool pas = check && AdspPas::supported(scm);
    IOLog("NX769J ADSP passive pas_checked=%u supported=%u votes_owned=0 submitted=0\n",
        unsigned(check), unsigned(pas));
#if defined(NX769J_Q6_PREPARE) && NX769J_Q6_PREPARE
    if (pas && status == Aoss::Closed && mail.channel == AopLink::Down && mail.ack == AopLink::Down)
        nx769j_q6_offer();
#endif
}
#endif

static void smem(const volatile uint32_t *base)
{
    using namespace nx769j_power;
    SmemWindow window{base, SmemSize};
    Survey audio{};
    auto reader = window.reader();
    int result = audio.scan(reader);
    Smp2pLayout layout{};
    auto view = window.reader();
    const bool unique = !result && layout.scan(view) &&
        layout.part.offset == audio.part.offset && layout.part.size == audio.part.size &&
        layout.part.uncached == audio.part.uncached && layout.part.cached == audio.part.cached;
    IOLog("NX769J PEER adsp rc=%d seen=%x valid=%x slave=%x cold=%u fifo=%u unique=%u offset=%x used=%x\n",
        result, audio.present, audio.valid, audio.slave, unsigned(audio.coldTx(false)),
        unsigned(audio.fifoLayout()), unsigned(unique), audio.part.offset, audio.part.uncached);
    // The modem has an independent host pair and a different SMP2P input.
    // Inspect item headers only. Existing rings never confer AP ownership.
    auto modem = window.reader();
    HoujiSmemPart part{};
    int rc = houji_smem_partition_ro(&modem, 0, 1, &part);
    unsigned present = 0;
    constexpr uint16_t ids[] = {435, 478, 479, 480};
    for (unsigned i = 0; !rc && i < 4; ++i) {
        uint32_t off = 0, length = 0;
        int status = houji_smem_item_ro(&modem, &part, ids[i], &off, &length);
        if (!status) present |= 1u << i;
        else if (status != HoujiSmemMissing) rc = status;
    }
    if (!rc) rc = houji_smem_same_header(&modem, &part);
    IOLog("NX769J PEER mpss rc=%d seen=%x offset=%x used=%x\n", rc,
        rc ? 0 : present, part.offset, part.uncached);
}

static void resources(const volatile uint32_t *base)
{
    using namespace nx769j_power;
    CmdDb db{base, 0};
    Resource cx{}, mx{}, xo{};
    ProxyPlan plan{};
    bool resolved = db.find("lcx.lvl\0", 3, cx) && db.find("lmx.lvl\0", 3, mx) &&
                    db.find("xo.lvl\0\0", 3, xo) && plan.resolve(cx, mx, xo);
    uint32_t addresses[8]{};
    unsigned found = 0;
    static_assert(sizeof(nx_radio::supplies) / sizeof(nx_radio::supplies[0]) == 8);
    for (unsigned i = 0; i < 8; ++i) {
        Resource rail{};
        if (!db.find(nx_radio::supplies[i].key, 4, rail) || (rail.address & 15)) continue;
        bool duplicate = false;
        for (unsigned j = 0; j < i; ++j) {
            if (addresses[j] == rail.address) {
                duplicate = true;
                found &= ~(1u << j);
            }
        }
        addresses[i] = rail.address;
        if (!duplicate) found |= 1u << i;
    }
    IOLog("NX769J PEER cmd-db arc=%u cx=%x mx=%x xo=%x wcn=%x reads=%u\n",
        unsigned(resolved), cx.address, mx.address, xo.address, found, db.reads);
}

static void radios()
{
    using namespace nx_radio;
    nx_wifi::Report wifi{};
    Clocks clocks{};
    Pins pins{};
    auto w = nx_wifi::Status::Map, bt = w, p = w;
    mapped(nx_wifi::Base, nx_wifi::Size, [&](const volatile uint32_t *base) {
        w = nx_wifi::inspect([&](unsigned off) {return get(base, off);}, wifi);
    });
    mapped(Gcc, Length, [&](const volatile uint32_t *base) {
        bt = inspectClocks([&](unsigned off) {return get(base, off);}, clocks);
    });
    mapped(PinsBase + RadioFirst * PinStride, RadioSize, [&](const volatile uint32_t *radio) {
        mapped(PinsBase + PcieFirst * PinStride, PcieSize, [&](const volatile uint32_t *pcie) {
            p = inspectPins([&](unsigned pin, unsigned off) {
                bool link = pin >= PcieFirst;
                unsigned start = link ? PcieFirst : RadioFirst;
                if (pin < start || pin > (link ? 96u : 19u) || (off != 0 && off != 4)) return UINT32_MAX;
                return get(link ? pcie : radio, (pin - start) * PinStride + off);
            }, pins);
        });
    });
    IOLog("NX769J PEER wlan=%u core=%x phy=%x off=%x bt=%u se=%x gates=%x pin=%u mux=%x oe=%x in=%x latch=%x\n",
        unsigned(w), wifi.core, wifi.phy, wifi.off, unsigned(bt), clocks.se, clocks.off,
        unsigned(p), pins.mux, pins.oe, pins.input, pins.latch);
}
}

extern "C" void nx769j_resident_peers(void);
extern "C" void nx769j_resident_peers(void)
{
    using namespace nx769j_power;
    bool link = mapped(SmemBase, SmemSize, smem);
    bool db = mapped(CmdDbBase, CmdDbSize, resources);
    IOLog("NX769J PEER smem=%u cmd=%u writes=0\n", unsigned(link), unsigned(db));
    radios();
#if defined(NX769J_RESIDENT_ADSP) && NX769J_RESIDENT_ADSP
    if (link && db && nx769j_resident_adsp_prepare()) inspectCold();
#endif
}
