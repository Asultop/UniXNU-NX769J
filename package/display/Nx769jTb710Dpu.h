// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J Magic9, DPU 10.0. Reference for the companion and linear fallback:
// limingerf/UniXNU-tb710fu@bf0838d06cd6aa7c33d939f428a0bd99aa9b775c
// scripts/build-tb710fu-gop-display.py:1493-1552,1948,2015,2063 and
// package/GopDisplaySupport.cpp (BSD-2-Clause-Patent). NX uses one INTF.
// Register definitions and RGB layout checked against NX769J-Android14-
// kernel-6.1.25-@f2200890, pineapple-sde-common.dtsi, sde_hw_sspp.c and
// sde_formats.c. Offsets here are from MDSS, not the tablet's MDP map.
#pragma once

#include "Nx769jDirectLatch.h"
#include "Nx769jDpuSmmu.h"

namespace nx769j_tb710_dpu {
namespace latch = nx769j_direct_latch;
namespace smmu = nx769j_dpu_smmu;

constexpr unsigned kFirstSlot = 4, kCount = 3;
constexpr uint32_t kWidth = 1116, kHeight = 2480;
constexpr uint32_t kPixelPitch = 4608, kFlagPitch = 128, kPixelOffset = 81920;
constexpr uint32_t kTotalBytes = kPixelOffset + kPixelPitch * kHeight;
constexpr uint32_t kPages = kTotalBytes / 4096;
static_assert(kTotalBytes == 0xafa000 && kPages == 2810 && kTotalBytes <= smmu::kSlotBytes);
static_assert(kFirstSlot + kCount <= smmu::kSlots && kWidth * 4 == latch::kStride);
static_assert(latch::kSlot0 + 3 * 0xa90000u <= smmu::kSplashEnd);

// This is an internal display-worker value. Only the owner of an immutable,
// completely mapped and GPU-retired companion may pass it to post().
struct Surface {
    uint32_t iova, pixelOffset, pixelPitch, flagPitch, totalBytes;
};

constexpr uint32_t iova(unsigned slot) {
    return slot >= kFirstSlot && slot < kFirstSlot + kCount ?
        smmu::kWindow + slot * smmu::kSlotBytes : 0;
}

inline int slotOf(uint32_t base) {
    for (unsigned i = kFirstSlot; i < kFirstSlot + kCount; ++i)
        if (iova(i) == base) return int(i);
    return -1;
}

inline bool valid(const Surface &s) {
    return slotOf(s.iova) >= 0 && s.pixelOffset == kPixelOffset &&
        s.pixelPitch == kPixelPitch && s.flagPitch == kFlagPitch && s.totalBytes == kTotalBytes;
}

inline bool linearPage(uint32_t page) {
    return page == latch::kSplash || page == latch::kSlot0 ||
        page == latch::kSlot0 + 0xa90000u || page == latch::kSlot0 + 2 * 0xa90000u;
}

// An address list cannot prove ownership. The caller must still pin the whole
// descriptor, check its identity and use nx769j_display_dpu_map's return value.
inline bool validPages(const uint64_t *pages, unsigned count) {
    if (!pages || count != kPages) return false;
    for (unsigned i = 0; i < count; ++i) {
        const uint64_t pa = pages[i];
        if (!pa || (pa & 4095u) || pa >= (1ull << 48) ||
            (pa >= smmu::kSplash && pa < smmu::kSplashEnd)) return false;
    }
    return true;
}

// A single display work loop owns the state and register mapping. The caller
// qualifies display power, the paired 120 Hz mode and SMMU before using it.
// IO::write performs the existing ResidentScanout barrier after each write.
class Scanout {
    static constexpr uint32_t kFetch = 0x160fc, kDsc = 0x160e8, kIntf = 0x160f4;
    static constexpr uint32_t kFormat = 0x237ff, kLinearOrder = 0x03020001;
    // GPU A2D stores WZYX RGBA bytes. In DPU notation that is ABGR8888.
    static constexpr uint32_t kTiledOrder = 0x03010002, kRgbControl = 1u << 30;
    static constexpr uint32_t kSize = (kHeight << 16) | (kWidth / 2);

    struct Pipe {
        uint32_t pixels, meta, pitch, flagPitch, format, order, mode, control;

