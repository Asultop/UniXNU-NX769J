// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compile every variant of the four production VM methods against this peer.
// Emit the ordered cache operations, deferred work and mapping state verbatim.
#include "../FrameManifest.h"
#include "../FrameProbe.h"
#include <cassert>
#include <cstdio>
#include <random>
#include <cstddef>

using IOReturn = int;
constexpr int kIOReturnSuccess=0, kIOReturnNotReady=1, ArmSmmu4KIoError=2;
constexpr unsigned NativeAdrenoPhaseSubmit=2, NativeAdrenoPhaseComplete=3;
constexpr unsigned NativeAdrenoKindCount=1, WorkSubmit=1, WorkComplete=2, ArmSmmu4KWrite=2;
uint64_t native_adreno_maint_kind[1][3], native_adreno_maint_walk[8];
uint64_t native_adreno_coherent_skips[4], native_adreno_obs3_stats[2][26];
void emit(uint64_t v) { assert(std::fwrite(&v,sizeof v,1,stdout)==1); }

struct NativeAdrenoSubmitManifest {
    struct Entry { uint64_t vm_handle, cpu_tag; uint32_t offset_pages, page_count, access; };
    unsigned count;
    bool complete, has_cpu_tags;
    Entry entries[160];
};
struct Buffer {
    unsigned id;
    bool error;
    bool imported() const { return id!=0; }
    bool needsAcquireDeviceWrites() const { return id%3!=0; }
    size_t bytes() const { return (id+1)*4096-17; }
    int publishForDevice(size_t off,size_t len,bool write,bool force,unsigned phase) {
        assert(off<bytes() && len && len<=bytes()-off && !force);
        emit(phase); emit(id); emit(off); emit(len); emit(write);
        return error;
    }
    int acquireDeviceWrites(size_t off,size_t len,unsigned phase) {
        assert(imported() && phase==NativeAdrenoPhaseComplete);
        return publishForDevice(off,len,true,false,phase);
    }
};
struct NativeAdrenoOwnedCivac {
    explicit NativeAdrenoOwnedCivac(unsigned) {}
    bool append(Buffer *) { return false; }
    int flush() { return 0; }
};
struct NativeAdrenoVm {
    struct Mapping {
        Buffer *memory;
        uint64_t handle, last_cleaned_cpu_tag;
        unsigned work, kind, cleaned_lo_page, cleaned_hi_page, gpu_write_jobs, maint_pins;
        unsigned permissions, writeback;
    };
    enum class AcquireCollect { Error, Overflow, Collected, DoneInline };
    struct AcquireItem {
        NativeAdrenoVm *vm;
        uint64_t vm_handle;
        Buffer *memory;
        size_t off, len;
        unsigned dec;
        bool owned;
        int rc;
    };
    Mapping mappings_[32]{};
    unsigned care_[32]{}, high_=32, objects_=32, care_count_=32;
    unsigned kind_count_[1]{},kind_work_[1]{},submit_skips_=0,complete_skips_=0,vm_maint_pins_=0;
    bool attached_=true,poisoned_=false,distrust_write_combined_=false;
    Mapping *find(uint64_t h) {
        for (auto &m:mappings_) if (m.handle==h) return &m;
        return nullptr;
    }
    void sync() { emit(100); }
    void noteKind(unsigned k,size_t n) { emit(k); emit(n); }
    bool maintainScoped() { return true; }
    bool maintainAll() { return false; }
    bool coherentMapping(unsigned) { return false; }
    bool cachedSystemWriter(const Mapping &) { return false; }
    bool deferSubmit(const Mapping &) { return false; }
    bool groupedWriter(const Mapping &) { return false; }
    bool canShareOwned(AcquireItem *,size_t) { return true; }
    bool stageCachedSystem(AcquireItem *,size_t,size_t &) { return true; }
    unsigned impwSeedSkipMode() { return 2; }
    IOReturn fail(int status) { return status; }
    IOReturn publishMapped() { return 5; }
    IOReturn acquireImported() { return 6; }
    IOReturn publishMappedScoped(const NativeAdrenoSubmitManifest *,bool);
    IOReturn acquireImportedScoped(const NativeAdrenoSubmitManifest &,bool);
    bool needsAcquireWork(const NativeAdrenoSubmitManifest &);
    AcquireCollect collectAcquireScoped(const NativeAdrenoSubmitManifest &,bool,AcquireItem *,size_t,size_t *,bool);
    void snapshot() {
        emit(vm_maint_pins_);
        for (const auto &m:mappings_) {
            emit(m.gpu_write_jobs); emit(m.maint_pins); emit(m.last_cleaned_cpu_tag);
            emit(m.cleaned_lo_page); emit(m.cleaned_hi_page);
        }
    }
};
#include "VmMethods.inc"

