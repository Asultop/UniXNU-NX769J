// SPDX-License-Identifier: BSD-2-Clause-Patent
// Timed post-copy previews for the supervised 24A446 RAM diagnostic image.
// No mapping of user memory and no second USB poller. CPU1 still owns DWC3.
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <mach/mach_time.h>
#include <pexpert/pexpert.h>

extern "C" void nx769j_preview_status(void);
extern "C" int nx769j_cdc_preview_row(const char *, unsigned);
extern "C" uint32_t nx769j_ui_trace_active(void);
#ifdef NX769J_RESIDENT_IO
extern "C" bool nx769j_touch_busy(void);
extern "C" uint64_t nx769j_mini_pending(void);
extern "C" bool nx769j_mini_read(uint64_t, uint32_t *, unsigned, void (*)(unsigned, const uint32_t *));
#else
extern "C" uint64_t nx769j_last_touch_abs(void);
extern "C" unsigned nx769j_console_cdc_only;
#endif

namespace {
constexpr unsigned width = 1116, height = 2480, limit = 12;
struct Preview {
    uint64_t us;
    uint32_t copy;
    uint16_t rows[height][width];
};
// Keep snapshots and encoding scratch off the kernel stack and out of the
// fixed D94AP __DATA interval. Only the worker uses the scratch space.
struct Queue {
    Preview frames[2];
    uint16_t runs[width];
    char line[96 + width * 4];
};
Queue *queue;
uint32_t enabled, produced, consumed, sampling;
uint64_t last, lastLogo, nextAttempt;
bool handedOff;
bool bootOnly;

// The bar moves: its top row was 1202 in ram13 but 1203 and 1220 on
// different ram14 copies. Scan a bounded strip on the odd GOP pixel grid.
// A match needs a bright interior and dark margins on all four sides.
bool brightBar(const volatile uint32_t *pixels, unsigned pitch = width) {
    auto level = [pixels, pitch](unsigned x, unsigned y) {
        uint32_t p = pixels[(2 * y + 1) * pitch + 2 * x + 1];
        return ((p >> 16) & 255) + ((p >> 8) & 255) + (p & 255);
    };
    constexpr unsigned light = 3 * 128, dark = 3 * 48;
    for (unsigned y = 1190; y <= 1228; y++) {
        if (level(279, y) < light || level(279, y - 3) > dark || level(279, y + 10) > dark) continue;
        if (level(174, y + 3) > dark || level(382, y + 3) > dark) continue;
        unsigned x = 186;
        for (; x <= 372; x += 31) {
            if (level(x, y + 1) < light || level(x, y + 6) < light ||
                level(x, y - 3) > dark || level(x, y + 10) > dark) break;
        }
        if (x > 372) return true;
    }
    return false;
}

// The text above the indicator fades independently (ram15 copy 75).
// Exclude the info button and the moving bar. Reject broad bright fills.
bool brightBand(const volatile uint32_t *pixels, unsigned pitch = width) {
    unsigned lit = 0;
    for (unsigned y = 2241; y < 2376; y += 6) {
        for (unsigned x = 241; x < 870; x += 6) {
            uint32_t p = pixels[y * pitch + x];
            if (((p >> 16) & 255) + ((p >> 8) & 255) + (p & 255) >= 3 * 64 && ++lit > 800) return false;
        }
    }
    return lit >= 32;
}

uint64_t deviceUs() {
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    return ns / 1000;
}

// R86 measured 148-155 ms for a full uncached readback. Give diagnostic
// gesture records priority through the entire trace, including the lift.
// A physical swipe has no trace token. Allow the post-lift animation to
// settle before capturing a new preview or resuming an existing one.
bool interactionBusy() {
    if (nx769j_ui_trace_active()) return true;
#ifdef NX769J_RESIDENT_IO
    // The Goodix owner also tracks stationary contacts and the lift.
    return nx769j_touch_busy();
#else
    const uint64_t touch = nx769j_last_touch_abs();
    if (!touch) return false;
    const uint64_t now = mach_absolute_time();
    if (now < touch) return true;
    uint64_t ns = 0;
    absolutetime_to_nanoseconds(now - touch, &ns);
    return ns < 250000000ULL;
#endif
}

// The display work loop serializes CPU copies and clears. Keep each closed
// interval self-contained even if an edge log is lost. Never join across a gap.
struct Pattern {
    uint32_t previous, first, events;
    uint64_t previousUs, beforeUs, startUs;

