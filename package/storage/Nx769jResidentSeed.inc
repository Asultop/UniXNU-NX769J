// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included in the staged ramfs.c. Import the immutable, sparse 24A446 seed
// before publishing the mount. Only the RAM copy is writable.
#include <miscfs/apfs/apfs_lib.h>
#include <libkern/crypto/sha2.h>
#include "Nx769jSkipSetup.h"
extern int nx769j_resident_seed_bytes(const uint8_t **,uint64_t *);

struct nx_seed_run { uint64_t start, size; const uint8_t *data; };
struct nx_seed_entry {
    struct nx_seed_entry *next, *hash_next;
    struct ramfs_node *node, *parent;
    uint64_t id;
    char name[256];
    char path[512];
};
struct nx_seed {
    struct apfs_nx nx;
    struct apfs_vol vol;
    struct nx_seed_run runs[13];
    struct nx_seed_entry *queue, *seen[1024];
    struct ramfs_node *current;
    char current_path[512];
    unsigned count;
    size_t attrs;
    const uint8_t *wallpaper;
    uint64_t wallpaper_bytes;
};
// R191 RAMFS DBRDISK1 seed. Keep this UUID paired with the packed seed SHA.
static const uint8_t nx_data_uuid[16]={0x61,0xe3,0x74,0x92,0xab,0xb3,0x49,0xd7,
                                      0xb9,0x41,0x3a,0xcf,0x1d,0x38,0x47,0x84};
// On-disk unixnu OwnerData volume. Distinct from the RAMFS seed UUID.
static const uint8_t nx_owner_uuid[16]={0x8b,0x08,0xa1,0x37,0x29,0x02,0x40,0xd5,
                                       0x8d,0xc1,0x44,0xb8,0xf5,0x70,0xab,0xb8};
