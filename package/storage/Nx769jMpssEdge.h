// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J 24A446. One AP worker owns this edge for a single cold generation.
// Wire layouts follow msm-kernel smem.c, smp2p.c, qcom_glink_smem.c and
// qcom-ipcc.c. The NX789J setup is a secondary reference for publication.
#pragma once
#include "../baseband/Nx769jMpssLink.h"

namespace nx_mpss {
// The platform pins and independently verifies the exact coherent or
// uncached SMEM (0x81d00000/2 MiB) and IPCC (0x406000/4 KiB) mappings.
// owned grants AP/MPSS and client 2 signals 0 and 2 for this generation.
// lock/held/unlock cover AP serialization and TCSR mutex 3. On revocation
// unlock must release only the lock actually acquired by this caller.
struct EdgeAccess {
    void *context;
    uint64_t generation;
    volatile uint32_t *smem, *ipcc;
    bool (*owned)(void *, uint64_t);
    bool (*lock)(void *, uint64_t);
    bool (*held)(void *, uint64_t);
    bool (*unlock)(void *, uint64_t);
};

class Edge {
    static constexpr uint32_t Toc = 0x200000 - 4096, Tx = 16384, Reserve = 24;
    static constexpr uint32_t Magic = 0x504d5324, StopAck = 8, Fatal = 1 | 128;
    using Ram = const volatile uint32_t *;
    struct Layout {
        uint32_t start, size, hosts, line, used, cached;
        uint32_t master, slave, desc, tx, rx, rxBytes;
        uint32_t value, features;

        bool samePartition(const Layout &p) const {
            return start == p.start && size == p.size && hosts == p.hosts && line == p.line;
        }
        bool follows(const Layout &p) const {
            return samePartition(p) && used >= p.used && cached <= p.cached &&
                master == p.master && desc == p.desc && tx == p.tx &&
                (p.slave ? slave == p.slave && value == p.value && features == p.features :
                           !slave || slave >= p.start + p.used + 16) &&
                (p.rx ? rx == p.rx && rxBytes == p.rxBytes : !rx || rx >= p.start + p.used + 16);
        }
        bool matches(const nx769j_mpss_rings &r) const {
            return rx && desc == r.descriptor && tx == r.tx && r.tx_size == Tx &&
                rx == r.rx && rxBytes == r.rx_size;
        }
    };
    EdgeAccess access{};
    Layout layout{};
    uint32_t head = 0, tail = 0, staged = 0;
    bool attempted = false, valid = false, notify = false;
    enum class Phase { Running, Stopping, Acknowledged, Cleared } phase = Phase::Running;

    static void fence() {
#if defined(__aarch64__)
        __asm__ volatile("dsb sy" ::: "memory");
#else
        __atomic_thread_fence(__ATOMIC_SEQ_CST);
#endif
    }

    // Check uniqueness, not just the first match. No other partition body
    // is accessed. Private uncached items grow up and cached items grow down.
    static bool partition(Ram ram, Layout &p) {
        const auto *toc = ram + Toc / 4;
        const uint32_t count = toc[2];
        if (toc[0] != 0x434f5424 || toc[1] != 1 || count > (4096 - 32) / 48) return false;
        for (unsigned i = 0; i < count; ++i) {
            const auto *e = toc + 8 + 12 * i;
            const uint32_t hosts = e[3];
            if (hosts != 1 && hosts != 0x10000) continue;
            if (p.start) return false;
            p.start = e[0];
            p.size = e[1];
            p.hosts = hosts;
            p.line = e[4];
            if (!p.line) p.line = 8;
            if (p.start < 4096 || p.start > Toc || p.size < 64 || p.size > Toc - p.start ||
                ((p.start | p.size) & 7) || p.line < 8 || p.line > p.size ||
                (p.line & (p.line - 1))) return false;
        }
        if (!p.start) return false;
        unsigned matches = 0;
        for (unsigned i = 0; i < count; ++i) {
            const auto *e = toc + 8 + 12 * i;
            uint32_t base = e[0], bytes = e[1], hosts = e[3];
            if (hosts == 1 || hosts == 0x10000) {
                if (hosts != p.hosts || base != p.start || bytes != p.size) return false;
                ++matches;
            } else if (bytes && base < p.start + p.size && uint64_t(base) + bytes > p.start) return false;
        }
        if (matches != 1 || toc[2] != count) return false;
        const auto *h = ram + p.start / 4;
        p.used = h[3];
        p.cached = h[4];
        return h[0] == 0x54525024 && h[1] == p.hosts && h[2] == p.size &&
            p.used >= 32 && !(p.used & 7) && p.used <= p.cached &&
            p.cached <= p.size && !(p.cached & 3);
    }

