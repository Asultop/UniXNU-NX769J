// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline DRV0 model. Never map a physical address.
#include "../WifiCrm.h"
#include <cassert>
#include <cstdio>
#include <cstring>

using namespace nx_wifi::crm;

namespace {
constexpr unsigned perfRegs[] = {0x200, 0x240, 0x280, 0x800, 0x840};
constexpr unsigned bwRegs[] = {0x2c0, 0x340, 0x880, 0x900, 0x980};
constexpr unsigned perf(unsigned c, unsigned s, unsigned i) { return perfRegs[s] + 4*(2*c + i); }
constexpr unsigned bw(unsigned c, unsigned s, unsigned i) { return bwRegs[s] + 4*(6*c + i); }

struct Model {
    uint32_t reg[Size/4]{}, original[Size/4]{};
    uint8_t db[144 + 5 * 32]{};
    Grant grant{};
    Io io{};
    Lease lease{};
    unsigned reads = 0, writes = 0, switches = 0, level = 0, ticks = 0;
    unsigned fail = 0, failRead = 0, stall = 0;
    bool authorized = true, exclusive = true, stuckPerf = false, posted = false;
    bool poison = false, revoke = false;

    uint32_t &word(unsigned off) {
        assert(!(off & 3) && off < Size);
        return reg[off/4];
    }
    void put(unsigned off, uint32_t value, unsigned count = 4) {
        for (unsigned i = 0; i < count; ++i) db[off+i] = uint8_t(value >> (8*i));
    }
    explicit Model(unsigned ch = 0) {
        put(4, QCOM_CMD_DB_MAGIC);
        put(8, 5);
        put(12, 5*24, 2);
        put(14, 5, 2);
        const char names[][8] = {"ACV", "SN4", "SH1", "MC0", "SH0"};
        for (unsigned i = 0; i < 5; ++i) {
            unsigned entry = 144 + 24*i, aux = 144 + 120 + 8*i;
            std::memcpy(db + entry, names[i], 8);
            put(entry + 16, 0x50000 + 4*i);
            put(entry + 20, 8, 2);
            put(entry + 22, 8*i, 2);
            put(aux, 1000);
            put(aux + 4, 16, 2);
        }
        auto &b = grant.prior;
        word(0) = b.version = 0x10000;
        word(4) = b.cfg1 = 0x02120225;
        word(8) = b.cfg2 = 6u << 26;
        word(12) = b.enable = 1;
        word(Busy) = word(Update) = b.active = 1u << ch;
        for (unsigned c = 0; c < 2; ++c) {
            for (unsigned s = 0; s < 5; ++s) {
                word(bw(c,s,4)) = b.bank[c].bw[s][4] = 0x20000007u + s;
                word(perf(c,s,1)) = b.bank[c].perf[s][1] = 2;
            }
        }
        // A pre-existing X floor above the requested X. Y still needs raising.
        word(bw(ch,0,0)) = b.bank[ch].bw[0][0] = 0x20000002u | (900u << 14);
        std::memcpy(original, reg, sizeof(reg));
        grant.context = this;
        grant.owned = [](void *p) { return static_cast<Model *>(p)->exclusive; };
        grant.authenticate = [](void *p, const Baseline &prior, const uint8_t *data, size_t bytes) {
            auto &m = *static_cast<Model *>(p);
            return m.authorized && data == m.db && bytes == sizeof(m.db) &&
                   !std::memcmp(&prior, &m.grant.prior, sizeof(prior));
        };
        io = {this, [](void *p, unsigned off, uint32_t &v) {
                auto &m = *static_cast<Model *>(p);
                assert(m.exclusive);
                if (++m.reads == m.failRead) return false;
                v = off == CurrentPerf ? m.level : m.word(off);
                return true;
            }, [](void *p, unsigned off, uint32_t v) {
                return static_cast<Model *>(p)->write(off, v);
            }, [](void *p, unsigned us) {
                assert(us == 100);
                ++static_cast<Model *>(p)->ticks;
            }};
    }
    bool write(unsigned regOff, uint32_t v) {
        assert(exclusive);
        const unsigned dest = word(Busy) == 1 ? 1 : 0;
        assert(word(Update) == word(Busy));
        const bool error = ++writes == fail;
        if (regOff == Update) {
            assert(v == (1u << dest));
            if (error) return false;
            word(Update) = v;
            if (++switches != stall) {
                word(Busy) = v;
                if (!stuckPerf) level = word(perf(dest,0,0));
            }
        } else {
            bool allowed = regOff == perf(dest,0,0) || regOff == perf(dest,1,0);
            for (unsigned s = 0; s < 5; ++s)
                for (unsigned i = 0; i < 6; ++i)
                    if (i != 4 && regOff == bw(dest,s,i)) allowed = true;
            assert(allowed);
            if (!error || posted) word(regOff) = v;
            if (error && poison) word(regOff) = 0x20001234;
            if (error && revoke) exclusive = false;
        }
        return !error;
    }
    bool claim() { return lease.claim(grant, io, db, sizeof(db), 5003, 5512); }
    void clean() {
        assert(lease.release() && !lease.quarantined() && !lease.owned());
        assert(!std::memcmp(original, reg, sizeof(reg)) && level == 0);
    }
    void quarantined() {
        const auto old = writes;
        assert(lease.quarantined() && !lease.release() && !lease.owned() && !claim());
        assert(old == writes);
    }
};

struct Cold : Model {
    uint32_t sm[SmSize / 4]{};
    unsigned survey = 0, failSurvey = 0, revokeSurvey = 0;
    bool changed = false, dbStable = true;
    explicit Cold(unsigned source = 0) : Model(source) {
        grant = {};
        std::memcpy(sm, cold::program, sizeof(cold::program));
        std::memcpy(sm + 0x1000 / 4, cold::branches, sizeof(cold::branches));
        sm[0x1090 / 4] = 1;
        for (unsigned c = 0; c < 2; ++c) {
            for (unsigned s = 0; s < 5; ++s) {
                word(perf(c,s,1)) = 0;
                word(bw(c,s,4)) = 0x20000000;
                word(bw(c,s,0)) = c ? 0 : detail::Flags;
            }
        }
        std::memcpy(original, reg, sizeof(reg));
    }
    bool pinned() const { return authorized && exclusive; }
    uint32_t read(uint32_t pa) {
        assert(pinned() && !(pa & 3));
        if (++survey == failSurvey) return UINT32_MAX;
        if (survey == revokeSurvey) exclusive = false;
        if (pa >= SmBase && pa < SmBase + SmSize) return sm[(pa - SmBase) / 4];
        if (pa == ClockBase + 12) return level;
        assert(pa >= Base && pa < Base + Size);
        return word(pa - Base);
    }
    bool sameCommands(const uint8_t *data, size_t bytes) {
        assert(pinned());
        if (changed) word(bw(1,3,3)) = detail::Flags; // Still idle, different encoding.
        return dbStable && data == db && bytes == sizeof(db);
    }
    bool adopt() { return cold::adopt(*this, grant, db, sizeof(db)); }
};

void checkCold() {
    unsigned reads = 0;
    for (unsigned c = 0; c < 2; ++c) {
        Cold m(c);
        assert(m.adopt() && !m.writes && !m.adopt());
        reads = m.survey;
        assert(m.grant.prior.active == (1u << c) && m.grant.prior.currentPerf == 0);
        assert(m.claim() && m.survey > reads && m.lease.d0());
        m.clean();
        assert(m.switches == 4);
        m.exclusive = false;
        assert(!m.grant.owned(m.grant.context));
    }
    for (unsigned i = 1; i <= reads; ++i) {
        Cold fault, lost;
        fault.failSurvey = lost.revokeSurvey = i;
        assert(!fault.adopt() && !fault.writes && !fault.grant.owned);
        assert(!lost.adopt() && !lost.writes && lost.survey == i && !lost.grant.owned);
    }
    for (unsigned stage = 0; stage < 22; ++stage) {
        Cold m;
        switch (stage) {
            case 0: m.exclusive = false; break;
            case 1: m.authorized = false; break;
            case 2: m.db[4] = 0; break;
            case 3: m.dbStable = false; break;
            case 4: m.changed = true; break;
            case 5: m.word(Update) = m.word(Busy) = 0; break;
            case 6: m.word(Busy) = 2; break;
            case 7: m.word(12) = 0; break;
            case 8: m.word(4) ^= 1u << 20; break;
            case 9: m.level = 1; break;
            case 10: m.sm[0x1090/4] = 0; break;
            case 11: m.sm[0x1040/4] = 1; break;
            case 12: m.sm[0x1048/4] = 1; break;
            case 13: m.sm[12] ^= 1; break;
            case 14: m.sm[0x1018/4] ^= 1; break;
            case 15: m.word(perf(1,4,1)) = 1; break;
            case 16: m.word(bw(1,4,4)) = 0; break;
            case 17: m.word(bw(0,4,5)) = 0x60000001; break;
            case 18: m.word(8) = 17u << 26; break;
            case 19: m.word(4) |= 15u << 8; break;
            case 20: m.word(4) &= ~(15u << 24); break;
            case 21: m.grant.prior.enable = 1; break;
        }
        assert(!m.adopt() && !m.writes && !m.grant.owned && !m.grant.authenticate);
        if (stage < 3 || stage == 21) assert(!m.survey);
    }
    for (unsigned stage = 0; stage < 4; ++stage) {
        Cold m;
        assert(m.adopt());
        if (stage == 0) m.sm[3] ^= 1;
        if (stage == 1) m.dbStable = false;
        if (stage == 2) m.word(bw(0,0,0)) = 0;
        if (stage == 3) m.exclusive = false;
        assert(!m.claim() && !m.writes);
    }
    std::printf("CRM cold: 2 channels, %u read failures, %u revocations, 26 rejections\n",
                reads, reads);
}

void successful(unsigned source) {
    Model m(source);
    assert(m.claim() && !m.claim() && m.lease.owned() && m.switches == 1);
    for (unsigned stage = 0; stage < 2; ++stage) {
        if (stage) assert(m.lease.d0() && !m.lease.d0());
        unsigned c = source ^ (1 - stage);
        assert(m.word(Update) == (1u << c));
        for (unsigned s = 0; s < 5; ++s) {
            const uint32_t f = 0x60000000;
            assert(m.word(perf(c,s,0)) == (stage && s < 2 ? 4u : 0u));
            assert(m.word(bw(c,s,0)) == (s < 2 ? f | ((s ? 500u : 900u) << 14) | 3200 : f));
            assert(m.word(bw(c,s,1)) == (s < 2 ? f | (125u << 14) | 800 : f));
            assert(m.word(bw(c,s,2)) == (s < 2 ? f | 1 : f));
            assert(m.word(bw(c,s,3)) == (s < 2 ? f | (500u << 14) | 800 : f));
            assert(m.word(bw(c,s,5)) == (s < 2 ? f | 1 : f));
        }
        std::memset(m.db, 0, sizeof(m.db)); // claim does not retain the copy.
    }
    assert(m.lease.leaveD0() && m.lease.leaveD0() && m.switches == 3 && m.lease.owned());
    assert(m.level == 0 && m.word(bw(source ^ 1, 1, 5)) == 0x60000001);
    m.clean();
    assert(m.switches == 4);
}
} // namespace

