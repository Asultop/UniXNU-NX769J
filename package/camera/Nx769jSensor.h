// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include <stddef.h>
#if defined(KERNEL)
#include <sys/errno.h>
#else
#include <errno.h>
#endif
#include "Nx769jCameraTables.h"

namespace nx769j {

struct PowerPlan { const PowerStep *up, *down; unsigned count; };

template<class Apply>
inline bool power(bool rear, bool on, Apply apply)
{
    const PowerPlan plan = rear ? PowerPlan{rearUp, rearDown, 6} : PowerPlan{frontUp, frontDown, 5};
    unsigned touched = 0;
    if (on) {
        for (unsigned i = 0; i < plan.count; ++i) {
            const auto &step = plan.up[i];
            touched |= 1u << step.code;
            if (!apply(step)) break;
            if (i + 1 == plan.count) return true;
        }
    }
    bool ok = !on;
    for (unsigned i = 0; i < plan.count; ++i) {
        const auto &step = plan.down[i];
        if ((!on || (touched & (1u << step.code))) && !apply(step)) ok = false;
    }
    return ok;
}

// QCOM cam_cci_core.c packs the command in byte zero. Address and register
// data are MSB first on the wire. A byte write consumes just one FIFO word.
inline unsigned packWrite(const CamRegWrite &r, uint32_t (&words)[2])
{
    if (r.addr > 0xffffu || (r.dataBytes != 1 && r.dataBytes != 2) ||
        r.val >= (1u << (8u * r.dataBytes))) return 0;
    words[0] = 9u | ((2u + r.dataBytes) << 4) | ((r.addr >> 8) << 8) |
               ((r.addr & 0xffu) << 16) | ((r.val >> (8u * (r.dataBytes - 1u))) << 24);
    words[1] = r.dataBytes == 2 ? r.val & 0xffu : 0u;
    return r.dataBytes;
}

struct Probe {
    uint32_t id;
    uint32_t irq;
    int32_t rc;
};

template<class Read>
inline Probe probe(const CamSensor &sensor, Read read)
{
    uint8_t bytes[2] = {};
    Probe result = {};
    result.rc = read(sensor, sensor.idRegister, bytes, 2, &result.irq);
    if (!result.rc) {
        result.id = (uint32_t(bytes[0]) << 8) | bytes[1];
        if (result.id != sensor.chipId) result.rc = -ENODEV;
    }
    return result;
}

template<size_t N, class Write>
inline int writeTable(const CamSensor &sensor, const CamRegWrite (&table)[N], Write write)
{
    for (const auto &entry : table) {
        int rc = write(sensor, entry);
        if (rc) return rc;
    }
    return 0;
}

// Every capture has its own power cycle. A previous successful probe never
// authorizes a new program, even when the selected camera is unchanged.
template<class Read, class Write>
inline int start(bool rear, Probe &identity, Read read, Write write)
{
    const CamSensor &sensor = rear ? kRearSensor : kFrontSensor;
    identity = probe(sensor, read);
    if (identity.rc) return identity.rc;
    int rc = rear ? writeTable(sensor, kSc1320csInit, write)
                  : writeTable(sensor, kSc820csInit, write);
    if (rc) return rc;
    rc = rear ? writeTable(sensor, kSc1320csMode1920x1080, write)
              : writeTable(sensor, kSc820csMode1632x1224, write);
    if (rc) return rc;
    return rear ? writeTable(sensor, kSc1320csStreamOn, write)
                : writeTable(sensor, kSc820csStreamOn, write);
}

template<class Write>
inline int stop(bool rear, Write write)
{
    return rear ? writeTable(kRearSensor, kSc1320csStreamOff, write)
                : writeTable(kFrontSensor, kSc820csStreamOff, write);
}

} // namespace nx769j