    static bool item(Layout &p, unsigned id, uint32_t offset, uint32_t bytes, uint32_t pads) {
        uint32_t *slot;
        switch (id) {
        case 428: slot = &p.master; break;
        case 435: slot = &p.slave; break;
        case 478: slot = &p.desc; break;
        case 479: slot = &p.tx; break;
        case 480: slot = &p.rx; break;
        default: return true;
        }
        if (*slot || !offset) return false; // Duplicate or cached transport item.
        if (id == 428 || id == 435) {
            if (bytes != 344 || pads != 4) return false;
        } else {
            if (pads || (id == 478 && bytes != 32) || (id == 479 && bytes != Tx)) return false;
            if (id == 480) {
                if (bytes < 80 || (bytes & 7)) return false;
                p.rxBytes = bytes;
            }
        }
        *slot = offset;
        return true;
    }

    static bool scan(Ram ram, Layout &p) {
        if (!partition(ram, p)) return false;
        const auto *base = ram + p.start / 4;
        unsigned budget = 1024;
        for (uint32_t at = 32; at < p.used;) {
            if (!budget-- || p.used - at < 16) return false;
            const auto *h = base + at / 4;
            uint32_t tag = h[0], bytes = h[1], pads = h[2], prefix = 16 + (pads >> 16);
            if ((tag & 0xffff) != 0xa5a5 || (pads & 0xffff) >= bytes ||
                prefix > p.used - at || bytes > p.used - at - prefix ||
                ((prefix + bytes) & 7) || !item(p, tag >> 16, p.start + at + prefix, bytes, pads))
                return false;
            at += prefix + bytes;
        }
        const uint32_t slot = p.line < 16 ? 16 : p.line;
        for (uint32_t at = p.size; at > p.cached;) {
            if (!budget-- || at - p.cached <= slot) return false;
            const auto *h = base + (at - slot) / 4;
            uint32_t tag = h[0], bytes = h[1], pads = h[2];
            if ((tag & 0xffff) != 0xa5a5 || !item(p, tag >> 16, 0, bytes, pads) ||
                bytes > at - p.cached - slot || (bytes & 3) || (pads & 0xffff) >= bytes ||
                ((pads >> 16) && (pads >> 16) != slot - 16)) return false;
            at -= slot + bytes;
        }
        if (p.slave) {
            const auto *s = ram + p.slave / 4;
            const uint32_t counts = s[3];
            p.features = s[1];
            if (s[0] != Magic || (p.features & 255) != 1 || s[2] != 1 || s[4] ||
                (counts & 0xffff) != 16 || (counts >> 16) > 16) return false;
            for (unsigned i = 0; i < (counts >> 16); ++i) {
                const auto *entry = s + 5 + i * 5;
                if (entry[0] == 0x76616c73 && entry[1] == 0x656b2d65 &&
                    entry[2] == 0x6c656e72 && !entry[3]) { // slave-kernel
                    if (p.value) return false;
                    p.value = p.slave + 36 + i * 20;
                }
            }
            if (!p.value || s[3] != counts) return false;
        }
        Layout end{};
        return partition(ram, end) && end.samePartition(p) && p.used == end.used && p.cached == end.cached;
    }