        bool same(const Pipe &p) const {
            return pixels == p.pixels && meta == p.meta && pitch == p.pitch &&
                flagPitch == p.flagPitch && format == p.format && order == p.order &&
                mode == p.mode && control == p.control;
        }
        bool linear(uint32_t page) const {
            // Admit only an unrotated single RGB plane. Bit 31 is the
            // inherited pixel extension override. Leave it exactly as found.
            return pixels == page && meta == 0 && pitch == latch::kStride &&
                flagPitch == 0 && format == kFormat && order == kLinearOrder &&
                !(mode & ~0x80000000u) && (control == 0 || control == kRgbControl);
        }
        Pipe target(uint32_t base, uint32_t page) const {
            if (base) return {base + kPixelOffset, base, kPixelPitch, kFlagPitch,
                              kFormat | (2u << 30), kTiledOrder, mode | 1u, kRgbControl};
            Pipe copy = *this;
            copy.pixels = page;
            return copy;
        }
    };
    struct Pair {
        Pipe left, right;
        bool same(const Pair &p) const { return left.same(p.left) && right.same(p.right); }
        Pair target(uint32_t base, uint32_t page) const {
            return {left.target(base, page), right.target(base, page)};
        }
    };

    Pair saved_{};
    uint32_t front_ = 0, queued_ = 0, restore_ = 0;
    uint32_t errors_ = 0;
    latch::Observation proof_{};

    template<class IO>
    static uint32_t source(IO &io) {
        return latch::frameSource(io(latch::kAutoRefresh), io(latch::kIntfConfig));
    }

    template<class IO>
    static Pipe readPipe(IO &io, uint32_t base) {
        return {io(base+0x14), io(base+0x1c), io(base+0x24), io(base+0x28),
                io(base+0x30), io(base+0x34), io(base+0x38), io(base+0x44)};
    }

    template<class IO>
    static bool geometry(IO &io) {
        return io(0) == 0xa0000000u && io(kIntf) == 2 && io(kDsc) == 3 &&
            io(kFetch) == 0x30000 && io(latch::kVig0) == kSize && io(latch::kVig1) == kSize &&
            io(latch::kVig0+8) == 0 && io(latch::kVig1+8) == kWidth / 2;
    }

    // Reject torn reads, foreign flushes and counter changes. No retry or
    // MMIO write is permitted within the observation itself.
    template<class IO>
    static bool sample(IO &io, Pair &pair, uint32_t &counter, uint32_t &frame,
                       bool allowPending = false) {
        frame = UINT32_MAX;
        counter = source(io);
        const uint32_t flush = io(latch::kFlush);
        if (!counter || (flush && (!allowPending || (flush & ~latch::kPipeMask)))) return false;
        frame = io(counter);
        if (frame == UINT32_MAX || !geometry(io)) {
            counter = 0;
            return false;
        }
        pair = {readPipe(io, latch::kVig0), readPipe(io, latch::kVig1)};
        Pair again{readPipe(io, latch::kVig0), readPipe(io, latch::kVig1)};
        if (!pair.same(again) || !geometry(io) || source(io) != counter ||
            io(counter) != frame || io(latch::kFlush) != flush) {
            counter = 0;
            return false;
        }
        return true;
    }

    template<class IO>
    static void writePipe(IO &io, uint32_t base, const Pipe &p, bool formatChange) {
        // The VIG1 source X origin selects the second 558 pixels. Advancing
        // its base as well would crop a second time and overrun the surface.
        io.write(base+0x14, p.pixels);
        io.write(base+0x1c, p.meta);
        if (!formatChange) return;
        io.write(base+0x24, p.pitch);
        io.write(base+0x28, p.flagPitch);
        io.write(base+0x30, p.format);
        io.write(base+0x34, p.order);
        io.write(base+0x38, p.mode);
        io.write(base+0x44, p.control);
    }

    template<class IO>
    void commit(IO &io, const Pair &pair, bool formatChange) {
        writePipe(io, latch::kVig0, pair.left, formatChange);
        writePipe(io, latch::kVig1, pair.right, formatChange);
        io.write(latch::kFlush, latch::kPipeMask);
        proof_.source = source(io);
        proof_.baseline = proof_.source ? io(proof_.source) : UINT32_MAX;
        proof_.posted = true;
    }

public:
    enum Error : uint32_t { Decode0 = 1, Decode1 = 2, Metadata0 = 4, Metadata1 = 8 };
    bool active() const { return front_ || queued_ || restore_; }
    bool pending() const { return queued_ || restore_; }
    bool restoring() const { return restore_ != 0; }
    int frontSlot() const { return slotOf(front_); }
    int pendingSlot() const { return slotOf(queued_); }
    uint32_t errors() const { return errors_; }
    const latch::Observation &proof() const { return proof_; }
    bool pinned(unsigned slot) const {
        const uint32_t base = iova(slot);
        return base && (base == front_ || base == queued_);
    }

