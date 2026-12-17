// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../storage/Nx769jOwnerDisk.h"
#include <algorithm>
#include <cassert>
#include <cstring>
#include <cstdio>
#include <vector>
using namespace nx_owner;
using Bytes = std::vector<uint8_t>;
struct Device {
    uint64_t base;
    Bytes &image;
    bool fail = false;
    bool read(uint64_t block, uint32_t count, void *p) {
        assert(range(block,count) && block >= base && (block-base+count)*Page <= image.size());
        if (fail) return false;
        memcpy(p, image.data()+(block-base)*Page, count*Page);
        return true;
    }
    bool write(uint64_t block, uint32_t count, void *p) {
        assert(range(block,count) && block >= base && (block-base+count)*Page <= image.size());
        if (fail) return false;
        memcpy(image.data()+(block-base)*Page, p, count*Page);
        return true;
    }
};
struct Buffer {
    Bytes b;
    uint64_t read(uint64_t off,void *dst,uint64_t n) {memcpy(dst,b.data()+off,n);return n;}
    uint64_t copy(uint64_t off,const void *src,uint64_t n) {memcpy(b.data()+off,src,n);return n;}
};
int main(int argc,char **argv) {
    assert(geometry(115613440,124002047,16ULL<<30));
    assert(!geometry(115613440,124002047,20ULL<<30) && !geometry(115613441,124002047,10));
    assert(!range(Blocks,1) && !range(0,0) && !range(Blocks-1,2) && !range(0,33));
    Bytes stage(Page*Chunk);
    for(uint64_t first : {uint64_t(0), Blocks/2-1, Blocks-70}) {
        Bytes image(Page*70,0xa1);
        for(unsigned at : {0u,1u,512u,4095u}) for(unsigned size : {1u,512u,4095u,4096u,131072u,262145u}) {
            Device d{first,image};
            Buffer v{Bytes(size,0x27)}, r{Bytes(size)};
            std::fill(image.begin(),image.end(),0xa1);
            assert(transfer(d,v,true,first*Page+at,size,stage.data())==size);
            Device reopened{first,image};
            assert(transfer(reopened,r,false,first*Page+at,size,stage.data())==size);
            assert(v.b==r.b);
            assert(!at || image[at-1]==0xa1);
            assert(image[at+size]==0xa1);
        }
    }
    Bytes tail(Page);
    Device disk{Blocks-1,tail};
    Buffer v{Bytes(512,0x7a)};
    assert(transfer(disk,v,true,Blocks*Page-512,512,stage.data())==512 && tail.back()==0x7a);
    assert(!transfer(disk,v,true,Blocks*Page-511,512,stage.data()));
    assert(!transfer(disk,v,true,UINT64_MAX,1,stage.data()));
    disk.fail=true;
    assert(!transfer(disk,v,true,Blocks*Page-512,512,stage.data()));
    if(argc>1) {
        FILE *f=fopen(argv[1],"rb");
        assert(f && fread(stage.data(),1,Page,f)==Page);
        fclose(f);
        assert(container(stage.data(),stage.data()));
        Bytes seed=stage;
        seed[72]^=1;
        assert(!container(stage.data(),seed.data()));
        stage[200]^=1;
        assert(!container(stage.data(),stage.data()));
    }
    puts("PASS direct Data boundaries, partial writes, reopen, errors");
}
