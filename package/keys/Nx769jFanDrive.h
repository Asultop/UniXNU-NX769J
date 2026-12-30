// SPDX-License-Identifier: BSD-2-Clause-Patent
// A bounded fan test with exact restoration of the observed PM8550 and TLMM
// state. The board backend must independently force GPIO173 low on timeout.
#pragma once
#include "Nx769jFanRoute.h"
#include "../cpu/FanLpg.h"

namespace nx_fan_route {
constexpr uint32_t pinBoot = 0x801;
constexpr uint32_t pinSupply = 0x1ac0; // eGPIO, GPIO output, 8 mA, no pull
constexpr uint32_t pinHall = 0x19c3;   // eGPIO, GPIO input, 16 mA, pull-up
constexpr uint32_t sampleMicros = 500000;
constexpr uint32_t stepMicros = 100;

// IODelay can block the worker on every sample. Use the board counter for
// one short interval. The worker remains preemptible throughout the window.
template<class Read, class Relax>
inline bool hallInterval(unsigned us, uint32_t hz, Read read, Relax relax)
{
    if (us != stepMicros || hz != 19200000) return false;
    const uint64_t ticks = uint64_t(hz) * us / 1000000;
    const uint64_t start = read();
    for (unsigned i = 0; i < 65536; ++i) {
        const uint64_t now = read();
        if (now < start) return false;
        if (now - start >= ticks) return true;
        relax();
    }
    return false;
}

constexpr bool allowed(unsigned ppid, unsigned reg)
{
    if (ppid == pwmGPIO) return reg == 0x40 || reg == 0x42 || reg == 0x44 || reg == 0x45;
    if (ppid == pwmLPG) return reg >= 0x41 && reg <= 0x47;
    return false;
}

struct Pins {
    uint32_t supply, output, hall;
    bool safe() const { return supply == pinBoot && output == 0 && hall == pinBoot; }
};

struct Image {
    Peripheral gpio, lpg;
    Pins pins;
    uint8_t glitch;
    bool cold() const {
        const uint8_t *g = gpio.values, *l = lpg.values;
        return pins.safe() && gpio.compatible(pwmGPIO) && lpg.compatible(pwmLPG) &&
            gpio.id == 560 && lpg.id == 566 && g[1] == 0x13 && l[1] == 0x0b &&
            !g[2] && !g[3] && g[4] == 4 && !g[5] && g[6] == 1 && g[7] == 0x80 &&
            l[3] == 4 && !l[4] && !l[5] && !l[6] && !l[7] && !(glitch & 0x20);
    }
};

struct Tach {
    uint64_t start = 0, last = 0;
    unsigned falling = 0, rising = 0, gap = 0, points = 0;
    uint64_t previousFall = 0, lastPeriod = 0, covered = 0, skipped = 0;
    unsigned periods = 0, breaks = 0;
    bool high = false;
    bool add(uint64_t us, bool value) {
        if (!points) start = us;
        else {
            if (us <= last) return false;
            const uint64_t delta = us - last;
            if (delta > gap) gap = delta > UINT32_MAX ? UINT32_MAX : unsigned(delta);
            // Never infer edges across a scheduling gap. The next falling
            // edge only anchors a new run. Count complete periods within it.
            if (delta >= 500) {
                previousFall = 0;
                ++breaks;
                skipped += delta;
                if (delta > 10000 || skipped > sampleMicros / 10) return false;
            } else if (high && !value) {
                ++falling;
                if (previousFall) {
                    if (us - previousFall > 10000) return false;
                    ++periods;
                    covered += us - previousFall;
                    lastPeriod = us;
                }
                previousFall = us;
            } else if (!high && value) {
                ++rising;
            }
        }
        last = us;
        high = value;
        ++points;
        return true;
    }
    bool timed() const { return last >= start && last - start >= sampleMicros; }
    bool valid() const {
        // Three falling edges per revolution. Use the raw board speed
        // floor (4000 RPM) and require at least 80% measured time.
        return timed() && last-start <= sampleMicros + 10000 && points > 1000 &&
               gap <= 10000 && skipped <= sampleMicros / 10 && covered >= sampleMicros * 4 / 5 &&
               covered <= last-start && lastPeriod && last-lastPeriod <= 10000 &&
               periods <= rising && periods < falling &&
               falling <= rising+breaks+1 && rising <= falling+breaks+1 &&
               periods * 20000000ULL >= covered * 4000 && periods * 20000000ULL < covered * 30000;
    }
    unsigned rpm() const {
        return valid() ? unsigned((periods * 20000000ULL) / covered) : 0;
    }
};

enum class Step : unsigned { Refused, Pins, Supply, GPIO, PWM, Settle, Measure, Restore, Complete };
enum class Failure : unsigned { None, Supervision, Pin, Sample, Clock, Limit, Rate };

template<class Bus> class Pulse {
    Bus &b;
    bool dirtyGPIO = false, dirtyLPG = false;
    bool set(unsigned ppid, unsigned reg, uint8_t value) {
        return b.live() && allowed(ppid, reg) && b.put(ppid, reg, value);
    }
    bool restore() {
        // Cut the independent enable even if the PMIC stops answering.
        bool ok = b.off();
        if (dirtyLPG) {
            ok = b.put(pwmLPG, 0x46, 0) && ok;
            ok = b.put(pwmLPG, 0x45, origin.lpg.values[6]) && ok;
            ok = b.put(pwmLPG, 0x44, origin.lpg.values[5]) && ok;
            ok = b.put(pwmLPG, 0x47, 1) && ok;
            ok = b.put(pwmLPG, 0x42, origin.lpg.values[4]) && ok;
            ok = b.put(pwmLPG, 0x41, origin.lpg.values[3]) && ok;
            ok = b.put(pwmLPG, 0x43, origin.glitch) && ok;
        }
        if (dirtyGPIO) {
            ok = b.put(pwmGPIO, 0x40, origin.gpio.values[2]) && ok;
            ok = b.put(pwmGPIO, 0x44, origin.gpio.values[5]) && ok;
            ok = b.put(pwmGPIO, 0x45, origin.gpio.values[6]) && ok;
            ok = b.put(pwmGPIO, 0x42, origin.gpio.values[4]) && ok;
        }
        ok = b.restorePins(origin.pins) && ok;
        b.disarm();
        Image after{};
        return b.capture(after) && after.cold() && after.glitch == origin.glitch && ok;
    }
    bool apply(unsigned level) {
        nx769j_fan::Pwm request{};
        nx769j_fan::lpg::Registers regs{};
        if (level < 1 || level > 5 || !nx769j_fan::plan(true, level, request) ||
            !nx769j_fan::lpg::encode({nx769j_fan::lpg::PwmOnly,6,19200000,3,2},request,regs)) return false;
        step = Step::Pins;
        if (!b.live() || !b.configurePins()) return false;
        step = Step::Supply;
        if (!b.live() || !b.on() || !b.waitMs(100)) return false;
        step = Step::GPIO;
        dirtyGPIO = true;
        // PM8550 LV GPIO9 selects inverted func1 with output-high idle.
        if (!set(pwmGPIO,0x42,5) || !set(pwmGPIO,0x44,0x82) ||
            !set(pwmGPIO,0x45,3) || !set(pwmGPIO,0x40,1)) return false;
        step = Step::PWM;
        dirtyLPG = true;
        // PWM-only subtype 0xb has one enable bit. Reapply the count after
        // enabling, then sync. The strobe acknowledges without a readback.
        if (!set(pwmLPG,0x43,origin.glitch | 0x20) || !set(pwmLPG,0x41,regs.sizeClock) ||
            !set(pwmLPG,0x42,regs.frequency) || !set(pwmLPG,0x45,regs.high) ||
            !set(pwmLPG,0x44,regs.low) || !set(pwmLPG,0x46,0x80) ||
            !set(pwmLPG,0x45,regs.high) || !set(pwmLPG,0x44,regs.low) ||
            !set(pwmLPG,0x47,1) || !set(pwmLPG,0x43,origin.glitch)) return false;
        step = Step::Settle;
        if (!b.waitMs(500)) return false;
        return measure();
    }
    bool measure() {
        step = Step::Measure;
        edges = {};
        failure = Failure::None;
        for (unsigned i=0; i<5500; ++i) {
            if (!(i % 40) && !b.live()) { failure = Failure::Supervision; return false; }
            bool high = false;
            if (!b.readHall(high)) { failure = Failure::Pin; return false; }
            if (!edges.add(b.nowUs(), high)) { failure = Failure::Sample; return false; }
            if (edges.timed()) {
                if (!edges.valid()) { failure = Failure::Rate; return false; }
                if (!b.live()) { failure = Failure::Supervision; return false; }
                return true;
            }
            if (!b.delayUs(stepMicros)) { failure = Failure::Clock; return false; }
        }
        failure = Failure::Limit;
        return false;
    }
public:
    explicit Pulse(Bus &bus) : b(bus) {}
    Step step = Step::Refused;
    Failure failure = Failure::None;
    Image origin{};
    Tach edges{};
    bool attempted = false, restored = false, measured = false;
    bool running = false;
    void reset() {
        if (running || (attempted && !restored)) return;
        dirtyGPIO = dirtyLPG = measured = attempted = restored = false;
        step = Step::Refused;
        failure = Failure::None;
        edges = {};
        origin = {};
    }
    bool stop() {
        if (!running) return restored;
        running = false;
        restored = restore();
        if (!restored) step = Step::Restore;
        else if (measured) step = Step::Complete;
        return restored;
    }
    bool start(unsigned level) {
        if (attempted) return false;
        attempted = true;
        if (level < 1 || level > 5 || !b.live() || !b.capture(origin) ||
            !origin.cold() || !b.arm()) return false;
        running = true;
        measured = apply(level);
        if (!measured) {
            stop();
            return false;
        }
        return true;
    }
    bool inspect() {
        if (!running) return false;
        measured = measure();
        if (measured) return true;
        stop();
        return false;
    }
    bool run(unsigned level) {
        return start(level) && stop();
    }
};
}