    void close(const char *name, uint64_t us, const char *reason) {
        if (!first) return;
        printf("NX769J GOP span=%s first=%u last=%u before_us=%llu start_us=%llu last_us=%llu end_us=%llu by=%s\n",
               name, first, previous, (unsigned long long)beforeUs, (unsigned long long)startUs,
               (unsigned long long)previousUs, (unsigned long long)us, reason);
        first = 0;
    }

    void observe(const char *name, bool present, uint32_t copy, uint64_t us) {
        if (previous && copy != previous + 1) previous = first = 0;
        if (!previous || present != (first != 0)) {
            if (present) {
                first = copy;
                beforeUs = previous ? previousUs : 0;
                startUs = us;
            } else close(name, us, "copy");
            printf("NX769J GOP %s=%u copy=%u us=%llu prev=%u prev_us=%llu\n", name,
                   (unsigned)present, copy, (unsigned long long)us, previous,
                   (unsigned long long)(previous ? previousUs : 0));
            ++events;
        }
        previous = copy;
        previousUs = us;
    }

    void clear(const char *name, uint32_t copy, uint64_t us) {
        if (copy == previous) close(name, us, "clear");
        previous = first = 0;
    }
};
Pattern bar, band;

uint16_t rgb565(uint32_t p) {
    return ((p >> 8) & 0xf800) | ((p >> 5) & 0x07e0) | ((p >> 3) & 31);
}

uint32_t crc(uint32_t sum, const void *data, unsigned length) {
    const auto bytes = static_cast<const uint8_t *>(data);
    for (unsigned i = 0; i < length; i++) {
        sum ^= bytes[i];
        for (unsigned bit = 0; bit < 8; bit++) sum = (sum >> 1) ^ (sum & 1 ? 0xedb88320u : 0);
    }
    return sum;
}

// The original 144x320 sample grid is independent of the USB resolution.
// ram11 and ram12 have different grey edge intensities, but the same black,
// dim and bright stencil. Reject colour and any change to that stencil.
bool bootLogo(const volatile uint32_t *pixels, unsigned pitch) {
    uint32_t sum = ~0u;
    for (unsigned y = 0; y < 320; y++) {
        auto row = pixels + ((2 * y + 1) * 2480 / 640) * pitch;
        uint8_t mask[144];
        for (unsigned x = 0; x < 144; x++) {
            uint32_t p = row[(2 * x + 1) * 1116 / 288];
            unsigned g = (p >> 10) & 63;
            if (((p >> 19) & 31) != g / 2 || ((p >> 3) & 31) != g / 2) return false;
            mask[x] = !g ? 0 : (g < 32 ? 1 : 2);
        }
        sum = crc(sum, mask, sizeof(mask));
    }
    return ~sum == 0xd0ea7d82u;
}

// A short row is a sequence of LE16 (length, pixel) pairs. Send literal
// pixels when runs would take as many bytes as the original row or more.
unsigned encode(const uint16_t *row, uint16_t *out) {
    unsigned n = 0;
    for (unsigned x = 0; x < width;) {
        unsigned start = x++;
        while (x < width && row[x] == row[start]) x++;
        if (n + 2 >= width) return width;
        out[n++] = (uint16_t)(x - start);
        out[n++] = row[start];
    }
    return n;
}

enum class SendResult { Paused, Complete, Failed };

#ifdef NX769J_RESIDENT_IO
// This is the converted staging image. It is never a GOP readback or a
// panel latch. The copy thread fills one slot and the CDC worker drains it.
// Its lifetime is independent of the twelve full captures.
constexpr unsigned miniWidth = 144, miniHeight = 320;
struct Mini {
    uint64_t us, started, attempt, store;
    uint32_t sequence, copy, ready;
    unsigned row;
    bool retry;
    uint16_t rows[miniHeight][miniWidth];
    char line[96 + miniWidth * 4];
};
Mini *mini;

// Idle, published or filling. Both producers are nonblocking. The worker
// alone consumes published rows and releases the slot after transmission.
bool claimMini() {
    uint32_t idle = 0;
    return __atomic_compare_exchange_n(&mini->ready, &idle, 2u, false, __ATOMIC_ACQUIRE, __ATOMIC_RELAXED);
}

void sampleMiniRow(unsigned y, const uint32_t *pixels) {
    const auto row = pixels + ((2 * y + 1) * height / (2 * miniHeight)) * width;
    for (unsigned x = 0; x < miniWidth; ++x)
        mini->rows[y][x] = rgb565(row[(2 * x + 1) * width / (2 * miniWidth)]);
}

bool fillMini(const uint32_t *pixels, uint32_t copy, uint64_t store) {
    if (!claimMini()) return false;
    const uint64_t now = deviceUs();
    bool valid = store != mini->store && (!mini->sequence || now - mini->started >= 4000000ULL)
        && !interactionBusy();
    for (unsigned y = 0; valid && y < miniHeight; ++y) {
        if (!(y & 15u) && interactionBusy()) valid = false;
        else if (pixels) sampleMiniRow(y, pixels);
        else valid = nx769j_mini_read(store, &copy, y, sampleMiniRow);
    }
    if (valid) {
        uint64_t ns = 0;
        absolutetime_to_nanoseconds(store, &ns);
        mini->us = ns / 1000;
        mini->started = mini->attempt = now;
        mini->retry = false;
        mini->store = store;
        mini->copy = copy;
        mini->row = 0;
        ++mini->sequence;
        __atomic_store_n(&mini->ready, 1, __ATOMIC_RELEASE);
        return true;
    }
    __atomic_store_n(&mini->ready, 0, __ATOMIC_RELEASE);
    return false;
}

bool sendMini() {
    if (!mini) return false;
    if (!__atomic_load_n(&mini->ready, __ATOMIC_ACQUIRE)) {
        const auto store = nx769j_mini_pending();
        if (store && !interactionBusy()) fillMini(nullptr, 0, store);
    }
    if (__atomic_load_n(&mini->ready, __ATOMIC_ACQUIRE) != 1) return false;
    // Keep ownership of the complete cached pixels across one restart.
    // A fresh store takes priority even during the retry. Retrying never
    // advances the capture clock or reads the staging target again.
    const uint64_t now = deviceUs();
    const bool expired = now - mini->attempt > 3000000ULL;
    if ((expired && mini->retry) ||
        ((expired || mini->retry) && nx769j_mini_pending() > mini->store)) {
        __atomic_store_n(&mini->ready, 0, __ATOMIC_RELEASE);
        return false;
    }
    if (interactionBusy()) return false;
    if (expired) {
        if (now - mini->started < 4000000ULL) return false;
        mini->retry = true;
        mini->attempt = now;
        mini->row = 0;
        ++mini->sequence;
    }
    const unsigned y = mini->row;
    const uint32_t header[] = {mini->sequence, mini->copy, uint32_t(mini->us),
        uint32_t(mini->us >> 32), y, 1, miniWidth, miniHeight};
    const auto bytes = reinterpret_cast<const uint8_t *>(mini->rows[y]);
    const unsigned size = sizeof(mini->rows[y]);
    uint32_t sum = ~crc(crc(~0u, header, sizeof(header)), bytes, size);
    auto line = mini->line;
    int n = snprintf(line, 96, "\nNX769J MINI V1 %u %u %llu %u %08x ", mini->sequence,
                     mini->copy, (unsigned long long)mini->us, y, sum);
    if (n <= 0 || n >= 96) return false;
    static constexpr char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < size; ++i) {
        line[n++] = digits[bytes[i] >> 4];
        line[n++] = digits[bytes[i] & 15];
    }
    line[n++] = '\n';
    if (interactionBusy() || (mini->retry && nx769j_mini_pending() > mini->store)) return false;
    if (!nx769j_cdc_preview_row(line, unsigned(n))) return false;
    if (++mini->row == miniHeight)
        __atomic_store_n(&mini->ready, 0, __ATOMIC_RELEASE);
    IOSleep(2);
    return true;
}
#endif