    // Single master-kernel entry. No IPA ownership and no SSR negotiation.
    static uint32_t masterWord(unsigned word, bool stopping) {
        switch (word) {
        case 0: return Magic;
        case 1: return 1;
        case 2: return 0x10000;
        case 3: return 0x10010;
        case 5: return 0x7473616d;
        case 6: return 0x6b2d7265;
        case 7: return 0x656e7265;
        case 8: return 'l';
        case 9: return stopping;
        default: return 0;
        }
    }
    static bool master(Ram ram, const Layout &p, bool stopping) {
        for (unsigned i = 0; i < 85; ++i)
            if (ram[p.master / 4 + i] != masterWord(i, stopping)) return false;
        return true;
    }
    static bool cold(Ram ram, Layout &p) {
        if (!scan(ram, p) || (p.value && ram[p.value / 4]) || (p.master && !master(ram, p, false)))
            return false;
        if (p.desc)
            for (unsigned i = 0; i < 4; ++i) if (ram[p.desc / 4 + i]) return false;
        const uint32_t need = (p.master ? 0 : 360) + (p.desc ? 0 : 48) + (p.tx ? 0 : Tx + 16);
        return p.cached - p.used >= need;
    }
    bool live() const { return access.owned && access.owned(access.context, access.generation); }
    bool held() const { return live() && access.held(access.context, access.generation); }
    template<class Action>
    bool locked(Action action) {
        if (!live() || !access.lock(access.context, access.generation)) return false;
        fence();
        const bool result = held() && action() && held();
        fence();
        if (!access.unlock(access.context, access.generation) || !result || !live()) {
            valid = false;
            return false;
        }
        return true;
    }
    bool put(uint32_t offset, uint32_t word) {
        if (!held()) return false;
        access.smem[offset / 4] = word;
        return access.smem[offset / 4] == word;
    }
    bool ring(unsigned signal) {
        fence();
        if (!held()) return false;
        access.ipcc[3] = 0x20000 | signal;
        fence();
        return true;
    }

    bool append(Layout &p, uint32_t &slot, unsigned id, unsigned bytes, unsigned pad) {
        if (slot) return true;
        uint32_t at = p.start + p.used;
        if (bytes + 16 > p.cached - p.used || !put(at, (id << 16) | 0xa5a5) ||
            !put(at + 4, bytes) || !put(at + 8, pad) || !put(at + 12, 0)) return false;
        slot = at + 16;
        for (unsigned i = 0; i < bytes / 4; ++i)
            if (!put(slot + 4 * i, id == 428 ? masterWord(i, false) : 0)) return false;
        p.used += 16 + bytes;
        return true;
    }
    bool publish() {
        Layout p{};
        if (!cold(access.smem, p)) return false;
        const uint32_t before = p.used;
        if (!append(p, p.master, 428, 344, 4) || !append(p, p.desc, 478, 32, 0) ||
            !append(p, p.tx, 479, Tx, 0)) return false;
        fence();
        Layout anchor{};
        if (!partition(access.smem, anchor) || !anchor.samePartition(p) ||
            anchor.used != before || anchor.cached != p.cached ||
            (p.value && access.smem[p.value / 4])) return false;
        // Publish all three complete items with one aligned frontier store.
        if (before != p.used && !put(p.start + 12, p.used)) return false;
        fence();
        return cold(access.smem, layout) && layout.follows(p) && layout.used == p.used && ring(2);
    }
    bool refresh() {
        Layout next{};
        const bool stopping = phase == Phase::Stopping || phase == Phase::Acknowledged;
        if (!healthy() || !scan(access.smem, next) || !next.follows(layout) ||
            !master(access.smem, next, stopping)) return false;
        const auto *d = access.smem + next.desc / 4;
        const uint32_t remoteTail = d[0], remoteHead = d[3];
        if (d[1] != head || d[2] != tail || ((remoteHead | remoteTail) & 7) ||
            remoteTail >= Tx || (next.rx ? remoteHead >= next.rxBytes : remoteHead != 0)) return false;
        layout = next;
        return true;
    }
    bool ready() {
        if (phase != Phase::Running || !refresh() || !layout.rx || !layout.value) return false;
        return (access.smem[layout.value / 4] & (Fatal | StopAck | 2)) == 2;
    }
    bool write(uint32_t offset, uint32_t word) {
        if (!ready()) return false;
        const auto *d = access.smem + layout.desc / 4;
        if (offset == layout.desc + 4) {
            if (!staged || (word & 7) || word != (head + staged) % Tx) return false;
            fence();
            if (!put(offset, word)) return false;
            head = word;
            staged = 0;
            notify = true;
            return true;
        }
        if (offset == layout.desc + 8) {
            const uint32_t n = layout.rxBytes;
            if (staged || word >= n || (word & 7) || word == tail ||
                (word + n - tail) % n > (d[3] + n - tail) % n || !put(offset, word)) return false;
            tail = word;
            notify = true;
            return true;
        }
        if (notify || offset != layout.tx + (head + staged) % Tx ||
            (head + Tx - d[0]) % Tx + staged + 4 + Reserve > Tx || !put(offset, word)) return false;
        staged += 4;
        return true;
    }

