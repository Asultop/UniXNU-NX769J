/* 3rds/UniXNU-sheng@639d6a008625ea9c47c5f1f59cc43bbc1641c5fb:package/BluetoothFirmware.c */
/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include "BluetoothFirmware.h"
#ifdef KERNEL
#include <sys/param.h>
#include <sys/systm.h>
#include <sys/proc.h>
#include <sys/vnode.h>
#include <sys/uio.h>
#include <sys/fcntl.h>
#include <sys/kauth.h>
#include <IOKit/IOLib.h>
#include <pexpert/pexpert.h>
#else
#include <errno.h>
#include <stdbool.h>
#include <string.h>
#endif

static bool hex_digit(char c) {return (c>='0' && c<='9') || (c>='a' && c<='f');}
static bool firmware_name(const char *name) {
    if(!name || strncmp(name,"qca/",4))return false;
    name+=4;
    if(strlen(name)==13 && !strncmp(name,"hmtbtfw",7) && hex_digit(name[7]) && hex_digit(name[8]) &&
        !strcmp(name+9,".tlv"))return true;
    if(strncmp(name,"hmtnv",5) || strlen(name)<11 || !hex_digit(name[5]) || !hex_digit(name[6]))return false;
    if(!strcmp(name+7,".bin"))return true;
    if(name[7]!='.' || name[8]!='b')return false;
    size_t length=strlen(name+9);if(length<2 || length>4)return false;
    for(size_t i=9;name[i];i++)if(!hex_digit(name[i]))return false;
    return true;
}

int nx_bt_firmware_enabled_from_args(unsigned nx_bt, unsigned nx_bt_ro, unsigned bluetooth) {
    return nx_bt == 1 || nx_bt_ro == 1 || bluetooth == 1;
}

#ifdef KERNEL
/* Firmware reads are allowed for the supervised inventory and for an explicit
 * active driver opt-in. Missing or conflicting values stay disabled. */
static bool nx769j_bt_firmware_enabled(void) {
    unsigned active = 0, survey = 0, generic = 0;
    const bool have_active = PE_parse_boot_argn("nx769j-bt", &active, sizeof(active));
    const bool have_survey = PE_parse_boot_argn("nx769j-bt-ro", &survey, sizeof(survey));
    const bool have_generic = PE_parse_boot_argn("bluetooth", &generic, sizeof(generic));
    if ((have_active && active > 1) || (have_survey && survey > 1) || (have_generic && generic > 1)) return false;
    return nx_bt_firmware_enabled_from_args(have_active ? active : 0,
                                            have_survey ? survey : 0,
                                            have_generic ? generic : 0);
}
int sheng_bt_firmware_read(const char *name,uint8_t **data,size_t *size) {
    if(!data || !size)return EINVAL;
    *data=NULL;*size=0;
    if(!firmware_name(name))return ENOENT;
    if(!nx769j_bt_firmware_enabled())return EAGAIN;
    char path[160];snprintf(path,sizeof(path),"%s/%s",SHENG_BT_FIRMWARE_ROOT,name+4);
    vfs_context_t ctx=vfs_context_kernel();vnode_t vp=NULL;
    int error=vnode_open(path,FREAD,0,0,&vp,ctx);uint8_t *buffer=NULL;size_t length=0;
    if(!error) {
        struct vnode_attr va;VATTR_INIT(&va);VATTR_WANTED(&va,va_data_size);
        error=vnode_getattr(vp,&va,ctx);
        if(!error && (vnode_vtype(vp)!=VREG || !va.va_data_size || va.va_data_size>4u*1024*1024))error=EINVAL;
        if(!error) {
            length=(size_t)va.va_data_size;buffer=IOMallocData(length);
            if(!buffer)error=ENOMEM;
            else {
                int resid=0;
                error=vn_rdwr(UIO_READ,vp,(caddr_t)buffer,(int)length,0,UIO_SYSSPACE,IO_NOAUTH,
                    vfs_context_ucred(ctx),&resid,vfs_context_proc(ctx));
                if(!error && resid)error=EIO;
            }
        }
    }
    if(vp)vnode_close(vp,FREAD,ctx);
    if(error){if(buffer)IOFreeData(buffer,length);return error;}
    *data=buffer;*size=length;return 0;
}
void sheng_bt_firmware_release(uint8_t *data,size_t size) {if(data)IOFreeData(data,size);}

/* qbt_platform firmware_get: negative errno on failure, zeroed outputs. */
int nx_bt_firmware_get(void *context,const char *name,const uint8_t **data,size_t *size) {
    (void)context;
    if(!data || !size)return -EINVAL;
    *data=NULL;*size=0;
    uint8_t *bytes=NULL;size_t length=0;
    int error=sheng_bt_firmware_read(name,&bytes,&length);
    if(error)return -error;
    *data=bytes;*size=length;
    return 0;
}
void nx_bt_firmware_put(void *context,const uint8_t *data,size_t size) {
    (void)context;sheng_bt_firmware_release((uint8_t *)data,size);
}
#else
/* Host replay of the qbt_platform callbacks over an in-memory catalog. */
int nx_bt_firmware_get(void *context,const char *name,const uint8_t **data,size_t *size) {
    if(!data || !size)return -EINVAL;
    *data=NULL;*size=0;
    const struct NxBtCatalog *catalog=(const struct NxBtCatalog *)context;
    if(!catalog || !catalog->files)return -EAGAIN;
    if(!firmware_name(name))return -ENOENT;
    const struct NxBtFirmware *found=NULL;
    for(size_t i=0;i<catalog->count;++i) {
        const struct NxBtFirmware *file=&catalog->files[i];
        if(!file->request)return -EINVAL;
        if(strcmp(file->request,name))continue;
        if(found || !file->data || file->size<5 || file->size>4u*1024*1024)return -EINVAL;
        found=file;
    }
    if(!found)return -ENOENT;
    *data=found->data;*size=found->size;
    return 0;
}
void nx_bt_firmware_put(void *context,const uint8_t *data,size_t size) {
    (void)context;(void)data;(void)size;
}
#endif
