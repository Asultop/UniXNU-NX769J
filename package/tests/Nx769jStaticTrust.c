// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host fixture. Supply the staged XNU TrustCache headers and the 24A446 bundle.
#include <assert.h>
#include <stdbool.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <setjmp.h>
static jmp_buf rejected;
#define panic(...) longjmp(rejected, 1)
#include "../drivers/Nx769jStaticTrust.inc"

int main(int argc, char **argv) {
    static uint8_t bundle[95012];
    TrustCacheRuntime_t rt = {.allowSecondStaticTC=true, .allowEngineeringTC=true};
    TrustCache_t out[4];
    unsigned checked = 0;
    assert(argc == 2);
    FILE *f = fopen(argv[1],"rb");
    assert(f && fread(bundle,1,sizeof(bundle),f)==sizeof(bundle) && fgetc(f)==EOF);
    fclose(f);
    bundle[90] ^= 1;
    if (!setjmp(rejected)) {
        nx769j_static_verify(bundle,sizeof(bundle));
        abort();
    }
    bundle[90] ^= 1;
    if (setjmp(rejected)) abort();
    nx769j_static_verify(bundle,sizeof(bundle));
    for (unsigned i = 0; i < 4; ++i) {
        uintptr_t start = (uintptr_t)bundle + nx_offsets[i];
        size_t bytes = sizeof(bundle) - nx_offsets[i];
        TCType_t type = i < 2 ? kTCTypeStatic : kTCTypeEngineering;
        assert(mini_tc_loadModule(&rt,type,out+i,start+1,bytes).error == kTCReturnNotPermitted);
        assert(!mini_tc_loadModule(&rt,type,out+i,start,bytes).error);
    }
    assert(!nx769j_static_admit(bundle+44,2));
    nx769j_static_seal();
    memset(bundle,0,sizeof(bundle));
    assert(!nx769j_static_admit(bundle,2));
    for (unsigned i=0; i<4; ++i) {
        const TrustCacheModule2_t *m=(const void *)out[i].module;
        for (unsigned j=0; j<m->numEntries; ++j) {
            const uint8_t *h=m->entries[j].CDHash;
            TrustCacheQueryToken_t token;
            assert(nx769j_static_admit(h,2) && !nx769j_static_admit(h,1));
            assert(nx769j_static_system_code(h,2) == (i < 2));
            assert(!nx769j_static_system_code(h,1));
            assert(!mini_tc_query(&rt,kTCQueryTypeAll,h,&token).error);
            assert(mini_tc_query(&rt,kTCQueryTypeLoadable,h,NULL).error == kTCReturnNotFound);
            ++checked;
        }
    }
    assert(checked==3954);
    assert(mini_tc_load(&rt,0,out,0,0,0,0).error == kTCReturnNotPermitted);
    printf("Checked %u CDHashes and negative cases\n", checked);
    return 0;
}
