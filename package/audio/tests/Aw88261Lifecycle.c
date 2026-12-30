/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Host-side owner sequencing for the single GENI identity transaction. */
#include "../Nx769jAw88261.h"
#include <assert.h>
#include <stdio.h>

typedef struct {
    unsigned reads, writes;
} Bus;

static uint32_t read_reg(void *context, uint32_t reg)
{
    ++((Bus *)context)->reads;
    if (reg == GENI_FW_REVISION) return GENI_PROTO_I2C << 8;
    if (reg == GENI_RX_FIFO) return 0x1321;
    return reg == GENI_CLK_CFG || reg == GENI_SCL_COUNTERS || reg == GENI_RX_FIFO_STATUS;
}

static void write_reg(void *context, uint32_t reg, uint32_t value)
{
    (void)reg;
    (void)value;
    ++((Bus *)context)->writes;
}

static void busy(Nx769jAw88261Probe *p, uint8_t phase)
{
    Bus *bus = (Bus *)p->bus.io.ctx;
    const unsigned before = bus->reads + bus->writes;
    assert(nx769j_aw88261_probe_begin(p, &p->bus.io, 0x35, NULL) == Nx769jAw88261Failed);
    assert(p->bus.phase == phase && p->state == Nx769jAw88261Pending && p->address == 0x34);
    assert(bus->reads + bus->writes == before);
}

int main(void)
{
    Bus bus = {0};
    GeniIo io = {read_reg, write_reg, &bus};
    GeniIo no_read = {NULL, write_reg, &bus};
    GeniIo no_write = {read_reg, NULL, &bus};
    Nx769jAw88261Probe probe = {0};
    assert(nx769j_aw88261_probe_poll(&probe) == Nx769jAw88261Failed);
    assert(nx769j_aw88261_probe_event(&probe, GENI_M_CMD_DONE) == Nx769jAw88261Failed);
    assert(nx769j_aw88261_probe_timeout(&probe) == Nx769jAw88261Failed);
    probe.bus.io = io;
    assert(nx769j_aw88261_probe_poll(&probe) == Nx769jAw88261Failed);
    assert(nx769j_aw88261_probe_begin(&probe, &no_read, 0x34, NULL) == Nx769jAw88261Failed);
    assert(nx769j_aw88261_probe_begin(&probe, &no_write, 0x34, NULL) == Nx769jAw88261Failed);
    assert(!bus.reads && !bus.writes);
    assert(nx769j_aw88261_probe_begin(&probe, &io, 0x34, NULL) == Nx769jAw88261Pending);
    busy(&probe, GeniTxWait);
    assert(nx769j_aw88261_probe_event(&probe, GENI_M_TX_WATERMARK) == Nx769jAw88261Pending);
    busy(&probe, GeniWriteDone);
    assert(nx769j_aw88261_probe_event(&probe, GENI_M_CMD_DONE) == Nx769jAw88261Pending);
    busy(&probe, GeniReadDone);
    assert(nx769j_aw88261_probe_timeout(&probe) == Nx769jAw88261Pending);
    busy(&probe, GeniCancelling);
    assert(nx769j_aw88261_probe_timeout(&probe) == Nx769jAw88261Pending);
    busy(&probe, GeniAborting);
    assert(nx769j_aw88261_probe_event(&probe, GENI_M_CMD_ABORT) == Nx769jAw88261Failed);
    assert(nx769j_aw88261_probe_begin(&probe, &probe.bus.io, 0x35, NULL) == Nx769jAw88261Pending);
    assert(nx769j_aw88261_probe_event(&probe, GENI_M_TX_WATERMARK | GENI_M_CMD_DONE) == Nx769jAw88261Pending);
    assert(nx769j_aw88261_probe_event(&probe, GENI_M_CMD_DONE) == Nx769jAw88261Supported);
    assert(probe.pid == NX769J_AW88261_PID_2113 && probe.address == 0x35);
    puts("PASS AW88261 idle, incomplete adapter, 5 busy phases and restart after abort");
}
