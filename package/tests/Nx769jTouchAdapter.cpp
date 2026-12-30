// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jDriverManager.h"
#include "../touch/GoodixBus.h"
#include "../touch/GoodixDigitizer.h"
#include <assert.h>
#include <stdio.h>
extern const struct nx_driver_ops nx769j_driver_ops_touch;
static unsigned started,stopped,ready,polls;
extern "C" void nx769j_touch_start(void) { ++started;ready=1;polls=7; }
extern "C" int nx769j_touch_ready(void) { return ready; }
extern "C" uint32_t nx769j_touch_polls(void) { return polls; }
extern "C" void nx769j_touch_stop(void) { ++stopped;ready=0; }
int main() {
    const struct nx_driver_ops *ops=&nx769j_driver_ops_touch;
    assert(ops->advance(0,NX_DRIVER_PROBE,100)==1);
    assert(ops->advance(0,NX_DRIVER_PROBE,100)==0);
    assert(ops->advance(0,NX_DRIVER_POWER,100)==0);
    assert(ops->advance(0,NX_DRIVER_CONTROLLER,100)==1 && started==1);
    assert(ops->advance(0,NX_DRIVER_PROTOCOL,100)==1);
    assert(ops->advance(0,NX_DRIVER_SERVICE,100)==1);
    assert(ops->advance(0,NX_DRIVER_READY,100)==1);
    assert(ops->quiesce(0,NX_DRIVER_READY,100)==1 && stopped==1);
    assert(ops->advance(0,NX_DRIVER_PROBE,100)==0);
    puts("touch adapter: GT9916R pin contract, staged backend admission, ready publication and retirement passed");
}