    static Edge &self(void *ctx) { return *static_cast<Edge *>(ctx); }
    static int owns(void *ctx, uint64_t generation, const nx769j_mpss_rings *rings) {
        auto &e = self(ctx);
        if (generation != e.access.generation || !e.healthy()) return 0;
        return !rings || (e.refresh() && e.layout.matches(*rings));
    }
    static int read(void *ctx, uint32_t offset, uint32_t *word) {
        auto &e = self(ctx);
        if (!word || (offset & 3) || offset >= Toc + 4096 || !e.healthy()) return 0;
        if (offset < Toc && (offset < e.layout.start || offset >= e.layout.start + e.layout.size)) return 0;
        *word = e.access.smem[offset / 4];
        return 1;
    }
    static int writeWord(void *ctx, uint32_t offset, uint32_t word) {
        auto &e = self(ctx);
        return e.healthy() && !(offset & 3) && e.locked([&] { return e.write(offset, word); });
    }
    static int kick(void *ctx, uint32_t client, uint32_t signal) {
        auto &e = self(ctx);
        if (client != 2 || signal || !e.notify || !e.healthy()) return 0;
        return e.locked([&] {
            if (!e.ready() || e.staged || !e.ring(0)) return false;
            e.notify = false;
            return true;
        });
    }

public:
    Edge() = default;
    Edge(const Edge &) = delete;
    Edge &operator=(const Edge &) = delete;

    // Read-only evidence. This check never grants access to a writer.
    static bool canPrepare(Ram ram) {
        if (!ram || (reinterpret_cast<uintptr_t>(ram) & 3)) return false;
        Layout a{}, b{};
        if (!cold(ram, a)) return false;
        fence();
        return cold(ram, b) && a.follows(b) && b.follows(a);
    }
    bool prepare(const EdgeAccess &owner) {
        if (attempted) return false;
        attempted = true;
        if (!owner.generation || !owner.smem || !owner.ipcc || !owner.owned ||
            !owner.lock || !owner.held || !owner.unlock) return false;
        uintptr_t a = reinterpret_cast<uintptr_t>(owner.smem);
        uintptr_t b = reinterpret_cast<uintptr_t>(owner.ipcc);
        if (((a | b) & 3) || (a < b ? b - a < 0x200000 : a - b < 4096)) return false;
        access = owner;
        valid = locked([&] { return publish(); });
        return valid;
    }
    nx769j_mpss_io io() {
        if (!healthy()) return {};
        return {this, access.generation, owns, read, writeWord, kick, nullptr};
    }
    void *context() const { return access.context; }
    bool healthy() const { return valid && live(); }
    bool stillCold() {
        return phase == Phase::Running && healthy() && locked([&] {
            Layout now{};
            return cold(access.smem, now) && now.follows(layout) && layout.follows(now);
        });
    }

    bool requestStop() {
        if (phase != Phase::Running || !healthy()) return false;
        return locked([&] {
            if (!refresh() || !layout.value || (access.smem[layout.value / 4] & (Fatal | StopAck)) ||
                !put(layout.master + 36, 1)) return false;
            phase = Phase::Stopping;
            return ring(2);
        });
    }
    bool stopAcknowledged() {
        if (phase != Phase::Stopping && phase != Phase::Acknowledged) return false;
        // The worker polls this edge until the shutdown deadline. A later
        // high bit cannot repair a lost grant, a changed peer or a fatal
        // report from this generation. Leave the request asserted.
        if (!refresh() || !layout.value) {
            valid = false;
            return false;
        }
        const uint32_t state = access.smem[layout.value / 4];
        if ((state & Fatal) || !live() || (phase == Phase::Acknowledged && !(state & StopAck))) {
            valid = false;
            return false;
        }
        if (!(state & StopAck)) return false;
        phase = Phase::Acknowledged;
        return true;
    }
    bool clearStop() {
        if (phase != Phase::Acknowledged || !healthy()) return false;
        return locked([&] {
            if (!stopAcknowledged() || !put(layout.master + 36, 0)) return false;
            phase = Phase::Cleared;
            return ring(2);
        });
    }
};
} // namespace nx_mpss
