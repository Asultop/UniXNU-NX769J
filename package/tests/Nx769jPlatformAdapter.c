// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jDriverManager.h"
#include <pexpert/device_tree.h>
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
extern const struct nx_driver_ops nx769j_driver_ops_platform;
static unsigned nodes[9],affinity, damaged;
int SecureDTLookupEntry(DTEntry parent,const char *path,DTEntry *entry) {
    (void)parent;
    if (!strcmp(path,"/")) {*entry=&nodes[0];return 0;}
    if (strlen(path)==10 && !strncmp(path,"/cpus/cpu",9) && path[9]>='0' && path[9]<='7') {
        if (damaged==3 && path[9]=='7')return -1;
        *entry=&nodes[1+path[9]-'0'];return 0;
    }
    return -1;
}
int SecureDTGetProperty(DTEntry entry,const char *key,const void **out,unsigned *bytes) {
    const unsigned *node=entry;
    const char *value=0;
    if(node==&nodes[0]) {
        if(!strcmp(key,"model"))value=damaged==1 ? "iPhone18,1" : "iPhone17,2";
        if(!strcmp(key,"target-type"))value="D94";
        if(!strcmp(key,"target-sub-type"))value="D94AP";
        if(!strcmp(key,"compatible"))value=damaged==5 ? "nubia,nx789j" : "nubia,nx769j";
    } else {
        if(!strcmp(key,"device_type"))value="cpu";
        if(!strcmp(key,"reg")) {
            affinity=(unsigned)(node-&nodes[1])<<8;
            if(damaged==2)affinity=0;
            *out=&affinity;*bytes=damaged==4 ? 3:4;return 0;
        }
    }
    if(!value)return -1;
    *out=(void *)value;*bytes=(unsigned)strlen(value)+1;return 0;
}
#ifndef NX_DRIVER_PLATFORM_SERVICES_ONLY
int main(void) {
    const struct nx_driver_ops *ops=&nx769j_driver_ops_platform;
    assert(ops->advance(0,NX_DRIVER_PROBE,100)==1);
    for(damaged=1;damaged<=5;++damaged)assert(ops->advance(0,NX_DRIVER_READY,100)==0);
    damaged=0;
    assert(ops->advance(0,NX_DRIVER_POWER,100)==0);
    assert(ops->advance(0,NX_DRIVER_SERVICE,100)==1);
    assert(ops->advance(0,NX_DRIVER_READY,100)==1);
    assert(ops->quiesce(0,NX_DRIVER_READY,100)==1);
    assert(ops->advance(0,NX_DRIVER_PROBE,100)==0);
    puts("platform adapter: actual DT callbacks, foreign identity, affinities, missing CPU and retirement passed");
    return 0;
}
#endif
