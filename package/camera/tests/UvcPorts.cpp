// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../Nx769jUvc.h"
#include <cassert>
#include <cstring>

int main()
{
    for (unsigned mask = 0; mask < 4; ++mask) {
        const auto ports = nx769j::uvcPorts(mask & 1, mask & 2);
        assert(ports.count == (mask & 1) + (mask >> 1));
        if (mask & 1) assert(ports.camera[1] == kOpdCamRear);
        if (mask & 2) assert(ports.camera[ports.count] == kOpdCamFront);
        for (unsigned fail = 0; fail <= 2; ++fail) {
            unsigned calls = 0;
            auto load = [&](const char *name) {
                ++calls;
                assert(!strcmp(name, calls == 1 ? "com.apple.driver.usb.AppleUSBCommon"
                                               : "com.apple.iokit.IOUSBHostFamily"));
                return calls == fail ? -42 : 0;
            };
            int32_t status = 0;
            const auto stage = nx769j::prepareUvc(ports, load, status);
            assert(stage == (!mask ? 93 : fail ? 93 + fail : 0));
            assert(calls == (!mask ? 0 : fail ? fail : 2));
            assert(status == (mask && fail ? -42 : 0));
        }
    }
}
