// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jUfsAdapter.h"
namespace nx769j_ufs_adapter {
#ifdef NX769J_RESIDENT_IO
#include "../drivers/Nx769jResident.h"
extern "C" struct nx_resident_page nx769j_resident_page;
extern "C" int nx769j_resident_publish(void);
extern "C" int nx769j_resident_ufs_open(void);
extern "C" int nx769j_resident_disk_stop(void);
extern "C" int nx769j_resident_read(uint64_t,unsigned,void *);
extern "C" int nx769j_resident_verify_manifest(const uint8_t *);
extern "C" int printf(const char *,...);
static uint8_t manifest[NX_BLOCK_BYTES];
static bool verified, serving;
static int advance(void *,unsigned stage,uint64_t) {
    const auto &page=nx769j_resident_page;
    if (stage==NX_DRIVER_PROBE)
        return page.magic==NX_SERVICE_MAGIC && page.version==1 && page.size==sizeof(page);
    if (stage==NX_DRIVER_CONTROLLER) return page.online==2 && page.blocks==NX_UNIXNU_BLOCKS && nx769j_resident_ufs_open();
    if (stage==NX_DRIVER_PROTOCOL) {
        verified=nx769j_resident_read(0,1,manifest)==0 && nx769j_resident_verify_manifest(manifest);
        printf("NX769J XNU unixnu read-only manifest=%u\n",unsigned(verified));
        return verified;
    }
    if (stage==NX_DRIVER_SERVICE) return (serving=verified && nx769j_resident_publish());
    return stage==NX_DRIVER_READY && serving;
}
static int quiesce(void *,unsigned,uint64_t) {
    serving=false;
    return nx769j_resident_disk_stop() &&
        __atomic_load_n(&nx769j_resident_page.answer,__ATOMIC_ACQUIRE)==nx769j_resident_page.request;
}
#ifdef NX769J_PACK_MODULE
extern "C" int nx769j_pack_storage_advance(void *context,unsigned stage,uint64_t deadline) {
    return advance(context,stage,deadline);
}
extern "C" int nx769j_pack_storage_quiesce(void *context,unsigned stage,uint64_t deadline) {
    return quiesce(context,stage,deadline);
}
#else
extern "C" const struct nx_driver_ops nx769j_driver_ops_storage={advance,quiesce,0};
#endif
#else
static State *active;
static int advance(void *, unsigned stage, uint64_t deadline) {
    (void)deadline;
    if (!active || active->retired) return 0;
    if (stage==NX_DRIVER_PROBE) { if(active->probed)return 0; active->probed=true; return 1; }
    if (!active->probed) return 0;
    if (stage==NX_DRIVER_POWER) return 0;
    if (stage==NX_DRIVER_CONTROLLER) {
        if (!active->backend->controller || !active->backend->idle || active->backend->controller(active->backend->context)!=ControllerBase || !active->backend->idle(active->backend->context)) return 0;
        TransferList uefi= {}, loader=active->backend->loaderList(active->backend->context);
        if (!active->backend->captureUefiList(active->backend->context,uefi) || !uefi.low || !uefi.slots || !loader.low || uefi.low==loader.low) return 0;
        if (!active->backend->programLoaderList(active->backend->context,loader) || !active->backend->listIsLoader(active->backend->context,loader)) { active->poisoned=true; return 0; }
        active->armed=true; return 1;
    }
    if (stage==NX_DRIVER_PROTOCOL) return active->armed && !active->poisoned;
    if (stage==NX_DRIVER_SERVICE) { active->published=active->armed&&!active->poisoned; return active->published; }
    if (stage==NX_DRIVER_READY) return ready(active);
    return 0;
}
static int quiesce(void *, unsigned, uint64_t) {
    if (!active || !active->armed) return 1;
    if (!active->backend->idle(active->backend->context)) { active->poisoned=true; return 0; }
    TransferList uefi={};
    if (!active->backend->captureUefiList(active->backend->context,uefi) || !active->backend->restoreUefiList(active->backend->context,uefi) || !active->backend->listIsUefi(active->backend->context,uefi)) { active->poisoned=true; return 0; }
    active->armed=false; active->published=false; active->retired=true; return 1;
}
#ifdef NX769J_PACK_MODULE
extern "C" int nx769j_pack_storage_advance(void *context,unsigned stage,uint64_t deadline) {
    return advance(context,stage,deadline);
}
extern "C" int nx769j_pack_storage_quiesce(void *context,unsigned stage,uint64_t deadline) {
    return quiesce(context,stage,deadline);
}
#else
extern "C" const struct nx_driver_ops nx769j_driver_ops_storage={advance,quiesce,0};
#endif
int initialize(State *state,Backend *backend) { if(!state||!backend||!backend->controller||!backend->idle||!backend->captureUefiList||!backend->loaderList||!backend->programLoaderList||!backend->listIsLoader||!backend->listIsUefi||!backend->restoreUefiList||!backend->generation)return 0; *state={backend,false,false,false,false,false};active=state;return 1; }
#ifndef NX769J_PACK_MODULE
const struct nx_driver_ops &operations(){return nx769j_driver_ops_storage;}
#endif
bool ready(const State *state){return state&&state->published&&state->armed&&!state->retired&&!state->poisoned;}
bool poisoned(const State *state){return state&&state->poisoned;}
#endif
}