extern int nx769j_owner_transfer(uint64_t,size_t,void *,int);
int nx769j_owner_validate_apfs(void);
static int nx_owner_read(void *ctx,uint64_t off,void *dst,size_t len) {
    (void)ctx;
    return nx769j_owner_transfer(off,len,dst,0) ? 0 : EIO;
}
int nx769j_owner_validate_apfs(void) {
    static const uint8_t container[16]={0x58,0x70,0xba,0xe7,0x7a,0xd4,0x47,0x82,
                                        0xa1,0xd7,0x9a,0xb4,0x83,0xb9,0x88,0x82};
    struct nx_seed *s=kalloc_type(struct nx_seed,Z_WAITOK|Z_ZERO);
    if (!s) return 0;
    struct apfs_dev dev={.ctx=s,.size=4ULL<<30,.read=nx_owner_read,.read_data=nx_owner_read};
    int opened=!apfs_nx_open(&s->nx,&dev);
    int valid=opened && s->nx.block_size==4096 &&
        s->nx.block_count==1048576 && s->nx.fs_count==1 &&
        !memcmp(s->nx.uuid,container,16) && !apfs_vol_open(&s->nx,0,&s->vol) &&
        s->vol.role==APFS_VOL_ROLE_DATA && !memcmp(s->vol.volume_uuid,nx_owner_uuid,16);
    printf("NX769J OwnerData checkpoint=%llu valid=%d\n",(unsigned long long)s->nx.xid,valid);
    if (opened) apfs_nx_close(&s->nx);
    kfree_type(struct nx_seed,s);
    return valid;
}
static int nx_seed_read(void *ctx,uint64_t off,void *dst,size_t len) {
    struct nx_seed *seed=ctx;
    if (off>(4ULL<<30) || len>(4ULL<<30)-off) return EINVAL;
    bzero(dst,len);
    for (unsigned i=0;i<13;i++) {
        const struct nx_seed_run *r=&seed->runs[i];
        uint64_t start=MAX(off,r->start),end=MIN(off+len,r->start+r->size);
        if (end>start) memcpy((uint8_t *)dst+(start-off),r->data+(start-r->start),end-start);
    }
    return 0;
}
static int nx_seed_child(void *ctx,const char *name,size_t len,uint64_t id,uint8_t type) {
    struct nx_seed *s=ctx;
    (void)type;
    if (!len || len>RAMFS_MAX_NAME || id<=RAMFS_ROOT_INO || strnlen(name,len)!=len ||
        strchr(name,'/') || !strcmp(name,".") || !strcmp(name,"..") || ++s->count>65536) return EINVAL;
    struct nx_seed_entry *item=kalloc_type(struct nx_seed_entry,Z_WAITOK|Z_ZERO);
    if (!item) return ENOMEM;
    memcpy(item->name,name,len);
    if (s->current_path[0])
        snprintf(item->path,sizeof(item->path),"%s/%.*s",s->current_path,(int)len,name);
    else
        snprintf(item->path,sizeof(item->path),"/%.*s",(int)len,name);
    item->id=id;item->parent=s->current;
    item->next=s->queue;s->queue=item;
    return 0;
}
static int nx_seed_attr(void *ctx,const char *name,size_t len,const struct apfs_xattr *value) {
    struct nx_seed *s=ctx;
    // Decompressed contents and symlink targets already have native RAM nodes.
    if (!strcmp(name,"com.apple.decmpfs") || !strcmp(name,"com.apple.fs.symlink")) return 0;
    size_t size=value->data ? value->data_len : value->stream_size;
    if (!len || len>255 || size>RAMFS_MAX_XATTR || size>(64u<<20)-s->attrs) return EINVAL;
    struct ramfs_xattr *xa=kalloc_type(struct ramfs_xattr,Z_WAITOK|Z_ZERO);
    if (!xa) return ENOMEM;
    xa->rx_name=kalloc_data(len+1,Z_WAITOK|Z_NOFAIL);
    memcpy(xa->rx_name,name,len+1);xa->rx_namelen=len;
    xa->rx_size=size;
    if (size) {
        xa->rx_data=kalloc_data(size,Z_WAITOK);
        if (!xa->rx_data) { ramfs_xattr_free(xa);return ENOMEM; }
        size_t got=0;
        if (value->data) memcpy(xa->rx_data,value->data,size);
        else if (apfs_read_stream(&s->vol,value->stream_id,size,0,xa->rx_data,size,&got) || got!=size) {
            ramfs_xattr_free(xa);return EIO;
        }
    }
    TAILQ_INSERT_TAIL(&s->current->rn_xattrs,xa,rx_link);
    s->attrs+=size;
    return 0;
}
static int nx_seed_fill(struct nx_seed *s,struct nx_seed_entry *e,struct ramfs_mount *rm) {
    struct apfs_inode ino;
    if (apfs_inode_get(&s->vol,e->id,&ino)) return EIO;
    struct ramfs_node *node=rm->rm_root;
    if (e->parent) {
        enum vtype type;
        switch (ino.mode&S_IFMT) {
            case S_IFREG:type=VREG;break;
            case S_IFDIR:type=VDIR;break;
            case S_IFLNK:type=VLNK;break;
            default:return ENOTSUP;
        }
        size_t len=strlen(e->name);
        if (ramfs_dir_find(e->parent,e->name,len)) return EINVAL;
        for (struct nx_seed_entry *prior=e->hash_next;prior;prior=prior->hash_next) {
            if (prior->id!=e->id) continue;
            if (type==VDIR || !prior->node || prior->node->rn_type!=type) return EINVAL;
            e->node=prior->node;
            e->node->rn_nlink++;
            ramfs_dir_add(e->parent,ramfs_dirent_alloc(e->name,len),e->node);
            return 0;
        }
        node=ramfs_node_alloc(rm,type,NULL);
        rm->rm_nodes++;
        node->rn_ino=e->id;
        if (e->id>=UINT64_MAX-65536) {ramfs_node_free(node);return EINVAL;}
        rm->rm_next_ino=MAX(rm->rm_next_ino,e->id+1);
        ramfs_hash_insert(rm,node);
        node->rn_nlink=type==VDIR?2:1;
        if (type==VDIR) { node->rn_parent=e->parent;e->parent->rn_nlink++; }
        ramfs_dir_add(e->parent,ramfs_dirent_alloc(e->name,len),node);
    }
    e->node=node;s->current=node;
    strlcpy(s->current_path,e->path,sizeof(s->current_path));
    node->rn_mode=ino.mode&ALLPERMS;node->rn_uid=ino.owner;node->rn_gid=ino.group;
    node->rn_bsdflags=ino.bsd_flags&~UF_COMPRESSED;
    // The seed comes from an older OS. These service-owned stores are
    // migrated by 24A446 itself; importing their old files makes terminusd's
    // migration state inconsistent and triggers a libtrace trap. Keep the
    // directories, marker files, and 24A446-created writes, but start these
    // two stores empty.
    bool transient_store = (strncmp(e->path,"/db/diagnostics/",16)==0 ||
                            strncmp(e->path,"/db/uuidtext/",14)==0 ||
                            strnstr(e->path,"LaunchServices",sizeof(e->path)) ||
                            strnstr(e->path,"applicationState",sizeof(e->path)) ||
                            strnstr(e->path,"FrontBoard",sizeof(e->path)) ||
                            strnstr(e->path,"iconservices",sizeof(e->path)));
    if (node->rn_type == VREG && transient_store) {
        return 0;
    }
    int error=apfs_xattr_list(&s->vol,e->id,nx_seed_attr,s);
    if (error) return error;
    if (node->rn_type==VDIR) return apfs_readdir(&s->vol,e->id,nx_seed_child,s);
    if (node->rn_type==VLNK) {
        size_t n=0;
        char *tmp=kalloc_data(MAXPATHLEN,Z_WAITOK);
        if (!tmp) return ENOMEM;
        error=apfs_readlink(&s->vol,e->id,tmp,MAXPATHLEN-1,&n);
        if (!error && n>0 && n<MAXPATHLEN) {
            node->rn_size=n;
            node->rn_target=kalloc_data(n+1,Z_WAITOK|Z_NOFAIL);
            memcpy(node->rn_target,tmp,n);node->rn_target[n]=0;
        } else error=EINVAL;
        kfree_data(tmp,MAXPATHLEN);
        return error;
    }
    uint64_t size;
    if (apfs_inode_size(&s->vol,&ino,&size) || size>rm->rm_max_pages*PAGE_SIZE) return EINVAL;
    // Import runs before publication, outside rm_lock. Reserve the whole
    // file with the same waiting allocation used by normal RAMFS writes.
    const uint64_t pages=(size+PAGE_SIZE-1)/PAGE_SIZE;
    if (rm->rm_pages>rm->rm_max_pages || pages>rm->rm_max_pages-rm->rm_pages) return ENOSPC;
    if (pages) {
        ramfs_reserve_slots(rm,node,pages-1);
        if (node->rn_nslots<pages) return ENOMEM;
    }
    for (uint64_t at=0;at<size;at+=PAGE_SIZE) {
        size_t got=0,want=MIN((uint64_t)PAGE_SIZE,size-at);
        void *page=ramfs_page_alloc(true);
        if (!page) return ENOMEM;
        error=apfs_read_file(&s->vol,&ino,NULL,at,page,want,&got);
        if (error || got!=want) {ramfs_page_free(page);return EIO;}
        node->rn_pages[at/PAGE_SIZE]=page;node->rn_nalloc++;rm->rm_pages++;
        os_atomic_inc(&ramfs_pages_in_use,relaxed);
        node->rn_size=at+want;
    }
    return 0;
}
static int nx_seed_init(struct nx_seed *s,struct ramfs_mount *rm) {
    const uint8_t *p=NULL;
    uint64_t bytes=0;
    if (!nx769j_resident_seed_bytes(&p,&bytes) || bytes<32) return EINVAL;
    // DBRDISK1 stores the number of non-zero extents in its header. Older
    // Resident seeds happened to use 13 extents, but a fresh sparse 4 GiB
    // seed can legitimately use fewer; reject only malformed/out-of-range
    // counts and leave the unused run slots zeroed for nx_seed_read().
    uint32_t version=0,page=0;
    uint64_t logical=0,run_count=0;
    memcpy(&version,p+8,4); memcpy(&page,p+12,4);
    memcpy(&logical,p+16,8); memcpy(&run_count,p+24,8);
    if (version!=1 || page!=4096 || logical!=(4ULL<<30) || !run_count || run_count>13 ||
        bytes<32+run_count*16) return EINVAL;
    uint64_t cursor=32+run_count*16,previous=0;
    for (unsigned i=0;i<(unsigned)run_count;i++) {
        struct nx_seed_run *run=&s->runs[i];
        memcpy(&run->start,p+32+16*i,8);
        memcpy(&run->size,p+40+16*i,8);
        if (!run->size || run->start<previous || (run->start|run->size)&4095 ||
            run->start>(4ULL<<30) || run->size>(4ULL<<30)-run->start ||
            run->size>bytes-cursor) return EINVAL;
        run->data=p+cursor;cursor+=run->size;previous=run->start+run->size;
    }
    if (cursor>bytes) return EINVAL;
    if (cursor<bytes) {
        s->wallpaper=p+cursor;
        s->wallpaper_bytes=bytes-cursor;
    }
    struct apfs_dev dev={.ctx=s,.size=4ULL<<30,.read=nx_seed_read,.read_data=nx_seed_read};
    int error=apfs_nx_open(&s->nx,&dev);
    if (error) return error;
    if (apfs_vol_open(&s->nx,0,&s->vol) || memcmp(s->vol.volume_uuid,nx_data_uuid,16)) return EAUTH;
    s->queue=kalloc_type(struct nx_seed_entry,Z_WAITOK|Z_ZERO);
    if (!s->queue) return ENOMEM;
    s->queue->id=RAMFS_ROOT_INO;
    while (s->queue && !error) {
        struct nx_seed_entry *item=s->queue;
        s->queue=item->next;
        unsigned bucket=item->id%1024;
        item->hash_next=s->seen[bucket];s->seen[bucket]=item;
        error=nx_seed_fill(s,item,rm);
    }
    return error;
}
// The seed predates the D94AP system group skeleton. Build missing directories
// before publication, with no path traversal through other mounts or links.
static struct ramfs_node *nx_seed_directory(struct ramfs_node *parent, const char *name,
                                           uid_t owner, unsigned *created) {
    if (!parent) return NULL;
    size_t len=strlen(name);
    if (!len || len>RAMFS_MAX_NAME || strchr(name,'/')) return NULL;
    struct ramfs_dirent *existing=ramfs_dir_find(parent,name,len);
    if (existing) return existing->rd_node->rn_type==VDIR ? existing->rd_node : NULL;
    struct ramfs_mount *rm=parent->rn_mount;
    struct ramfs_node *node=ramfs_node_alloc(rm,VDIR,NULL);
    node->rn_ino=rm->rm_next_ino++;
    node->rn_uid=owner;
    node->rn_gid=owner;
    node->rn_nlink=2;
    node->rn_parent=parent;
    parent->rn_nlink++;
    rm->rm_nodes++;
    ramfs_hash_insert(rm,node);
    ramfs_dir_add(parent,ramfs_dirent_alloc(name,len),node);
    ++*created;
    return node;
}

