// SPDX-License-Identifier: BSD-2-Clause-Patent
// CPU1 owns DWC3 and CPU2 boots XNU. Native UFS may release CPU0 through PSCI.
#pragma once
#include <Protocol/BlockIo.h>
#include <Protocol/PartitionInfo.h>
#include <Protocol/DevicePath.h>
#include "../../package/drivers/Nx769jResident.h"
#define NX_RESIDENT_FULLSCREEN 1
#include "../../package/usb/Nx769jBootLog.h"
#ifdef NX_LOADER_FAST_RESIDENT
#include "Nx769jLoaderProgress.h"
static struct nx_loader_progress nx_progress;
#endif
#define NX769J_OBSERVER_USB_STATUS 1
#include "../../package/usb/Nx769jEarlyConsole.h"
#include "../early-cdc/Handoff.h"
#include "ResidentBinding.h"
#include "iso_font.c"
extern void nx769j_secondary(void);

static int bytes_equal(const void *a,const void *b,UINTN n) {
    const UINT8 *x=a,*y=b;
    for (UINTN i=0;i<n;++i) if (x[i]!=y[i]) return 0;
    return 1;
}
int memcmp(const void *a,const void *b,size_t bytes) {
    const UINT8 *x=a,*y=b;
    for (size_t i=0;i<bytes;++i) if (x[i]!=y[i]) return (int)x[i]-(int)y[i];
    return 0;
}
static int resident_members(const struct nx_xnup_directory *d) {
    if (d->count!=sizeof(nx_members)/sizeof(nx_members[0])) return 0;
    for (UINTN i=0;i<d->count;++i) {
        const struct nx_xnup_entry *item=nx_xnup_find(d,nx_members[i].name);
        UINT32 crc;
        if (!item || item->size!=nx_members[i].size ||
            EFI_ERROR(nx_loader_crc32(System->BootServices,item->data,item->size,&crc)) ||
            crc!=nx_members[i].crc) return 0;
    }
    return 1;
}
#ifdef NX_LOADER_XNU_UFS
// Only the pinned RAM FAT is expected on this FD. Refuse direct ownership
// if DXE has published any physical storage that could still issue DMA.
static int ram_volume_only(void) {
    EFI_BOOT_SERVICES *bs=System->BootServices;
    EFI_GUID block=EFI_BLOCK_IO_PROTOCOL_GUID, path=EFI_DEVICE_PATH_PROTOCOL_GUID;
    EFI_GUID ram={0xbe200aa3,0x80db,0x4fe2,{0xa2,0x51,0x10,0xd1,0xa1,0x45,0x27,0xa0}};
    EFI_HANDLE *handles=NULL;
    UINTN count=0;
    if (EFI_ERROR(bs->LocateHandleBuffer(ByProtocol,&block,NULL,&count,&handles))) return 0;
    int ok=count==1;
    if (ok) {
        EFI_BLOCK_IO_PROTOCOL *io=NULL;
        VENDOR_DEVICE_PATH *v=NULL;
        ok=!EFI_ERROR(bs->HandleProtocol(handles[0],&block,(VOID **)&io)) &&
            io && io->Media && io->Media->ReadOnly && io->Media->MediaPresent &&
            io->Media->BlockSize==512 &&
#ifdef NX_LOADER_VENDOR_XNUP
            io->Media->LastBlock==NX_FAT_LEGACY/512-1 &&
#else
            io->Media->LastBlock==262143 &&
#endif
            !EFI_ERROR(bs->HandleProtocol(handles[0],&path,(VOID **)&v)) && v &&
            v->Header.Type==HARDWARE_DEVICE_PATH && v->Header.SubType==HW_VENDOR_DP &&
            v->Header.Length[0]==sizeof(*v) && !v->Header.Length[1] &&
            bytes_equal(&v->Guid,&ram,sizeof(ram));
    }
    bs->FreePool(handles);
    return ok;
}
#else
static int resident_lun0(EFI_HANDLE handle) {
    EFI_GUID path_guid=EFI_DEVICE_PATH_PROTOCOL_GUID;
    EFI_DEVICE_PATH_PROTOCOL *node=NULL;
    if (EFI_ERROR(System->BootServices->HandleProtocol(handle,&path_guid,(VOID **)&node))) return 0;
    for (unsigned i=0;node && i<32;++i) {
        UINTN n=node->Length[0]+256u*node->Length[1];
        if (n<4 || n>512 || node->Type==END_DEVICE_PATH_TYPE) return 0;
        if (node->Type==MESSAGING_DEVICE_PATH && node->SubType==MSG_UFS_DP)
            return n==sizeof(UFS_DEVICE_PATH) && ((UFS_DEVICE_PATH *)node)->Lun==0;
        node=(EFI_DEVICE_PATH_PROTOCOL *)((UINT8 *)node+n);
    }
    return 0;
}
static EFI_BLOCK_IO_PROTOCOL *resident_disk(void) {
    EFI_BOOT_SERVICES *bs=System->BootServices;
    EFI_GUID part_guid=EFI_PARTITION_INFO_PROTOCOL_GUID;
    EFI_GUID block_guid=EFI_BLOCK_IO_PROTOCOL_GUID;
    EFI_HANDLE *handles=NULL;
    EFI_BLOCK_IO_PROTOCOL *disk=NULL;
    UINTN count=0;
    if (EFI_ERROR(bs->LocateHandleBuffer(ByProtocol,&part_guid,NULL,&count,&handles))) return NULL;
    for (UINTN i=0;i<count;++i) {
        EFI_PARTITION_INFO_PROTOCOL *p=NULL;
        EFI_BLOCK_IO_PROTOCOL *io=NULL;
        if (EFI_ERROR(bs->HandleProtocol(handles[i],&part_guid,(VOID **)&p)) ||
            !p || p->Type!=PARTITION_TYPE_GPT ||
            !bytes_equal(p->Info.Gpt.PartitionName,L"unixnu",sizeof(L"unixnu")) ||
            p->Info.Gpt.StartingLBA!=NX_UNIXNU_FIRST ||
            p->Info.Gpt.EndingLBA!=NX_UNIXNU_FIRST+NX_UNIXNU_BLOCKS-1 ||
            !resident_lun0(handles[i])) continue;
        if (disk || EFI_ERROR(bs->HandleProtocol(handles[i],&block_guid,(VOID **)&io)) ||
            !io || !io->ReadBlocks || !io->Media || !io->Media->MediaPresent ||
            !io->Media->LogicalPartition || io->Media->RemovableMedia ||
            io->Media->BlockSize!=NX_BLOCK_BYTES || io->Media->LastBlock!=NX_UNIXNU_BLOCKS-1 ||
            io->Media->IoAlign>4096 || (io->Media->IoAlign&(io->Media->IoAlign-1))) {
            disk=NULL;break;
        }
        disk=io;
    }
    bs->FreePool(handles);
    return disk;
}
#endif
static uint64_t ticks(void) {
    uint64_t t;
    __asm__ volatile("isb\nmrs %0,cntvct_el0":"=r"(t));
    return t;
}
static int64_t psci(uint64_t fn,uint64_t target,uint64_t pc,uint64_t arg) {
    register uint64_t x0 __asm__("x0")=fn,x1 __asm__("x1")=target;
    register uint64_t x2 __asm__("x2")=pc,x3 __asm__("x3")=arg;
    __asm__ volatile("dsb sy\nsmc #0\nisb":"+r"(x0),"+r"(x1),"+r"(x2),"+r"(x3)::
        "x4","x5","x6","x7","x8","x9","x10","x11","x12","x13","x14","x15","x16","x17","memory","cc");
    return (int64_t)x0;
}
static void clean_pages(uint64_t at,uint64_t bytes) {
    uint64_t ctr;
    __asm__ volatile("mrs %0,ctr_el0":"=r"(ctr));
    uint64_t line=4ULL<<((ctr>>16)&15);
    for (uint64_t p=at&~(line-1);p<at+bytes;p+=line)
        __asm__ volatile("dc civac,%0"::"r"(p):"memory");
    __asm__ volatile("dsb sy\nic ialluis\ndsb sy\nisb":::"memory");
}
static unsigned drawn,position,marked;
static struct nx_boot_log logbook;
static void mark_line(unsigned i) {
    static const char *const marks[32]={
        [3]="start_first_cpu",[4]="early vectors",[5]="kernel base",
        [6]="bootstrap tables",[7]="TCR installed",[8]="TTBR installed",
        [9]="enabling MMU",[10]="MMU enabled",[11]="entering arm_init",
        [12]="arm_init",[13]="image rebased",[14]="early platform",
        [15]="kernel_startup_bootstrap returned",[16]="arm_vm_init returned",
        [17]="platform ready",[18]="kernel_bootstrap_thread",
        [19]="static_if_init",[20]="static_if keys linked",
        [27]="SecureDTInit returned",[28]="machine identified",
        [29]="bootstrap tables exhausted",[30]="panic",[31]="early exception"
    };
    char prefix[]="XNU 00  ";
    prefix[4]=(char)('0'+i/10);prefix[5]=(char)('0'+i%10);
    if (logbook.length) nx_log_byte(&logbook,'\n');
    for (const char *p=prefix;*p;++p) nx_log_byte(&logbook,*p);
    if (marks[i]) for (const char *p=marks[i];*p;++p) nx_log_byte(&logbook,*p);
    nx_log_byte(&logbook,'\n');
}
static unsigned boot_stage, boot_fault;
static void paint(const struct nx_boot_video *video,const char *title) {
    if (video->base!=0xe3940000ULL || video->width!=NX_BOOT_WIDTH ||
        video->height!=NX_BOOT_HEIGHT || video->rowbytes!=4464 || video->depth!=32) return;
#ifdef NX_LOADER_FAST_RESIDENT
    uint64_t before=ticks();
#endif
    if (drawn==logbook.serial || boot_fault) nx_boot_line(&logbook,title);
    volatile uint32_t *pixels=(volatile uint32_t *)(UINTN)video->base;
    for (unsigned y=0;y<NX_BOOT_HEIGHT;++y) {
#ifdef NX_LOADER_FAST_RESIDENT
        if (!nx_loader_dirty_row(y,drawn,logbook.serial,boot_stage,boot_fault)) continue;
        ++nx_progress.rows;
#endif
        nx_boot_row(pixels+y*NX_BOOT_WIDTH,iso_font,&logbook,y,title,boot_stage,boot_fault);
    }
    __asm__ volatile("dsb sy":::"memory");
#ifdef NX_LOADER_FAST_RESIDENT
    nx_progress.paint_ticks+=ticks()-before;
    ++nx_progress.draws;
#endif
    drawn=logbook.serial;
}
static void screen_log(struct nx_resident_page *page,struct nx_early_console *m,
                       const struct nx_boot_video *video) {
    for (unsigned i=3;i<32;++i) {
        if (!(marked&(1u<<i)) && __atomic_load_n(&m->reached[i],__ATOMIC_ACQUIRE)) {
            marked|=1u<<i;
            mark_line(i);
        }
    }
    unsigned head=__atomic_load_n(&m->head,__ATOMIC_ACQUIRE);
    if (head-position>NX_EARLY_BYTES/2) {
        position=head-NX_EARLY_BYTES/2;logbook.skip=1;logbook.length=0;
    }
    while (position!=head) nx_log_byte(&logbook,m->text[position++&(NX_EARLY_BYTES-1)]);
    if ((marked&0xc0000000u) && logbook.length) nx_log_byte(&logbook,'\n');
    if (drawn!=logbook.serial) {
        paint(video,"NX769J   RESIDENT XNU   |   CPU2   |   CDC CPU1");
        __atomic_add_fetch(&page->paints,1,__ATOMIC_RELEASE);
    }
}
#ifndef NX_LOADER_XNU_UFS
static void serve_read(struct nx_resident_page *page,EFI_BLOCK_IO_PROTOCOL *disk,
                       UINT32 media_id,void *buffer,uint32_t *last) {
    uint32_t seq=__atomic_load_n(&page->request,__ATOMIC_ACQUIRE);
    if (seq==*last) return;
    uint32_t count=page->count;
    uint64_t block=page->lba;
    page->status=1;
    // The EFI bounce buffer never comes from an XNU-supplied pointer.
    if (seq && seq==*last+1 && count && count<=NX_READ_BLOCKS &&
        block<=NX_UNIXNU_BLOCKS-count && disk->Media && disk->Media->MediaPresent &&
        disk->Media->MediaId==media_id && disk->Media->BlockSize==NX_BLOCK_BYTES &&
        disk->Media->LastBlock==NX_UNIXNU_BLOCKS-1 &&
        disk->ReadBlocks(disk,media_id,block,count*NX_BLOCK_BYTES,buffer)==EFI_SUCCESS) {
        memcpy(page->data,buffer,count*NX_BLOCK_BYTES);
        page->status=0;
    }
    *last=seq;
    __atomic_store_n(&page->answer,seq,__ATOMIC_RELEASE);
    __asm__ volatile("dsb sy\nsev":::"memory");
}
#endif
static EFI_STATUS resident_start(struct nx_boot_args *args,uint64_t entry) {
    EFI_BOOT_SERVICES *bs=System->BootServices;
    EFI_PHYSICAL_ADDRESS region=0xd7cbffff,buffer=0;
    const uint64_t base=args->physical_base;
    struct nx_boot_video video=args->video;
    struct nx_resident_page *page=(void *)(UINTN)(base+NX_PAGE_OFFSET);
    struct nx_early_console *mail=(void *)(UINTN)(base+NX_CONSOLE_OFFSET);
    uint64_t cpu,hz;
    __asm__ volatile("mrs %0,mpidr_el1\nmrs %1,cntfrq_el0":"=r"(cpu),"=r"(hz));
    if ((cpu&0xffffff) || !hz || page->magic!=NX_SERVICE_MAGIC || page->version!=1 ||
        page->size!=sizeof(*page) || page->request || page->answer || page->online || page->stop ||
        mail->magic!=NX_EARLY_MAGIC || mail->owner || mail->head ||
        video.base!=0xe3940000ULL || video.width!=1116 || video.height!=2480 ||
        video.depth!=32 || video.rowbytes!=4464) return EFI_UNSUPPORTED;
#ifdef NX_LOADER_XNU_UFS
    fv_step("12 CHECK RAM FAT ONLY FOR XNU UFS");
    if (!ram_volume_only()) return EFI_NOT_READY;
#else
    fv_step("12 FIND UFS LUN0 UNIXNU");
    paint(&video,"NX769J   EFI   |   SEARCHING FOR UNIXNU ON UFS");
    EFI_BLOCK_IO_PROTOCOL *disk=resident_disk();
    if (!disk) {paint(&video,"NX769J   EFI   |   NO UNIQUE UFS LUN0 UNIXNU");return EFI_NOT_FOUND;}
    UINT32 id=disk->Media->MediaId;
#endif
    fv_step("13 CPU1 CPU2 AVAILABILITY");
    if (psci(0xc4000004,0x100,0,0)!=1 || psci(0xc4000004,0x200,0,0)!=1) {
        paint(&video,"NX769J   EFI   |   CPU1 OR CPU2 NOT AVAILABLE");
        return EFI_NOT_READY;
    }
    fv_step("14 OBSERVER MEMORY");
    EFI_STATUS status;
#ifndef NX_LOADER_XNU_UFS
    status=bs->AllocatePages(AllocateAnyPages,EfiLoaderData,NX_READ_BLOCKS,&buffer);
    if (EFI_ERROR(status)) return status;
#endif
    status=bs->AllocatePages(AllocateMaxAddress,EfiLoaderCode,NX_DIAG_PAGES,&region);
    if (EFI_ERROR(status)) goto free_buffer;
    if (region<0xb8000000 || !identity_range(region,NX_DIAG_PAGES*4096) ||
        !identity_range((UINTN)nx769j_secondary,64)) {status=EFI_UNSUPPORTED;goto free_region;}
    struct nx_diag_handoff *h=(void *)(UINTN)region;
    memset(h,0,NX_DIAG_PAGES*4096);
    h->mailbox=(UINTN)mail;h->kernel_watchdog=1;
    memcpy(h->log,"NX769J resident loader 24A446\r\n",sizeof("NX769J resident loader 24A446\r\n"));
    memcpy((void *)(UINTN)(region+NX_DIAG_HEADER),nx_observer,sizeof(nx_observer));
    mail->owner=NX_EARLY_OWNER;
    page->base=base;page->span=args->memory_size;page->actual=args->memory_size_actual;
    page->blocks=NX_UNIXNU_BLOCKS;
#ifdef NX_LOADER_XNU_UFS
    page->online=2;
#else
    page->online=1;
#endif
    // The launch record follows boot_args within its reserved page.
    nx_memory_u64((uint8_t *)args+sizeof(*args),entry);
    clean_pages(base,args->top_of_kernel_data-base);
    clean_pages(region,NX_DIAG_PAGES*4096);
    clean_pages((UINTN)nx769j_secondary,64);
    fv_step("15 START CPU1 CDC");
    paint(&video,"NX769J   EFI   |   STARTING CPU1 CDC");
#ifdef NX_LOADER_FAST_RESIDENT
    nx_loader_report(h->log,sizeof(h->log),&nx_progress,ticks(),hz);
    clean_pages(region,NX_DIAG_HEADER);
#endif
    if (psci(0xc4000003,0x100,region+NX_DIAG_HEADER,0)) {status=EFI_DEVICE_ERROR;goto free_region;}
    // After CPU_ON the observer owns USB and the watchdog. Never release its
    // allocations, reuse the kernel window or re-enter the EFI menu on failure.
    uint64_t start=ticks();
    do {
        __asm__ volatile("dc ivac,%0\ndsb sy"::"r"(h):"memory");
        if (h->ready==NX_DIAG_COOKIE) break;
    } while (ticks()-start<3*hz);
    if (h->ready!=NX_DIAG_COOKIE) {
        char title[]="NX769J   CDC TIMEOUT   STAGE 00000000";
        UINT32 stage=h->stage;
        for (unsigned i=0;i<8;++i) title[sizeof(title)-2-i]="0123456789ABCDEF"[(stage>>(4*i))&15];
        boot_fault=1;paint(&video,title);
        goto parked;
    }
#ifdef NX_LOADER_RELEASE_CPU0
#ifndef NX_LOADER_XNU_UFS
#error CPU0 release requires exclusive XNU UFS
#endif
    if(page->online!=2 || page->request || page->answer) goto parked;
    page->cpu0_release_requested=1;
    clean_pages((UINTN)page,4096);
#endif
    boot_stage=16;
    paint(&video,"NX769J   EFI   |   STARTING XNU ON CPU2");
#ifdef NX_LOADER_RELEASE_CPU0
    // This is the final EFI framebuffer write. A released CPU0 cannot
    // acknowledge the first held frame later from the service loop.
    __atomic_store_n(&page->display_ack,1,__ATOMIC_RELEASE);
    clean_pages((UINTN)page,4096);
#endif
    if (psci(0xc4000003,0x200,(UINTN)nx769j_secondary,(UINTN)args)) {
        boot_fault=1;paint(&video,"NX769J   PSCI CPU2 FAILED");goto parked;
    }
#ifdef NX_LOADER_RELEASE_CPU0
    // CPU1 has acknowledged the watchdog and CPU2 owns all storage. No EFI
    // service or screen loop may run on CPU0 after this request. Retain every
    // firmware allocation. XNU can later restart CPU0 with its own PSCI entry.
    __asm__ volatile("dsb sy\nisb":::"memory");
    page->cpu0_off_failed=(int32_t)psci(0x84000002,0,0,0);
    clean_pages((UINTN)page,4096);
    goto parked;
#endif
    uint64_t next=ticks();
#ifndef NX_LOADER_XNU_UFS
    uint32_t last=0;
#endif
    for (;;) {
        if (__atomic_load_n(&page->stop,__ATOMIC_ACQUIRE) || mail->reached[30] || mail->reached[31]) {
            screen_log(page,mail,&video);
            paint(&video,page->stop ? "NX769J   XNU QUIESCED" : "NX769J   XNU PANIC / EXCEPTION");
            break;
        }
#ifndef NX_LOADER_XNU_UFS
        serve_read(page,disk,id,(void *)(UINTN)buffer,&last);
#endif
        // Acknowledge only between paints. The panic path above can still
        // reclaim the display after normal boot logging has stopped.
        if (__atomic_load_n(&page->display_request,__ATOMIC_ACQUIRE)) {
            if (!__atomic_load_n(&page->display_ack,__ATOMIC_RELAXED)) {
                __asm__ volatile("dsb sy":::"memory");
                __atomic_store_n(&page->display_ack,1,__ATOMIC_RELEASE);
            }
        } else if (ticks()>=next) { screen_log(page,mail,&video);next=ticks()+hz/12; }
        __asm__ volatile("yield":::"memory");
    }
parked:
    for (;;) __asm__ volatile("wfe");
free_region:
    bs->FreePages(region,NX_DIAG_PAGES);
free_buffer:
    if (buffer) bs->FreePages(buffer,NX_READ_BLOCKS);
    return status;
}
