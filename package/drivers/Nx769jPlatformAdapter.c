// SPDX-License-Identifier: BSD-2-Clause-Patent
// Platform identity/topology service adapter. No hardware power or CPU_ON work.
#include <pexpert/device_tree.h>
#include "Nx769jDriverManager.h"
static unsigned retired;
static int property(DTEntry node,const char *key,const char *expected) {
    const void *value=0; unsigned bytes=0, i=0;
    if (SecureDTGetProperty(node,key,&value,&bytes)!=kSuccess || !value) return 0;
    while (expected[i]) { if (i>=bytes || ((const char *)value)[i]!=expected[i]) return 0; ++i; }
    return bytes==i+1 && !((const char *)value)[i];
}
static int inspect(void) {
    DTEntry root=0,cpu=0;
    unsigned i;
    char path[]="/cpus/cpu0";
    if (SecureDTLookupEntry(0,"/",&root)!=kSuccess ||
        !property(root,"model","iPhone17,2") || !property(root,"target-type","D94") ||
        !property(root,"target-sub-type","D94AP")) return 0;
    const void *compatible=0;
    unsigned compatible_bytes=0,at=0,found=0;
    if (SecureDTGetProperty(root,"compatible",&compatible,&compatible_bytes)!=kSuccess ||
        !compatible || !compatible_bytes || compatible_bytes>4096) return 0;
    while (at<compatible_bytes) {
        static const char expected[]="nubia,nx769j";
        const uint8_t *list=compatible;
        unsigned start=at,j=0;
        while (at<compatible_bytes && list[at]) ++at;
        if (at==compatible_bytes) return 0;
        if (at-start==sizeof(expected)-1) {
            while (j<sizeof(expected)-1 && list[start+j]==(uint8_t)expected[j]) ++j;
            if (j==sizeof(expected)-1) found=1;
        }
        ++at;
    }
    if (!found) return 0;
    for (i=0;i<8;++i) {
        const void *value=0; unsigned bytes=0;
        path[9]=(char)('0'+i);
        if (SecureDTLookupEntry(0,path,&cpu)!=kSuccess || !property(cpu,"device_type","cpu") ||
            SecureDTGetProperty(cpu,"reg",&value,&bytes)!=kSuccess || !value || bytes!=4) return 0;
        const uint8_t *p=value;
        uint32_t affinity=(uint32_t)p[0]|(uint32_t)p[1]<<8|(uint32_t)p[2]<<16|(uint32_t)p[3]<<24;
        if (affinity!=(i<<8)) return 0;
    }
    return 1;
}
static int advance(void *context,unsigned stage,uint64_t deadline) {
    (void)context; (void)deadline;
    if (retired || (stage!=NX_DRIVER_PROBE && stage!=NX_DRIVER_SERVICE && stage!=NX_DRIVER_READY)) return 0;
    return inspect();
}
static int quiesce(void *context,unsigned stage,uint64_t deadline) {
    (void)context; (void)stage; (void)deadline;
    // This adapter only read immutable DT properties and owns no DMA/threads.
    retired=1;
    return 1;
}
#ifdef NX769J_PACK_MODULE
int nx769j_pack_platform_advance(void *context,unsigned stage,uint64_t deadline) {
    return advance(context,stage,deadline);
}
int nx769j_pack_platform_quiesce(void *context,unsigned stage,uint64_t deadline) {
    return quiesce(context,stage,deadline);
}
#else
const struct nx_driver_ops nx769j_driver_ops_platform={advance,quiesce,0};
#endif
