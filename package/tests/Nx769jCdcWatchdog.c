/* Host lease and TX progress use independent evidence. */
#include <assert.h>
#include <stdio.h>
#include <string.h>
#include "Nx769jCdcWatchdog.h"

static int parse(struct nx_wd_line *line, const char *text)
{
    int accepted = 0;
    while (*text) accepted += nx_wd_byte(line, *text++);
    return accepted;
}

int main(void)
{
    uint64_t deadline = 450;
    uint32_t seen = 0;
    assert(!nx_wd_kernel_step(&deadline, &seen, 0, 100, 10, 0));
    assert(deadline == 450);
    assert(nx_wd_kernel_step(&deadline, &seen, 1, 120, 10, 0));
    assert(deadline == 270 && seen == 1);
    assert(!nx_wd_kernel_step(&deadline, &seen, 1, 250, 10, 0));
    assert(!nx_wd_kernel_step(&deadline, &seen, 2, 270, 10, 0));
    assert(deadline == 270);
    assert(!nx_wd_kernel_step(&deadline, &seen, 2, 265, 10, 1));
    assert(nx_wd_kernel_step(&deadline, &seen, 2, 266, 10, 0));
    assert(!nx_wd_kernel_step(&deadline, &seen, NX_WD_TRIP, 270, 10, 0));
    assert(deadline == 270);
    assert(!nx_wd_kernel_step(&deadline, &seen, 3, 271, 10, 0));

    struct nx_wd w = {0};
    struct nx_wd_line line = {0};
    struct nx_tx_watch tx = {0};
    assert(!nx_wd_enabled(&w) && !nx_wd_feed(&w, 1, 10) && !nx_wd_expired(&w, 500));
    nx_wd_arm(&w, 10, 10);
    assert(nx_wd_enabled(&w) && !nx_wd_expired(&w, 459));
    assert(!nx_wd_feed(&w, 460, 10) && nx_wd_expired(&w, 460));
    assert(nx_wd_expired(&w, 461) && !nx_wd_feed(&w, 459, 10));
    nx_wd_arm(&w, 0, 10);
    for (unsigned t = 30; t <= 900; t += 30) {
        assert(nx_wd_feed(&w, t, 10));
        assert(!nx_wd_expired(&w, t + 29));
    }
    assert(!nx_wd_expired(&w, 1049) && nx_wd_expired(&w, 1050));
    assert(nx_wd_claim(&w) && !nx_wd_claim(&w));
    nx_wd_release(&w);
    assert(nx_wd_claim(&w));
    assert(!parse(&line, "junk NX769J WD FEED deadbeef\nNX769J WD FEED aaaa123\n"
                         "NX769J WD FEED 12345678\r\nNX769J WD FEED ABCD1234\n"
                         "NX769J WD FEED 000000000\nNX769J EDL REQUEST\n"));
    assert(!parse(&line, "NX769J WD FEE"));
    assert(parse(&line, "D deadbeef\n") == 1 && !memcmp(line.token, "deadbeef", 8));
    assert(!nx_tx_stalled(&tx, 1, 10, 0, 0));
    assert(!nx_tx_stalled(&tx, 500, 10, 0, 0));
    assert(!nx_tx_stalled(&tx, 501, 10, 1, 0));
    assert(!nx_tx_stalled(&tx, 530, 10, 1, 1));
    assert(!nx_tx_stalled(&tx, 559, 10, 1, 1));
    assert(nx_tx_stalled(&tx, 560, 10, 1, 1));
    assert(!nx_tx_stalled(&tx, 561, 10, 0, 1));
    puts("PASS watchdog parser, lease, reset exclusion and TX progress");
}
