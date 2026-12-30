/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "Nx769jAw88261.h"

int nx769j_aw88261_address_valid(uint8_t address)
{
    return address == NX769J_AW88261_BOTTOM_LEFT || address == NX769J_AW88261_TOP_RIGHT;
}

int nx769j_aw88261_supported_pid(uint16_t pid)
{
    return pid == NX769J_AW88261_PID_2113 || pid == NX769J_AW88261_PID_2013;
}

uint16_t nx769j_aw88261_decode_pid(uint32_t fifo_word)
{
    const uint16_t little = (uint16_t)fifo_word;
    return (uint16_t)((little << 8) | (little >> 8));
}

static int finish(Nx769jAw88261Probe *probe)
{
    probe->pid = nx769j_aw88261_decode_pid(probe->bus.rx);
    probe->state = nx769j_aw88261_supported_pid(probe->pid) ?
                   Nx769jAw88261Supported : Nx769jAw88261Unsupported;
    return probe->state;
}

static int classify(Nx769jAw88261Probe *probe, int result)
{
    if (result == GeniPending) return Nx769jAw88261Pending;
    if (result == GeniFailed) {
        probe->state = Nx769jAw88261Failed;
        return probe->state;
    }
    return finish(probe);
}

static int state(const Nx769jAw88261Probe *probe)
{
    if (!probe) return Nx769jAw88261Failed;
    if (probe->state != Nx769jAw88261Pending) return probe->state;
    // Pending is encoded as zero. A zeroed object has no bus transaction.
    if (!geni_i2c_busy(&probe->bus) || !probe->bus.io.read || !probe->bus.io.write)
        return Nx769jAw88261Failed;
    return Nx769jAw88261Pending;
}

int nx769j_aw88261_probe_begin(Nx769jAw88261Probe *probe, const GeniIo *io,
                               uint8_t address, uint32_t *config)
{
    // Preserve a live owner through both cancel and abort acknowledgement.
    if (!probe || geni_i2c_busy(&probe->bus)) return Nx769jAw88261Failed;
    GeniIo bus;
    if (io) bus = *io;
    for (unsigned i = 0; i < sizeof(*probe); ++i) ((uint8_t *)probe)[i] = 0;
    probe->state = Nx769jAw88261Failed;
    if (!io || !bus.read || !bus.write || !nx769j_aw88261_address_valid(address)) return probe->state;
    if (geni_i2c_prepare(&probe->bus, &bus, address, config) != 0) return probe->state;
    const uint8_t id_register = NX769J_AW88261_REG_ID;
    if (geni_i2c_start_read_bytes(&probe->bus, &id_register, 1, 2) != 0) return probe->state;
    probe->address = address;
    probe->state = Nx769jAw88261Pending;
    return probe->state;
}

int nx769j_aw88261_probe_event(Nx769jAw88261Probe *probe, uint32_t status)
{
    const int current = state(probe);
    if (current != Nx769jAw88261Pending) return current;
    return classify(probe, geni_i2c_event(&probe->bus, status));
}

int nx769j_aw88261_probe_poll(Nx769jAw88261Probe *probe)
{
    const int current = state(probe);
    if (current != Nx769jAw88261Pending) return current;
    return classify(probe, geni_i2c_poll(&probe->bus));
}

int nx769j_aw88261_probe_timeout(Nx769jAw88261Probe *probe)
{
    const int current = state(probe);
    if (current != Nx769jAw88261Pending) return current;
    return classify(probe, geni_i2c_timeout(&probe->bus));
}