SendResult send(const Preview &frame, uint32_t sequence, unsigned &y) {
    static const char hex[] = "0123456789abcdef";
    char *line = queue->line;
    for (; y < height;) {
        if (interactionBusy()) return SendResult::Paused;
#ifdef NX769J_RESIDENT_IO
        // Give a new thumbnail a bounded turn between long V3 rows.
        for (unsigned i = 0; i < 12 && sendMini(); ++i) {}
        if (interactionBusy()) return SendResult::Paused;
#endif
        unsigned end = y + 1;
        while (end < height && !memcmp(frame.rows[y], frame.rows[end], sizeof(frame.rows[y]))) {
            if (!((end - y) & 31u) && interactionBusy()) return SendResult::Paused;
            ++end;
        }
        const uint32_t header[] = {sequence, frame.copy, (uint32_t)frame.us, (uint32_t)(frame.us >> 32),
                                   y, end - y, width, height};
        unsigned words = encode(frame.rows[y], queue->runs);
        const auto pixels = reinterpret_cast<const uint8_t *>(words == width ? frame.rows[y] : queue->runs);
        unsigned size = words * 2;
        uint32_t sum = ~crc(crc(~0u, header, sizeof(header)), pixels, size);
        int n = snprintf(line, 96, "\nNX769J FB V3 %u %u %llu %u %u %08x ", sequence, frame.copy,
                         (unsigned long long)frame.us, y, end - y, sum);
        if (n < 1 || n >= 96) return SendResult::Failed;
        for (unsigned i = 0; i < size; i++) {
            line[n++] = hex[pixels[i] >> 4];
            line[n++] = hex[pixels[i] & 15];
        }
        line[n++] = '\n';
        // Only this worker may retry a busy mailbox. Console and panic
        // writers never wait. Do not duplicate a successfully published row.
#ifdef NX769J_RESIDENT_IO
        // CPU1 credit updates every 50 ms. Yield to the outer loop and
        // retain the first unsent row through backpressure or reconnect.
        if (interactionBusy() || !nx769j_cdc_preview_row(line, (unsigned)n)) return SendResult::Paused;
#else
        for (unsigned attempt = 0;; ++attempt) {
            if (interactionBusy()) return SendResult::Paused;
            if (nx769j_cdc_preview_row(line, (unsigned)n)) break;
            if (attempt == 7) return SendResult::Failed;
            IOSleep(1);
        }
#endif
        // Leave room for kernel messages, watchdog ACKs and recovery traffic.
        y = end;
        IOSleep(1 + (unsigned)n / 384);
    }
    return SendResult::Complete;
}

