// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

// Local UniPro attributes only. The boot owner runs this once before either
// root window is published. Keep device writes, DME_SET and peer commands out.
struct NxUfsLink {
    enum Status : unsigned { Complete, Refused, Busy, ReadFailed, Timeout, Fault };
    unsigned count = 0, code = 0;
    uint32_t values[6] = {};

    template<class Io>
    Status sample(Io &io, uint32_t fatal) {
        // PA_Active{Tx,Rx}DataLanes, PA_{Tx,Rx}Gear, PA_HSSeries, PA_PWRMode.
        constexpr uint32_t attrs[] = {0x1560, 0x1580, 0x1568, 0x1583, 0x156a, 0x1571};
        constexpr unsigned done = 1u << 10;
        *this = {};
        for (uint32_t attr : attrs) {
            // Use a permitted transfer to bring the link out of auto-hibernate.
            if (!io.wake()) return ReadFailed;
            if (io.read(0x24) || io.read(0x58) || io.read(0x78)) return Busy;
            if (!io.wait(0x30, 8)) return Busy;
            if (io.read(0x20) & fatal) return Fault;
            io.write(0x20, done);
            if (io.read(0x20) & (done | fatal)) return Fault;
            io.write(0x94, attr << 16);
            io.write(0x98, 0);
            io.write(0x9c, 0);
            io.write(0x90, 1);  // DME_GET, selector zero
            if (!io.wait(0x20, done)) return Timeout;
            if (io.read(0x20) & fatal) return Fault;
            code = io.read(0x98) & 255;
            if (!code) values[count++] = io.read(0x9c);
            io.write(0x20, done);
            if (io.read(0x20) & (done | fatal)) return Fault;
            if (code) return Refused;
        }
        return Complete;
    }
};
