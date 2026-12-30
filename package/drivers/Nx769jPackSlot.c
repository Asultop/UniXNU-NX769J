// SPDX-License-Identifier: BSD-2-Clause-Patent
// Fixed kernel image slots filled by ResidentLoader from the vendor_boot pack
// before the standalone kernel starts. The slots are not adapter code.
#include <stdint.h>
#include "Nx769jDriverManager.h"
__attribute__((section("__TEXT_EXEC,__pack_text"),used,aligned(16384)))
const unsigned char nx769j_pack_text_slot[NX_PACK_TEXT_BYTES] = {0};
__attribute__((section("__DATA,__pack_data"),used,aligned(16384)))
unsigned char nx769j_pack_data_slot[NX_PACK_DATA_BYTES] = {0};