void worker(void *, wait_result_t) {
    uint32_t i = queue ? 0 : limit;
    unsigned row = 0;
    uint64_t start = mach_absolute_time();
    for (;;) {
#ifdef NX769J_RESIDENT_IO
        if (sendMini()) {
            // Account for this turn in the heartbeat at the end of the loop.
        } else
#endif
        if (i < limit && __atomic_load_n(&produced, __ATOMIC_ACQUIRE) != i) {
            const auto result = send(queue->frames[i & 1], i + 1, row);
            if (result == SendResult::Paused) {
                // Retain the frame and the first unsent row. Return to the
                // outer loop so a long gesture run still gets status reports.
                IOSleep(25);
            } else {
                if (result == SendResult::Failed) printf("NX769J GOP incomplete=%u\n", i + 1);
                row = 0;
                __atomic_store_n(&consumed, ++i, __ATOMIC_RELEASE);
                if (i == limit) {
                    // The last release publication was the producer's final access.
                    IOFreeData(queue, sizeof(Queue));
                    queue = nullptr;
                }
            }
        } else {
#ifdef NX769J_RESIDENT_IO
            IOSleep(mini ? 100 : (i == limit ? 1000 : 100));
#else
            IOSleep(i == limit ? 1000 : 100);
#endif
        }
        uint64_t elapsed = 0;
        absolutetime_to_nanoseconds(mach_absolute_time() - start, &elapsed);
        if (elapsed >= 10000000000ULL) {
            nx769j_preview_status();
            start = mach_absolute_time();
        }
    }
}

