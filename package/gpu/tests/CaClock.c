// SPDX-License-Identifier: BSD-2-Clause-Patent
// Replay the observation hooks with a deterministic 19.2 MHz host clock.
#define NXCD_HOST 1
#define MK_TIMER_CRITICAL 1
#include <assert.h>
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

static uint64_t now, token;
static uint32_t gesture;
static _Thread_local const char *process;
static _Thread_local uint64_t identity;
static _Thread_local bool presenter;
static void *current_task(void) { return (void *)(uintptr_t)1; }
static void *get_bsdtask_info(void *p) { return p; }
static const char *proc_name_address(void *p) { assert(p); return process; }
static bool nx769j_is_current_presenter(void) { return presenter; }
static uint64_t get_task_uniqueid(void *p) { assert(p); return identity; }
static uint32_t nx769j_ui_trace_active(void) { return gesture; }
static uint64_t mach_absolute_time(void) { return now; }
static void absolutetime_to_nanoseconds(uint64_t t, uint64_t *ns) { *ns = t*625/12; }
#include "Nx769jCaClock.inc"

static void caller(unsigned role)
{
    process = role ? "backboardd" : "SpringBoard";
    identity = 100 + role;
    presenter = true;
}

static void open_window(void)
{
    token += NXCD_LIMIT*2;
    now = token + 5;
    gesture++;
    nx769j_clock_open(token, gesture);
    assert(nxcd.token == token);
}

static void close_window(void)
{
    uint64_t t = nx769j_clock_stop();
    nx769j_clock_close(t, token, gesture, token + NXCD_LIMIT, 15, token + 300000, 200000);
}

static uint16_t arm(uint64_t at, uint64_t due)
{
    struct nxcd_caller c = nxcd_who(MK_TIMER_CRITICAL, 0);
    assert(c.token && nxcd_enter(c.token));
    return nxcd_record(c, at, due);
}

static void dispatch(uint16_t tag, enum nxcd_result state, uint64_t at)
{
    assert(nxcd_transition(tag, NXCD_DISPATCHING, 0));
    assert(nxcd_transition(tag, state, at));
}

static void *writer(void *arg)
{
    uintptr_t who = (uintptr_t)arg;
    caller(who % 2);
    for (unsigned j = 0; j < 32; j++) {
        uint64_t a = token + 1000 + who*32 + j;
        uint16_t tag = arm(a, a + 10000);
        assert(tag);
        dispatch(tag, NXCD_SENT, a + 10030);
    }
    return NULL;
}

static void replay(void)
{
    unsigned id, duration, swap, hi, gap, n;
    unsigned long long start;
    while (scanf("%u %llu %u %u %u %u %u", &id, &start, &duration, &swap, &hi, &gap, &n) == 7) {
        gesture = id;
        token = start;
        now = token + 5;
        nx769j_clock_open(token, id);
        assert(nxcd.token == token);
        for (unsigned i = 0; i < n; i++) {
            unsigned role, a, d, f, state;
            assert(scanf("%u %u %u %u %u", &role, &a, &d, &f, &state) == 5);
            caller(role);
            uint16_t tag = arm(token + a, token + d);
            assert(tag);
            if (state == NXCD_CANCEL || state == NXCD_REPLACED) {
                now = token + f;
                nxcd_disarm(&tag, (enum nxcd_result)state);
                assert(!tag);
            } else if (state) {
                dispatch(tag, (enum nxcd_result)state, token + f);
            }
        }
        uint64_t opened = nx769j_clock_stop();
        nx769j_clock_close(opened, token, id, token + duration, swap, token + hi, gap);
    }
    assert(feof(stdin));
}

int main(int argc, char **argv)
{
    if (argc == 2 && !strcmp(argv[1], "replay")) {
        replay();
        return 0;
    }
    caller(1);
    assert(!nxcd_who(1, 0).token);
    open_window();
    assert(nxcd_who(1, 0).token == token);
    assert(!nxcd_who(1, 1).token && !nxcd_who(2, 0).token &&
           !nxcd_who(3, 0).token && !nxcd_who(0, 0).token);
    presenter = false;
    assert(!nxcd_who(1, 0).token);
    process = "SpringBoardX";
    assert(!nxcd_who(1, 0).token);
    caller(0);
    struct nxcd_caller stale = nxcd_who(1, 0);
    uint16_t old = arm(now, UINT64_MAX);
    close_window();

    open_window();
    assert(!nxcd_enter(stale.token));
    assert(!nxcd_transition(old, NXCD_SENT, now));
    assert(!nxcd.count && !nxcd.invalid);
    uint16_t tag = arm(now, now);
    assert(old != tag && tag);
    assert(!nxcd_transition(old, NXCD_SENT, now));
    assert(nxcd.arms[0].result == NXCD_PENDING && !nxcd.invalid);
    dispatch(tag, NXCD_SENT, now + 1);
    assert(!nxcd_transition(tag, NXCD_SENT, now + 2) && nxcd.invalid);
    close_window();

    // A send in progress at close invalidates only its own window. A
    // replacement can be armed during that send and owns a different tag.
    open_window();
    tag = arm(now, now);
    assert(nxcd_transition(tag, NXCD_DISPATCHING, 0));
    assert(!nxcd.writers);
    uint16_t next = arm(now + 1, now + 2);
    assert(next && next != tag);
    dispatch(next, NXCD_BUSY, now + 2);
    close_window();
    open_window();
    assert(!nxcd_transition(tag, NXCD_SENT, now) && !nxcd.invalid);
    assert(arm(now, now));
    identity++;
    assert(!arm(now, now) && nxcd.invalid);
    close_window();
    caller(0);

    open_window();
    assert(nxcd_enter(token));
    close_window();
    nx769j_clock_open(token + 1, gesture);
    assert(!nxcd.token);
    nxcd_leave();
    open_window();
    for (unsigned i = 0; i < NXCD_MAX; i++) assert(arm(now, now));
    assert(!arm(now, now) && nxcd.invalid);
    close_window();
    open_window();
    tag = arm(now, now);
    assert(nxcd_transition(tag, NXCD_DISPATCHING, 0));
    assert(!nxcd_transition(tag, NXCD_SENT, now - 1) && nxcd.invalid);
    close_window();
    open_window();
    assert(arm(now, now));
    gesture++;
    close_window();

    for (unsigned round = 0; round < 24; round++) {
        pthread_t threads[16];
        open_window();
        for (uintptr_t i = 0; i < 16; i++) assert(!pthread_create(&threads[i], NULL, writer, (void *)i));
        for (unsigned i = 0; i < 16; i++) assert(!pthread_join(threads[i], NULL));
        assert(nxcd.count == 512 && !nxcd.invalid && !nxcd.writers);
        unsigned seen = 0;
        for (unsigned i = 0; i < 512; i++) {
            assert(nxcd.arms[i].result == NXCD_SENT && nxcd.arms[i].finish == nxcd.arms[i].due+30);
            seen += nxcd.arms[i].role;
        }
        assert(seen == 256);
        close_window();
    }
    nxcd.base = 65533;
    nxcd.count = 0;
    open_window();
    assert(arm(now, now) == 65534);
    assert(arm(now, now) == 65535);
    assert(!arm(now, now) && nxcd.invalid);
    close_window();
    nx769j_clock_open(token + 1, gesture);
    assert(!nxcd.token);
    return 0;
}