int main(int argc, char **argv) {
    const bool collide = argc == 2 && !__builtin_strcmp(argv[1],"--collide");
    assert(argc == 1 || collide);
    std::mt19937_64 rng(769);
    unsigned overflow=0, deferred=0, failed=0;
    for (unsigned n=0;n<=160;++n) for (unsigned mode=0;mode<5;++mode) {
        NativeAdrenoVm v{};
        Buffer mem[32]{};
        NativeAdrenoSubmitManifest m{};
        m.count=n; m.complete=mode!=4; m.has_cpu_tags=mode!=1;
        for (unsigned j=0;j<32;++j) {
            v.care_[j]=(j*13)%32;
            mem[j]={j,mode==3 && j==1};
            auto &a=v.mappings_[j];
            a.memory=&mem[j];
            a.permissions=ArmSmmu4KWrite;
            a.work=WorkSubmit | (mem[j].imported() ? WorkComplete : 0u);
            // Preserve the historical low-bit and repeated-half input shapes.
            a.handle=mode==2 ? (uint64_t(j+1)<<32)|(j+1) : (uint64_t(j+1)<<32)|7;
            if (collide) {
                // After both XOR folds the low 32 bits must be zero.
                a.handle=(uint64_t(j+1)<<32)|(uint64_t(j+1)<<16);
                assert(nx769j_frame::ManifestIndex::bucket(a.handle)==0);
                assert(nx769j_frame::FrameProbe::bucket(a.handle)==0);
            }
        }
        for (unsigned i=0;i<n;++i) {
            auto &e=m.entries[i];
            e.vm_handle=v.mappings_[i<2 ? 1 : rng()%32].handle;
            e.offset_pages=i<2 ? 0 : rng()%35;
            e.page_count=i<2 ? 1 : rng()%18;
            e.access=i<2 ? 3 : rng()%4;
            e.cpu_tag=i==0 ? 10 : (i==1 ? 11 : rng()%5);
        }
        const auto rc=v.publishMappedScoped(&m,true);
        emit(rc); v.snapshot();
        if (rc==ArmSmmu4KIoError) { ++failed; continue; }
        emit(v.publishMappedScoped(&m,true)); v.snapshot();
        emit(v.needsAcquireWork(m));
        auto inlineVm=v;
        emit(inlineVm.acquireImportedScoped(m,true)); inlineVm.snapshot();
        NativeAdrenoVm::AcquireItem items[34]{};
        size_t count=1;
        auto state=v.collectAcquireScoped(m,true,items,mode==1 ? 1 : 34,&count,mode==2);
        emit(unsigned(state)); emit(count); v.snapshot();
        if (state==NativeAdrenoVm::AcquireCollect::Overflow) {
            assert(count==1 && !v.vm_maint_pins_); ++overflow;
        }
        for (size_t j=1;j<count;++j) {
            auto &a=items[j];
            assert(a.vm==&v && a.memory==v.find(a.vm_handle)->memory);
            emit(a.vm_handle); emit(a.off); emit(a.len); emit(a.dec); ++deferred;
        }
        for (auto &c:native_adreno_obs3_stats) for (auto x:c) emit(x);
    }
    assert(overflow && deferred && failed);
}