bool requested(const char *arg) {
    unsigned value = 0;
    return PE_parse_boot_argn(arg, &value, sizeof(value)) && value == 1;
}
} // namespace

extern "C" void nx769j_preview_start(void) {
    if (!requested("nx769j-fb") || !requested("nx769j-cdc-early") || !requested("nx769j-cdc-wd")) return;
    thread_t thread = THREAD_NULL;
#ifndef NX769J_RESIDENT_IO
    // Normal RAM boots need logo classification and CDC status only.
    // Full-screen readback runs synchronously on the display work loop.
    bootOnly = !requested("nx769j-fb-preview");
#endif
    if (!bootOnly && !requested("nx769j-fb-timing")) queue = static_cast<Queue *>(IOMallocZeroData(sizeof(Queue)));
#ifdef NX769J_RESIDENT_IO
    if (queue) mini = static_cast<Mini *>(IOMallocZeroData(sizeof(Mini)));
#endif
    // The status thread also reports idle periods with no incoming swaps.
    if (kernel_thread_start(worker, nullptr, &thread) == KERN_SUCCESS) {
        thread_deallocate(thread);
    } else {
        if (queue) IOFreeData(queue, sizeof(Queue));
#ifdef NX769J_RESIDENT_IO
        if (mini) IOFreeData(mini, sizeof(Mini));
        mini = nullptr;
#endif
        queue = nullptr;
        printf("NX769J GOP status worker unavailable\n");
    }
    if (queue) printf("NX769J GOP preview=3 %ux%u RGB565 max=%u\n", width, height, limit);
    else {
        produced = limit;
        printf("NX769J GOP preview=0 timing only boot_only=%u\n", (unsigned)bootOnly);
    }
    __atomic_store_n(&enabled, 1, __ATOMIC_RELEASE);
}

#ifdef NX769J_RESIDENT_IO
extern "C" bool nx769j_preview_mini(const uint32_t *pixels, uint32_t copy, uint64_t store) {
    if (!__atomic_load_n(&enabled, __ATOMIC_ACQUIRE) || !mini || !pixels || !copy ||
        (reinterpret_cast<uintptr_t>(pixels) & 3) || !store) return true;
    return fillMini(pixels, copy, store);
}
#endif

// kind 1 is a store-barrier-complete GOP clear, not a CPU surface copy.
// Record it even if the compositor never asks for another frame.
extern "C" void nx769j_preview_blank(uint32_t blanks, uint32_t copy) {
    if (!__atomic_load_n(&enabled, __ATOMIC_ACQUIRE)) return;
    const uint64_t us = deviceUs();
    if (blanks <= 16)
        printf("NX769J GOP blank=%u after_copy=%u us=%llu\n", blanks, copy, (unsigned long long)us);
    bar.clear("bar", copy, us);
    band.clear("band", copy, us);
}

