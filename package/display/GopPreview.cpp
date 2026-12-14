// SPDX-License-Identifier: BSD-2-Clause-Patent
// Small post-copy previews for the supervised 24A446 RAM diagnostic image.
// No mapping of user memory and no second USB poller. CPU1 still owns DWC3.
#include <IOKit/IOLib.h>
#include <kern/thread.h>
#include <mach/mach_time.h>
#include <pexpert/pexpert.h>

extern "C" void nx769j_preview_status(void);
extern "C" void nx769j_cdc_console(const char *, unsigned);

namespace {
constexpr unsigned width = 144, height = 320, limit = 5;
struct Preview {
    uint32_t copy;
    uint16_t rows[height][width];
};
// Do not grow the fixed D94AP __DATA interval with image buffers.
constexpr size_t queueBytes = 2 * sizeof(Preview);
Preview *queue;
uint32_t enabled, produced, consumed, sampling;
uint64_t last;

// CRC-32 over sequence, copy, row (three LE32s) and packed LE RGB565.
uint32_t crc(uint32_t sum, const void *data, unsigned length) {
    const auto bytes = static_cast<const uint8_t *>(data);
    for (unsigned i = 0; i < length; i++) {
        sum ^= bytes[i];
        for (unsigned bit = 0; bit < 8; bit++) sum = (sum >> 1) ^ (sum & 1 ? 0xedb88320u : 0);
    }
    return sum;
}

void send(const Preview &frame, uint32_t sequence) {
    static const char hex[] = "0123456789abcdef";
    char line[64 + width * 4];
    for (unsigned y = 0; y < height; y++) {
        const uint32_t header[] = {sequence, frame.copy, y};
        const auto pixels = reinterpret_cast<const uint8_t *>(frame.rows[y]);
        const unsigned size = sizeof(frame.rows[y]);
        uint32_t sum = ~crc(crc(~0u, header, sizeof(header)), pixels, size);
        int n = snprintf(line, 64, "\nNX769J FB %u %u %u %08x ", sequence, frame.copy, y, sum);
        if (n < 1 || n >= 64) return;
        for (unsigned i = 0; i < size; i++) {
            line[n++] = hex[pixels[i] >> 4];
            line[n++] = hex[pixels[i] & 15];
        }
        line[n++] = '\n';
        nx769j_cdc_console(line, (unsigned)n);
        // Leave room for kernel messages, watchdog ACKs and recovery traffic.
        IOSleep(8);
    }
}

void worker(void *, wait_result_t) {
    unsigned idle = 0;
    for (uint32_t i = 0; i < limit; i++) {
        while (__atomic_load_n(&produced, __ATOMIC_ACQUIRE) == i) {
            IOSleep(100);
            if (++idle % 100 == 0) nx769j_preview_status();
        }
        send(queue[i & 1], i + 1);
        __atomic_store_n(&consumed, i + 1, __ATOMIC_RELEASE);
    }
    // The producer published the final copy and will never touch a slot again.
    IOFreeData(queue, queueBytes);
    queue = nullptr;
    thread_terminate(current_thread());
}

bool requested(const char *arg) {
    unsigned value = 0;
    return PE_parse_boot_argn(arg, &value, sizeof(value)) && value == 1;
}
} // namespace

extern "C" void nx769j_preview_start(void) {
    if (!requested("nx769j-fb") || !requested("nx769j-cdc-early") || !requested("nx769j-cdc-wd")) return;
    thread_t thread = THREAD_NULL;
    queue = static_cast<Preview *>(IOMallocZeroData(queueBytes));
    if (!queue) return;
    if (kernel_thread_start(worker, nullptr, &thread) != KERN_SUCCESS) {
        IOFreeData(queue, queueBytes);
        queue = nullptr;
        return;
    }
    thread_deallocate(thread);
    __atomic_store_n(&enabled, 1, __ATOMIC_RELEASE);
    printf("NX769J GOP preview=1 %ux%u RGB565 max=%u\n", width, height, limit);
}

// The copy callback runs after the component's store barrier. Do not sleep,
// enqueue raw pointers or ever wait for a consumer on the display work loop.
extern "C" void nx769j_preview_copy(const volatile uint32_t *pixels, uint32_t w, uint32_t h, uint32_t copy) {
    if (!__atomic_load_n(&enabled, __ATOMIC_ACQUIRE) || w != 1116 || h != 2480 ||
        !copy || __atomic_exchange_n(&sampling, 1, __ATOMIC_ACQUIRE)) return;
    uint32_t index = __atomic_load_n(&produced, __ATOMIC_RELAXED);
    uint64_t now = mach_absolute_time(), elapsed = 0;
    absolutetime_to_nanoseconds(now - last, &elapsed);
    if (index < limit && index - __atomic_load_n(&consumed, __ATOMIC_ACQUIRE) < 2 &&
        (index < 2 || elapsed >= 10000000000ULL)) {
        Preview &frame = queue[index & 1];
        frame.copy = copy;
        for (unsigned y = 0; y < height; y++) {
            auto row = pixels + ((2 * y + 1) * h / (2 * height)) * w;
            for (unsigned x = 0; x < width; x++) {
                uint32_t bgr = row[(2 * x + 1) * w / (2 * width)];
                frame.rows[y][x] = ((bgr >> 8) & 0xf800) | ((bgr >> 5) & 0x07e0) | ((bgr >> 3) & 31);
            }
        }
        last = now;
        __atomic_store_n(&produced, index + 1, __ATOMIC_RELEASE);
        if (index + 1 == limit) __atomic_store_n(&enabled, 0, __ATOMIC_RELEASE);
    }
    __atomic_store_n(&sampling, 0, __ATOMIC_RELEASE);
}