    // Sticky errors disable further compression. Do not clear a fault on
    // this path. A stable linear restore can still retire the retained pages.
    template<class IO>
    bool check(IO &&io) {
        if (io(latch::kVig0+0x138)) errors_ |= Decode0;
        if (io(latch::kVig1+0x138)) errors_ |= Decode1;
        if (io(latch::kVig0+0x12c)) errors_ |= Metadata0;
        if (io(latch::kVig1+0x12c)) errors_ |= Metadata1;
        return errors_ == 0;
    }

    template<class IO>
    bool active(IO &&io) const {
        Pair pair;
        uint32_t counter, frame;
        return front_ && !pending() && !errors_ && sample(io, pair, counter, frame) &&
            pair.same(saved_.target(front_, 0));
    }

    // A stable shadow pair authorizes only a separate lease. It never
    // retires either page. While returning to linear, keep the old pair
    // and the destination reserved until confirm() observes a fresh edge.
    template<class IO>
    bool owned(IO &&io, bool allowPending = false) const {
        Pair current;
        uint32_t counter, frame;
        if (!active() || !sample(io, current, counter, frame, allowPending && pending())) return false;
        const Pair shown = front_ ? saved_.target(front_, 0) : saved_;
        return current.same(shown) || (queued_ && current.same(saved_.target(queued_, 0))) ||
            (restore_ && current.same(saved_.target(0, restore_)));
    }

    // False guarantees zero writes from this invocation. It says nothing
    // about earlier posts. True transfers ownership until confirm succeeds.
    template<class IO>
    bool post(IO &&io, uint32_t linear, const Surface &s) {
        if (!valid(s) || !linearPage(linear) || pending() || errors_ || s.iova == front_) return false;
        Pair current;
        uint32_t counter, frame;
        if (!sample(io, current, counter, frame)) return false;
        if (front_) {
            if (!current.same(saved_.target(front_, 0))) return false;
        } else {
            if (!current.left.linear(linear) || !current.right.linear(linear)) return false;
            saved_ = current;
        }
        if (!check(io) || source(io) != counter || io(counter) != frame || io(latch::kFlush)) return false;
        queued_ = s.iova;
        commit(io, saved_.target(queued_, 0), !front_);
        return true;
    }

    // A timeout can leave either known pair visible. Only an idle, complete
    // pair can be replaced. Keep both pins until the linear target latches.
    template<class IO>
    bool restore(IO &&io, uint32_t linear) {
        if (!active() || restoring() || !linearPage(linear)) return false;
        Pair current;
        uint32_t counter, frame;
        if (!sample(io, current, counter, frame)) return false;
        const Pair shown = front_ ? saved_.target(front_, 0) : saved_;
        if (!current.same(shown) && !(queued_ && current.same(saved_.target(queued_, 0)))) return false;
        if (source(io) != counter || io(counter) != frame || io(latch::kFlush)) return false;
        restore_ = linear;
        commit(io, saved_.target(0, linear), true);
        return true;
    }

    template<class IO>
    bool confirm(IO &&io, uint32_t *frameOut) {
        if (!pending() || !proof_.posted) return false;
        const bool clean = check(io);
        if (!clean && !restoring()) return false;
        Pair current;
        uint32_t counter, frame;
        if (!sample(io, current, counter, frame)) {
            // A failed sample may have crossed a source or frame transition.
            // Rebase on the next stable reading before relinquishing a pin.
            const uint32_t end = source(io);
            if (counter != proof_.source || end != proof_.source ||
                (counter && frame != UINT32_MAX && io(counter) != frame))
                proof_.source = 0;
            return false;
        }
        if (counter != proof_.source || proof_.baseline == UINT32_MAX) {
            proof_.source = counter;
            proof_.baseline = frame;
            return false;
        }
        if (!latch::advanced(proof_.baseline, frame) ||
            !current.same(restoring() ? saved_.target(0, restore_) : saved_.target(queued_, 0))) return false;
        if (!check(io) && !restoring()) return false;
        if (source(io) != counter || io(counter) != frame || io(latch::kFlush)) {
            proof_.source = 0;
            return false;
        }
        front_ = restoring() ? 0 : queued_;
        queued_ = restore_ = 0;
        proof_ = {};
        if (frameOut) *frameOut = frame;
        return true;
    }
};
} // namespace nx769j_tb710_dpu