// The copy callback runs after the component's store barrier. Do not sleep,
// enqueue raw pointers or ever wait for a consumer on the display work loop.
// An unknown frame stops drawing permanently. It does not establish UI state.
extern "C" bool nx769j_preview_copy(const volatile uint32_t *pixels, uint32_t w, uint32_t h, uint32_t copy,
                                    uint32_t pitch = width) {
#ifndef NX769J_RESIDENT_IO
    if (bootOnly && __atomic_load_n(&nx769j_console_cdc_only, __ATOMIC_ACQUIRE)) return false;
#endif
    if (!pixels || !__atomic_load_n(&enabled, __ATOMIC_ACQUIRE) || w != width || h != height ||
        pitch < width || pitch > UINT32_MAX / height ||
        !copy || __atomic_exchange_n(&sampling, 1, __ATOMIC_ACQUIRE)) return false;
    // Boot ownership still needs the logo verdict. After handoff a busy
    // frame must not touch GOP memory, even in timing-only mode. Pattern
    // observations resume with a gap in the copy numbers.
    const bool busy = interactionBusy();
    if ((bootOnly || busy) && handedOff) {
        __atomic_store_n(&sampling, 0, __ATOMIC_RELEASE);
        return false;
    }
    const uint64_t us = deviceUs();
    if (!bootOnly && !busy) {
        if (bar.events < 16 || bar.first) bar.observe("bar", brightBar(pixels, pitch), copy, us);
        if (band.events < 48 || band.first) band.observe("band", brightBand(pixels, pitch), copy, us);
    }
    uint32_t index = __atomic_load_n(&produced, __ATOMIC_RELAXED);
    // Decide ownership on every boot copy even when USB has a backlog.
    bool logo = !handedOff && bootLogo(pixels, pitch);
    if (logo) {
        if (!lastLogo) printf("NX769J GOP phase=logo copy=%u us=%llu\n", copy, (unsigned long long)us);
        lastLogo = us;
    } else if (!handedOff) {
        handedOff = true;
        printf("NX769J GOP phase=other copy=%u us=%llu last_logo_us=%llu\n", copy,
               (unsigned long long)us, (unsigned long long)lastLogo);
    }
    // Reserve a sample for the transition and a short follow-up. Intervals
    // are between capture instants, independent of CDC arrival time.
    // RAM45 exhausted five samples before Settings activated. Keep later views
    // through SpringBoard, icon services and the first 120 Hz present windows.
    constexpr uint64_t spacing[limit] = {0, 0, 2, 10, 30, 25, 30, 40, 40, 40, 40, 40};
    if (!busy && index < limit && (!index || !logo) && us >= nextAttempt &&
        us - last >= spacing[index] * 1000000ULL && index - __atomic_load_n(&consumed, __ATOMIC_ACQUIRE) < 2 &&
        !interactionBusy()) {
        Preview &frame = queue->frames[index & 1];
        frame.us = us;
        frame.copy = copy;
        // Both the padded BGRA source and the packed GOP contain 1116 visible pixels.
        for (unsigned y = 0; y < height; y++) {
            // A contact can arrive while reading an idle frame. Stop at
            // the next strip, leaving this unpublished slot producer-owned.
            if ((y & 7u) == 7u && interactionBusy()) {
                __atomic_store_n(&sampling, 0, __ATOMIC_RELEASE);
                return logo;
            }
            const auto row = pixels + y * pitch;
            if (!(reinterpret_cast<uintptr_t>(row) & 7)) {
                using Pair = uint64_t __attribute__((may_alias));
                auto pairs = reinterpret_cast<const volatile Pair *>(row);
                for (unsigned x = 0; x < width; x += 2) {
                    uint64_t p = pairs[x / 2];
                    frame.rows[y][x] = rgb565((uint32_t)p);
                    frame.rows[y][x + 1] = rgb565((uint32_t)(p >> 32));
                }
            } else {
                for (unsigned x = 0; x < width; x++) frame.rows[y][x] = rgb565(row[x]);
            }
        }
        // Throttle repeated static UI reads. Always keep the first other
        // sample even if the new grid missed the pixel that ended logging.
        if (index >= 2 && !memcmp(frame.rows, queue->frames[(index - 1) & 1].rows, sizeof(frame.rows))) {
            nextAttempt = deviceUs() + 500000;
        } else {
            printf("NX769J GOP sample=%u copy=%u us=%llu capture_us=%llu\n", index + 1, copy,
                   (unsigned long long)us, (unsigned long long)(deviceUs() - us));
            last = us;
            __atomic_store_n(&produced, index + 1, __ATOMIC_RELEASE);
        }
    }
    __atomic_store_n(&sampling, 0, __ATOMIC_RELEASE);
    return logo;
}
