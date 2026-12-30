/* SPDX-License-Identifier: MIT */
#ifndef NX769J_EDL_H
#define NX769J_EDL_H
#include <stddef.h>
#include <stdint.h>

struct nx_edl_input {
    char line[48];
    unsigned used, discard;
    uint64_t challenge;
};
enum nx_edl_request { NX_EDL_NONE, NX_EDL_PREPARE, NX_EDL_GO, NX_EDL_ORDERLY };
enum nx_edl_request nx_edl_byte(struct nx_edl_input *input, uint8_t byte);
void nx_edl_hex(char out[16], uint64_t number);

/* All monitor calls are fixed by the board backend. USB only selects EDL. */
struct nx_edl_result { int32_t status; uint64_t value; };
typedef struct nx_edl_result (*nx_edl_call)(uint32_t fid, uint64_t arg1, uint64_t arg2, uint64_t arg3);
const char *nx_edl_reset(nx_edl_call call);
const char *nx_edl_clear_dload(nx_edl_call call);
#endif