int main() {
    checkCold();
    successful(0);
    successful(1);
    assert(detail::scaled(500, 65535, 1, 1) == 0x3fff);
    assert(detail::scaled(500, 1, 64, 1000000) == 1);
    assert(detail::scaled(500, 1, 64, 1000) == 7);
    for (unsigned n = 0; n < 16; ++n) {
        Model m;
        switch (n) {
            case 0: m.authorized = false; break;
            case 1: m.exclusive = false; break;
            case 2: m.grant.authenticate = nullptr; break;
            case 3: m.grant.prior.active = 0; break;
            case 4: m.grant.prior.cfg2 = 5u << 26; break;
            case 5: m.grant.prior.cfg1 ^= 1; break;
            case 6: m.grant.prior.bank[1].bw[0][4] = 0; break;
            case 7: m.grant.prior.bank[1].perf[0][1] = 0; break;
            case 8: m.put(144+20, 4, 2); break;
            case 9: m.put(144+22, 0xffff, 2); break;
            case 10: m.put(144+16, 0x50004); break;
            case 11: m.put(144+16, 0x30004); break;
            case 12: std::memcpy(m.db+144, "SN7", 3); break;
            case 13: std::memcpy(m.db+144, "SN4", 3); break;
            case 14: m.put(14, 65535, 2); break;
            case 15: m.grant.prior.bank[0].perf[0][0] = 6; break;
        }
        assert(!m.claim() && !m.reads && !m.writes);
        m.clean();
    }
    {
        Model m;
        assert(!m.lease.claim(m.grant, m.io, m.db, sizeof(m.db), 47, 512));
        assert(!m.reads && !m.writes);
        m.word(Busy) = 3;
        assert(!m.claim() && !m.writes);
        m.word(Busy) = 1;
        m.word(bw(1,4,0)) = 1;
        assert(!m.claim() && !m.writes);
    }
    // Each staging store may fail before or after reaching the device.
    for (unsigned n = 1; n <= 53; ++n) {
        if (n == 26) continue; // CHN_UPDATE
        for (unsigned posted = 0; posted < 2; ++posted) {
            Model m;
            m.fail = n;
            m.posted = posted;
            if (n < 26) assert(!m.claim());
            else assert(m.claim() && !m.lease.d0());
            m.clean();
        }
    }
    // Every read in a full cycle is essential. A failed read must stop
    // that step, followed by a verified restore or a retained lease.
    {
        Model cycle;
        assert(cycle.claim() && cycle.lease.d0() && cycle.lease.release());
        for (unsigned n = 1; n <= cycle.reads; ++n) {
            Model m;
            m.failRead = n;
            assert(!(m.claim() && m.lease.d0() && m.lease.release()));
            if (m.lease.quarantined()) m.quarantined();
            else m.clean();
        }
    }
    for (unsigned n = 1; n <= 4; ++n) {
        Model m;
        m.stall = n;
        if (n == 1) assert(!m.claim());
        else if (n == 2) assert(m.claim() && !m.lease.d0());
        else if (n == 3) assert(m.claim() && m.lease.d0() && !m.lease.leaveD0());
        else assert(m.claim() && m.lease.d0() && m.lease.leaveD0() && !m.lease.release());
        assert(m.ticks == 100);
        m.quarantined();
    }
    {
        Model m;
        assert(m.lease.leaveD0() && m.claim() && m.lease.leaveD0() && m.lease.d0());
        m.stuckPerf = true;
        assert(!m.lease.leaveD0() && m.ticks == 1000 && m.switches == 3);
        m.quarantined();
    }
    {
        Model m;
        m.stuckPerf = true;
        assert(m.claim() && !m.lease.d0() && m.ticks == 1000);
        m.clean();
    }
    for (unsigned n = 0; n < 6; ++n) {
        Model m;
        if (n <= 2) {
            m.poison = n == 0;
            m.revoke = n == 1;
            m.fail = n == 2 ? 26 : 3;
            assert(!m.claim());
        } else {
            assert(m.claim() && m.lease.d0());
            if (n == 3) m.word(bw(0,0,0)) ^= 1;
            if (n == 4) m.fail = m.writes + 2;
            if (n == 5) m.exclusive = false;
            assert(!m.lease.leaveD0());
        }
        m.quarantined();
    }
}
