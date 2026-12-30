// SPDX-License-Identifier: MIT
#include <assert.h>
#include <stdio.h>
#include "../usb/Nx769jFanCutoff.h"
int main(void) {
    volatile uint32_t controls[] = {0x801, 2, 0xaa55};
    volatile uint8_t pad[32] = {0};
    assert(!nx_fan_armed(pad) && !nx_fan_armed(NULL));
    for (int i = 0; i < 4; ++i) {
        assert(!nx_fan_armed(pad));
        pad[4+i] = (uint8_t)(NX_FAN_ARMED >> (8*i));
    }
    assert(nx_fan_armed(pad));
    assert(!nx_fan_cutoff(controls) && controls[1] == 2);
    controls[0] = 0x1ac0;
    assert(nx_fan_cutoff(controls)==1 && !controls[1]);
    assert(nx_fan_cutoff(controls)==0 && controls[2]==0xaa55);
    assert(!nx_fan_cutoff(NULL));
    puts("PASS observer marker, GPIO173-only stop and repeated cutoff");
}
