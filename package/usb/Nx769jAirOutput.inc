// SPDX-License-Identifier: MIT
// The sole caller is the orderly worker after the matched EDL challenge.
// Keep the USB owner, preview state, heartbeat and shutdown receipt intact.
extern const uint8_t *nx769j_air_entry(unsigned, unsigned *);
extern void nx769j_air_stats(unsigned [6]);

struct nx_air_stream {
    uint64_t hz, start;
    uint32_t generation;
};

static int
nx_air_send(const struct nx_air_stream *s, const char *line, unsigned bytes)
{
    const uint32_t required = NX_OBSERVER_USB_LIVE | NX_OBSERVER_USB_CONFIGURED |
        NX_OBSERVER_USB_DTR | NX_OBSERVER_USB_XNU_WD | NX_OBSERVER_USB_EDL;
    const unsigned limit = NX_EARLY_BYTES / 2;
    if (!bytes || bytes > 256) return 0;
    for (;;) {
        uint64_t now = counter_ticks();
        if (now < s->start || now - s->start >= 7 * s->hz || !observer_active() ||
            !__atomic_load_n(&cdc_heartbeat_running, __ATOMIC_ACQUIRE) ||
            nx769j_cdc_mailbox.heartbeat == NX_WD_TRIP) return 0;
        struct nx_observer_usb_status u;
        if (nx769j_cdc_observer_status(&u)) {
            if (u.rx_generation != s->generation || (u.state & required) != required ||
                (u.state & NX_OBSERVER_USB_FAILED) || u.error) return 0;
            if (u.sample_ticks >= s->start && now >= u.sample_ticks &&
                now - u.sample_ticks <= s->hz / 10 &&
                !__atomic_exchange_n(&early_writer, 1, __ATOMIC_ACQUIRE)) {
                uint32_t head = __atomic_load_n(&nx769j_cdc_mailbox.head, __ATOMIC_RELAXED);
                int room = head - u.console_tail <= limit - bytes &&
                    counter_ticks() - u.sample_ticks <= s->hz / 10;
                if (room) early_publish_locked(line, bytes);
                __atomic_store_n(&early_writer, 0, __ATOMIC_RELEASE);
                if (room) return 1;
            }
        }
        IOSleep(2);
    }
}

static unsigned
nx_air_hex(char *line, int used, const uint8_t *src, unsigned n)
{
    static const char hex[] = "0123456789abcdef";
    if (used <= 0 || used > 62 || n > 96) return 0;
    for (unsigned i = 0; i < n; ++i) {
        line[used++] = hex[src[i] >> 4];
        line[used++] = hex[src[i] & 15];
    }
    line[used++] = '\r';
    line[used++] = '\n';
    return (unsigned)used;
}

static void
nx_air_output(void)
{
    struct nx_observer_usb_status u;
    int enabled = 0;
    struct nx_air_stream s;
    if (!PE_parse_boot_argn("nx-air", &enabled, sizeof(enabled)) || enabled != 1 ||
        !(nx769j_ufs_shutdown_state() & NX_UFS_SHADOW) ||
        !nx769j_cdc_observer_status(&u)) return;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(s.hz));
    if (!s.hz || s.hz > UINT32_MAX) return;
    s.start = counter_ticks();
    s.generation = u.rx_generation;
    char line[256];
    unsigned counts[6], sent = 0, bytes = 0;
    nx769j_air_stats(counts);
    int used = snprintf(line, sizeof(line), "\r\nNX769J AIR eligible=%u/%u/%u/%u/%u/%u\r\n",
        counts[0], counts[1], counts[2], counts[3], counts[4], counts[5]);
    if (!nx_air_send(&s, line, (unsigned)used)) return;
    for (unsigned id = 1; id <= 32; ++id) {
        unsigned n = 0;
        const uint8_t *data = nx769j_air_entry(id - 1, &n);
        if (!data || n <= 757 || n > 65536 || n > 524288 - bytes) continue;
        used = snprintf(line, sizeof(line), "\r\nNX769J AIRB i=%u k=", id);
        if (used <= 0 || used > 40) return;
        nx_air_hex(line, used, data + 64, 32);
        used += 64;
        used += snprintf(line + used, sizeof(line) - used, " n=%u\r\n", n);
        if (!nx_air_send(&s, line, (unsigned)used)) return;
        for (unsigned off = 0; off < n; off += 96) {
            unsigned span = n - off > 96 ? 96 : n - off;
            used = snprintf(line, sizeof(line), "\r\nNX769J AIRD i=%u o=%u v=", id, off);
            if (!nx_air_send(&s, line, nx_air_hex(line, used, data + off, span))) return;
        }
        used = snprintf(line, sizeof(line), "\r\nNX769J AIRE i=%u\r\n", id);
        if (!nx_air_send(&s, line, (unsigned)used)) return;
        sent++;
        bytes += n;
    }
    used = snprintf(line, sizeof(line), "\r\nNX769J AIR end sent=%u bytes=%u\r\n", sent, bytes);
    (void)nx_air_send(&s, line, (unsigned)used);
}
