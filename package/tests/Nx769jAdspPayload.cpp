// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <cassert>
#include <cstring>
#include <cstdio>
#include <vector>
#include <fstream>
#include <openssl/sha.h>
#include "../storage/Nx769jAdspPayload.h"
#include "../battery/adsp/tests/AdspBusReplay.h"
extern "C" int LZ4_decompress_safe(const char *, char *, int, int);
using namespace nx_modem;
struct Codec {
    bool poison = false;
    bool metadata(const uint8_t *src, unsigned n, bool dtb) {
        const char *hex = dtb ? "29146fc0eacba1b5985461a2e9deb55a89e17cbfbee7d757719fca4e9bbfdd99" :
            "f6100269d899d42e1868d426328003de878c0d8704747fe3d6f446dd1eb2f944";
        uint8_t sum[32];
        SHA256(src,n,sum);
        for(unsigned i=0;i<32;++i) {
            const char *digits="0123456789abcdef";
            if (digits[sum[i]>>4]!=hex[i*2] || digits[sum[i]&15]!=hex[2*i+1]) return false;
        }
        return true;
    }
    bool digest(const uint8_t *src,unsigned n,const uint8_t *expected) {
        uint8_t sum[48];
        return SHA384(src,n,sum) && !memcmp(sum,expected,sizeof(sum));
    }
    size_t decode(uint8_t *dst,size_t space,const uint8_t *src,size_t n) {
        if (poison) return space;
        int used=LZ4_decompress_safe((const char *)src,(char *)dst,int(n),int(space));
        return used>0 ? size_t(used) : 0;
    }
};
int main(int argc,char **argv) {
    assert(argc==2);
    std::ifstream file(argv[1],std::ios::binary|std::ios::ate);
    assert(file.good());
    size_t len=file.tellg();
    std::vector<uint8_t> input(len), data(AdspStage::Capacity,0xad), scratch(65537);
    file.seekg(0);file.read((char *)input.data(),len);assert(file.good());
    Codec codec{};
    AdspPayload worker{};
    AdspStage stage{data.data(),data.size(),0,0,0,false};
    auto load=[&](){return worker.load(input.data(),input.size(),stage,codec,scratch.data(),scratch.size());};
    assert(load()==AdspPayload::Ok && stage.ready && stage.loads==56 && worker.loads==54);
    assert(data[56464]==0xad && data[NX_ADSP_DTB_SIZE-1]==0xad);
    constexpr uint64_t base=0x8c0004000ULL;
    bcm_fixture::runBoot({{input.data()+AdspPayload::Dtb,base+AdspPayload::Dtb,4096},
                          {input.data()+AdspPayload::Dsp,base+AdspPayload::Dsp,12288},
                          data.data(),data.size(),AdspPayload::Family});
    printf("PASS NX769J ADSP loads=%u file_segments=%u blocks=%u copied=%u zero=%u\n",
           stage.loads,worker.loads,worker.pieces,stage.copied,stage.zeroed);
    for(auto off:{0u,8u,12u,16u,4096u,8140u,8192u,16556u,20479u,20480u,20671u}) {
        input[off]^=0x80;
        assert(load()!=AdspPayload::Ok && !stage.ready);
        input[off]^=0x80;
    }
    codec.poison=true;
    assert(load()==AdspPayload::Decode && !stage.ready);
    codec.poison=false;
    input.pop_back();
    uint32_t count=input.size();
    memcpy(input.data()+12,&count,4);
    assert(load()!=AdspPayload::Ok && !stage.ready);
    puts("PASS metadata, padding, framing, decoder, digest and truncation failures");
}
