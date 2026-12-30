// SPDX-License-Identifier: BSD-2-Clause-Patent
// Headroom written by the kernel as each module's ops table after the loader
// copies the module image. Keeping it at the start of the data segment fixes
// the table address for every pack module.
#include <stdint.h>
__attribute__((section("__DATA,__pack_reserved"), used, aligned(16)))
const unsigned char nx_pack_reserved[256] = {0};
