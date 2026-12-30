// SPDX-License-Identifier: MIT
// Included only in the pinned Resident subr_prf.c. BSD holds its existing
// log lock across the timestamp and the following formatted body. Neither
// console_write() nor log_putc() acquires or touches this staging area.
extern void nx769j_cdc_console(const char *, unsigned);
static struct {
    unsigned used;
    char bytes[512];
} nx_cdc_line;

static void
nx_cdc_flush_locked(void)
{
    if (nx_cdc_line.used) {
        nx769j_cdc_console(nx_cdc_line.bytes, nx_cdc_line.used);
        nx_cdc_line.used = 0;
    }
}

static void
nx_cdc_byte_locked(char byte)
{
    nx_cdc_line.bytes[nx_cdc_line.used++] = byte;
    if (byte == '\n' || nx_cdc_line.used == sizeof(nx_cdc_line.bytes)) {
        nx_cdc_flush_locked();
    }
}
