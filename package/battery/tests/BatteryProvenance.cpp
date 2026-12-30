// SPDX-License-Identifier: BSD-2-Clause-Patent
// Run the board's voltage reader and capacity publication code against mocks.
#include "../Nx769jBatteryPolicy.h"
#include "../Nx769jBatteryUi.h"
#include "../../cpu/Bcl.h"
#include <cassert>
#include <map>
#include <string>

static uint64_t ticks=1000;
static unsigned reads, code=79;
static uint64_t mach_absolute_time() { return ticks; }
static void absolutetime_to_nanoseconds(uint64_t t, uint64_t *ns) { *ns=t; }
enum { READ_OK };
static int read8(int id, unsigned reg, uint8_t *v) {
    assert(id==7);
    ++reads; ++ticks;
    switch (reg) {
        case 1: *v=4; break;
        case 0x0e: *v=1; break;
        case 0x46: *v=0x80; break;
        case 8: *v=0; break;
        case 0x76: *v=uint8_t(code); break;
        default: assert(false);
    }
    return READ_OK;
}
template<class... T> static void IOLog(const char *, T...) { ticks+=1000000000; }
struct OSDictionary {
    std::map<std::string,long long> values;
    static OSDictionary *withCapacity(unsigned) { return new OSDictionary; }
    void setObject(const char *, OSDictionary *) {}
    bool getObject(const char *key) { return values.count(key); }
    void removeObject(const char *key) { values.erase(key); }
};
#define OSSafeReleaseNULL(p) do { delete (p); (p)=nullptr; } while (0)
static void dict_set_u32(OSDictionary *d,const char *key,long long value) { d->values[key]=value; }
static int nx769j_clamp_percent(int v) { return (v+50)/100; }
static constexpr int NX769J_BATT_MAX_MAH = 20000;
static long long nx769j_clamp_ll(long long v,long long lo,long long hi) {
    return v<lo ? lo : v>hi ? hi : v;
}
struct Nx769jBattery {
    OSDictionary state, registry, nested;
    OSDictionary *properties=&state;
    bool settingsChangedSinceUpdate=false;
    void omitCapacity(const char *);
    void dicts(const nx769j_battery_state *,int32_t,long long,long long,long long);
    void removeProperty(const char *k) { registry.removeObject(k); }
    void number(const char *key,long long value) { state.values[key]=registry.values[key]=value; }
    void object(const char *key,OSDictionary *d) { if (std::string(key)=="BatteryData") nested=*d; }
    void apply(const nx769j_battery_state *b);
};
static nx769j_battery_state observed, gAutoChargerState;
static unsigned gAutoReports, gAutoRejects;
static bool gAutoChargerKnown;
extern "C" void Nx769jBatteryReport(const void *p,unsigned bytes) {
    assert(p && bytes==sizeof(observed));
    observed=*static_cast<const nx769j_battery_state *>(p);
}
#include "BatteryRuntime.inc"

int main() {
    uint64_t at=0;
    fLocalAdc[1]=7;
    assert(reportLocalVoltage(1,at)==3936 && at==1000 && ticks-at>1000000000);
    const unsigned first=reads;
    fLocalBank[1].skip=1;
    assert(!reportLocalVoltage(2,at) && !at && reads==first);
    code=0x7f;
    assert(!reportLocalVoltage(3,at) && !at); // cached voltage is never a new observation
    Nx769jBattery source;
    auto &s=gAutoChargerState;
    s.percent_hundredths=2600;
    s.full_uah=4900000; s.design_uah=5000000; s.charge_uah=866000;
    source.apply(&s);
    assert(source.registry.values.at("AppleRawCurrentCapacity")==866);
    assert(source.registry.values.at("MaximumCapacityPercent")==98);
    assert(source.nested.values.at("RemainingCapacity")==866);
    gAutoChargerKnown=true;
    autoPublish(3936000);
    assert(observed.charge_uah<0 && !observed.full_uah && !observed.design_uah);
    source.apply(&observed);
    assert(source.settingsChangedSinceUpdate && source.registry.values.empty() && source.state.values.empty());
    assert(!source.nested.getObject("RemainingCapacity") && !source.nested.getObject("DesignCapacity"));
    assert(!source.nested.getObject("AppleRawMaxCapacity") && !source.nested.getObject("NominalChargeCapacity"));
    s.charge_uah=0;
    source.apply(&s);
    assert(source.registry.values.at("AppleRawCurrentCapacity")==0);
    assert(source.nested.values.at("RemainingCapacity")==0);
}