// NX789J init.c writes these markers into a brand-new RAM /private/var so
// libtrace's logd does not treat the seed's diagnostics directory as an old
// layout that must be migrated by logd_helper. Without them 24A446 logd traps
// with "BUG IN LIBTRACE: Failed to migrate directory".
static struct ramfs_node *nx_seed_marker(struct ramfs_node *parent, const char *name, uid_t owner) {
    if (!parent) return NULL;
    size_t len = strlen(name);
    if (!len || len > RAMFS_MAX_NAME || strchr(name, '/')) return NULL;
    struct ramfs_dirent *existing = ramfs_dir_find(parent, name, len);
    if (existing) return existing->rd_node->rn_type == VREG ? existing->rd_node : NULL;
    struct ramfs_mount *rm = parent->rn_mount;
    struct ramfs_node *node = ramfs_node_alloc(rm, VREG, NULL);
    if (!node) return NULL;
    node->rn_ino = rm->rm_next_ino++;
    node->rn_uid = owner;
    node->rn_gid = owner;
    node->rn_nlink = 1;
    node->rn_parent = parent;
    node->rn_mode = 0644;
    rm->rm_nodes++;
    ramfs_hash_insert(rm, node);
    ramfs_dir_add(parent, ramfs_dirent_alloc(name, len), node);
    return node;
}
static int nx_seed_write(struct ramfs_mount *rm,struct ramfs_node *node,const uint8_t *data,uint64_t size);
static int nx_seed_plist(struct ramfs_node *parent, const char *name,
                         const uint8_t *data, uint64_t size) {
    struct ramfs_node *node = nx_seed_marker(parent, name, 501);
    if (!node) return ENOENT;
    if (node->rn_size) return 0;
    return nx_seed_write(parent->rn_mount, node, data, size);
}
static int nx_seed_groups(struct ramfs_mount *rm) {
    static const char *const names[]={
#include "Nx769jSystemGroups.inc"
    };
    unsigned created=0;
    struct ramfs_node *containers=nx_seed_directory(rm->rm_root,"containers",0,&created);
    struct ramfs_node *shared=nx_seed_directory(containers,"Shared",0,&created);
    struct ramfs_node *groups=nx_seed_directory(shared,"SystemGroup",0,&created);
    for (unsigned i=0;i<sizeof(names)/sizeof(names[0]);++i) {
        struct ramfs_node *group=nx_seed_directory(groups,names[i],501,&created);
        struct ramfs_node *library=nx_seed_directory(group,"Library",501,&created);
        if (!nx_seed_directory(library,"Caches",501,&created)) return ENOTDIR;
    }
    // launchservicesd and lsd require the owner container roots even when the
    // restore has not yet created a concrete application UUID.
    struct ramfs_node *mobile=nx_seed_directory(rm->rm_root,"mobile",501,&created);
    struct ramfs_node *mobileContainers=nx_seed_directory(mobile,"Containers",501,&created);
    struct ramfs_node *mobileData=nx_seed_directory(mobileContainers,"Data",501,&created);
    if (!nx_seed_directory(mobileData,"Application",501,&created) ||
        !nx_seed_directory(mobileData,"PluginKitPlugin",501,&created) ||
        !nx_seed_directory(mobileData,"InternalDaemon",501,&created) ||
        !nx_seed_directory(mobileData,"TempDir",501,&created) ||
        !nx_seed_directory(mobileData,"XPCService",501,&created) ||
        !nx_seed_directory(mobileData,"VPNPlugin",501,&created)) return ENOTDIR;
    struct ramfs_node *mobileShared=nx_seed_directory(mobileContainers,"Shared",501,&created);
    if (!nx_seed_directory(mobileShared,"AppGroup",501,&created)) return ENOTDIR;
    // containermanagerd renames into these roots during first launch. The
    // restore seed has the owner containers, but not the temporary or staging
    // directories that 24A446 creates on a real first boot.
    if (!nx_seed_directory(mobileContainers,"Temp",501,&created) ||
        !nx_seed_directory(mobileContainers,"Staging",501,&created)) return ENOTDIR;
    struct ramfs_node *mobileBundle=nx_seed_directory(mobileContainers,"Bundle",501,&created);
    if (!nx_seed_directory(mobileBundle,"Application",501,&created)) return ENOTDIR;
    struct ramfs_node *mobileLibrary=nx_seed_directory(mobile,"Library",501,&created);
    struct ramfs_node *mobilePreferences=nx_seed_directory(mobileLibrary,"Preferences",501,&created);
    if (!nx_seed_directory(mobilePreferences,"com.apple.MobileCoreServices",501,&created)) return ENOTDIR;
    // Resident /private/var is a fresh RAMFS import. Without these first-run
    // preferences SpringBoard starts Setup, which is the iOS OOBE path.
    if (nx_seed_plist(mobilePreferences, nx_skip_com_apple_migration_name,
                      nx_skip_com_apple_migration, sizeof(nx_skip_com_apple_migration)) ||
        nx_seed_plist(mobilePreferences, nx_skip_com_apple_purplebuddy_name,
                      nx_skip_com_apple_purplebuddy, sizeof(nx_skip_com_apple_purplebuddy)) ||
        nx_seed_plist(mobilePreferences, nx_skip_com_apple_purplebuddy_notbackedup_name,
                      nx_skip_com_apple_purplebuddy_notbackedup,
                      sizeof(nx_skip_com_apple_purplebuddy_notbackedup)) ||
        nx_seed_plist(mobilePreferences, nx_skip_com_apple_springboard_name,
                      nx_skip_com_apple_springboard, sizeof(nx_skip_com_apple_springboard)))
        return EIO;
    printf("NX769J skip-setup preferences written\n");
    struct ramfs_node *containerData=nx_seed_directory(containers,"Data",0,&created);
    struct ramfs_node *containerBundle=nx_seed_directory(containers,"Bundle",0,&created);
    if (!nx_seed_directory(containerData,"System",0,&created) ||
        !nx_seed_directory(containerData,"ProtectedSystem",0,&created) ||
        !nx_seed_directory(containerData,"InternalDaemon",0,&created) ||
        !nx_seed_directory(containerBundle,"Application",0,&created) ||
        !nx_seed_directory(containers,"Temp",0,&created) ||
        !nx_seed_directory(containers,"Staging",0,&created)) return ENOTDIR;
    // Historical NX769J desktop boots failed before SpringBoard because
    // mobileactivationd and timezone had no writable parents. Keep these
    // launch prerequisites in the temporary resident seed. They are ordinary
    // directories, not a second storage implementation; the later persistent
    // Data provider can populate the same paths and this block then becomes
    // idempotent.
    struct ramfs_node *db=nx_seed_directory(rm->rm_root,"db",0,&created);
    // The restore seed lacks the directory skeleton used by usermanagerd
    // during first boot. Let the service create the session files itself.
    struct ramfs_node *keybags=nx_seed_directory(rm->rm_root,"keybags",0,&created);
    struct ramfs_node *dslocal=nx_seed_directory(db,"dslocal",0,&created);
    struct ramfs_node *nodes=nx_seed_directory(dslocal,"nodes",0,&created);
    struct ramfs_node *local=nx_seed_directory(nodes,"Default",0,&created);
    if (!nx_seed_directory(keybags,"backup",0,&created) ||
        !nx_seed_directory(rm->rm_root,"PersonaVolumes",0,&created) ||
        !nx_seed_directory(local,"users",0,&created) ||
        !nx_seed_directory(local,"groups",0,&created) ||
        !nx_seed_directory(local,"config",0,&created)) return ENOTDIR;
    if (!nx_seed_directory(db,"timezone",0,&created)) return ENOTDIR;
    struct ramfs_node *diagnostics=nx_seed_directory(db,"diagnostics",272,&created);
    struct ramfs_node *timesync=nx_seed_directory(diagnostics,"timesync",272,&created);
    struct ramfs_node *uuidtext=nx_seed_directory(db,"uuidtext",272,&created);
    if (!nx_seed_marker(diagnostics,".migrated",272) ||
        !nx_seed_marker(timesync,".migrated",272) ||
        !nx_seed_marker(uuidtext,".migrated",272)) return ENOTDIR;
    struct ramfs_node *hardware=nx_seed_directory(rm->rm_root,"hardware",0,&created);
    if (!nx_seed_directory(hardware,"MobileActivation",0,&created) ||
        !nx_seed_directory(hardware,"dcrt",0,&created) ||
        !nx_seed_directory(hardware,"sdcrt",0,&created) ||
        !nx_seed_directory(hardware,"factory",0,&created)) return ENOTDIR;
    struct ramfs_node *mad=nx_seed_directory(mobile,"Library",501,&created);
    if (!nx_seed_directory(mad,"mad",501,&created) ||
        !nx_seed_directory(mad,"terminus",501,&created)) return ENOTDIR;
    struct ramfs_node *activation=nx_seed_directory(groups,"systemgroup.com.apple.mobileactivationd",0,&created);
    struct ramfs_node *activationLibrary=nx_seed_directory(activation,"Library",0,&created);
    if (!nx_seed_directory(activationLibrary,"ucrt",0,&created) ||
        !nx_seed_directory(activationLibrary,"dcrt",0,&created) ||
        !nx_seed_directory(activationLibrary,"internal",0,&created) ||
        !nx_seed_directory(activation,"tmp",0,&created)) return ENOTDIR;
    printf("NX769J SystemGroup directories added=%u\n",created);
    return 0;
}
static int nx_seed_write(struct ramfs_mount *rm,struct ramfs_node *node,const uint8_t *data,uint64_t size) {
    const uint64_t pages=(size+PAGE_SIZE-1)/PAGE_SIZE;
    if (rm->rm_pages>rm->rm_max_pages || pages>rm->rm_max_pages-rm->rm_pages) return ENOSPC;
    if (pages) {
        ramfs_reserve_slots(rm,node,pages-1);
        if (node->rn_nslots<pages) return ENOMEM;
    }
    for (uint64_t at=0;at<size;at+=PAGE_SIZE) {
        size_t want=MIN((uint64_t)PAGE_SIZE,size-at);
        void *page=ramfs_page_alloc(true);
        if (!page) return ENOMEM;
        memcpy(page,data+at,want);
        node->rn_pages[at/PAGE_SIZE]=page;node->rn_nalloc++;rm->rm_pages++;
        os_atomic_inc(&ramfs_pages_in_use,relaxed);
        node->rn_size=at+want;
    }
    return 0;
}
static struct ramfs_node *nx_seed_parent(struct ramfs_mount *rm,const char *path,char *leaf,size_t leaf_bytes,unsigned *created) {
    struct ramfs_node *node=nx_seed_directory(rm->rm_root,"nx769j-wallpaper",0,created);
    const char *cursor=path;
    while (node && *cursor) {
        const char *slash=strchr(cursor,'/');
        size_t len=slash?(size_t)(slash-cursor):strlen(cursor);
        if (!len || len>RAMFS_MAX_NAME) return NULL;
        if (!slash) {
            if (len>=leaf_bytes) return NULL;
            memcpy(leaf,cursor,len);leaf[len]=0;
            return node;
        }
        char name[256];
        memcpy(name,cursor,len);name[len]=0;
        node=nx_seed_directory(node,name,0,created);
        cursor=slash+1;
    }
    return NULL;
}
static int nx_seed_wallpaper(struct nx_seed *s,struct ramfs_mount *rm) {
    if (!s->wallpaper) {
        printf("NX769J wallpaper seed absent\n");
        return 0;
    }
    const uint8_t *p=s->wallpaper;
    uint64_t bytes=s->wallpaper_bytes;
    if (bytes<20 || memcmp(p,"NXWALL1",7) || p[7] || bytes>32ULL<<20) return EINVAL;
    uint32_t version=0,files=0,blobs=0;
    memcpy(&version,p+8,4);memcpy(&files,p+12,4);memcpy(&blobs,p+16,4);
    if (version!=1 || !files || files>128 || !blobs || blobs>64) return EINVAL;
    uint64_t cursor=20;
    uint8_t (*digests)[32]=kalloc_data(blobs*32,Z_WAITOK|Z_ZERO);
    struct ramfs_node **nodes=kalloc_type(struct ramfs_node *,blobs,Z_WAITOK|Z_ZERO);
    if (!digests || !nodes) {
        if (digests) kfree_data(digests,blobs*32);
        if (nodes) kfree_type(struct ramfs_node *,blobs,nodes);
        return ENOMEM;
    }
    int error=0;
    unsigned created=0;
    if (!nx_seed_directory(rm->rm_root,"nx769j-wallpaper",0,&created)) error=ENOTDIR;
    for (unsigned i=0;!error && i<blobs;i++) {
        if (cursor>bytes || bytes-cursor<36) { error=EINVAL; break; }
        uint32_t size=0;
        memcpy(digests[i],p+cursor,32);memcpy(&size,p+cursor+32,4);
        cursor+=36;
        if (!size || size>bytes-cursor) { error=EINVAL; break; }
        uint8_t digest[32];
        SHA256_CTX ctx;
        SHA256_Init(&ctx);SHA256_Update(&ctx,p+cursor,size);SHA256_Final(digest,&ctx);
        if (memcmp(digest,digests[i],32)) { error=EAUTH; break; }
        struct ramfs_node *node=ramfs_node_alloc(rm,VREG,NULL);
        node->rn_ino=rm->rm_next_ino++;
        node->rn_mode=0644;node->rn_nlink=0;
        rm->rm_nodes++;
        ramfs_hash_insert(rm,node);
        error=nx_seed_write(rm,node,p+cursor,size);
        nodes[i]=node;
        cursor+=size;
    }
    for (unsigned i=0;!error && i<files;i++) {
        if (cursor>bytes || bytes-cursor<2) { error=EINVAL; break; }
        uint16_t len=0;
        memcpy(&len,p+cursor,2);cursor+=2;
        if (!len || len>240 || cursor>bytes || bytes-cursor<len+32) { error=EINVAL; break; }
        char path[256];
        memcpy(path,p+cursor,len);path[len]=0;cursor+=len;
        uint8_t digest[32];
        memcpy(digest,p+cursor,32);cursor+=32;
        if (path[0]=='/' || strnstr(path,"..",len) || strchr(path,'\\')) { error=EINVAL; break; }
        unsigned match=blobs;
        for (unsigned j=0;j<blobs;j++) if (!memcmp(digests[j],digest,32)) { match=j; break; }
        if (match==blobs || !nodes[match]) { error=ENOENT; break; }
        char leaf[256];
        struct ramfs_node *parent=nx_seed_parent(rm,path,leaf,sizeof(leaf),&created);
        if (!parent || ramfs_dir_find(parent,leaf,strlen(leaf))) { error=EINVAL; break; }
        ramfs_dir_add(parent,ramfs_dirent_alloc(leaf,strlen(leaf)),nodes[match]);
        nodes[match]->rn_nlink++;
    }
    if (!error && cursor!=bytes) error=EINVAL;
    if (error) {
        for (unsigned i=0;i<blobs;i++) if (nodes[i] && !nodes[i]->rn_nlink) ramfs_node_free(nodes[i]);
    }
    printf("NX769J wallpaper seed files=%u unique=%u bytes=%llu error=%d\n",
           files,blobs,(unsigned long long)bytes,error);
    kfree_data(digests,blobs*32);
    kfree_type(struct ramfs_node *,blobs,nodes);
    return error;
}
static int nx_import_seed(struct ramfs_mount *rm) {
    struct nx_seed *s=kalloc_type(struct nx_seed,Z_WAITOK|Z_ZERO);
    if (!s) return ENOMEM;
    int error=nx_seed_init(s,rm);
    if (!error) error=nx_seed_groups(rm);
    if (!error) error=nx_seed_wallpaper(s,rm);
    printf("NX769J volatile Data nodes=%u pages=%llu error=%d\n",s->count,rm->rm_pages,error);
    while (s->queue) {
        struct nx_seed_entry *item=s->queue;
        s->queue=item->next;kfree_type(struct nx_seed_entry,item);
    }
    for (unsigned i=0;i<1024;i++) while (s->seen[i]) {
        struct nx_seed_entry *item=s->seen[i];
        s->seen[i]=item->hash_next;kfree_type(struct nx_seed_entry,item);
    }
    apfs_nx_close(&s->nx);
    kfree_type(struct nx_seed,s);
    return error;
}
