// SPDX-License-Identifier: BSD-2-Clause-Patent
// Appended to the checked mainline client fixture. Exercise the real table
// builder, page ownership and deferred-free path with counted host pages.
#include <type_traits>
using Memory = NativeAdrenoMemory;
using Offer = NativeAdrenoSpanOffer;
using Span = NativeAdrenoPhysicalSpan;
static_assert(!std::is_copy_constructible_v<Offer> && !std::is_move_constructible_v<Offer>);
static constexpr size_t Unit=4096, Small=256*1024, Large=82*1024*1024;
static unsigned checks;

static void reset(SegmentMode mode=ScatterUnlessContiguous) {
    CHECK(fixture.live.empty() && fixture.metadata.empty());
    fixture=MemoryFixture{};
    fixture.mode=mode;
    ++checks;
}

static void checkRuns(SegmentMode mode,size_t bytes,unsigned bits) {
    reset(mode);
    const size_t pages=bytes/Unit;
    Offer o;
    Memory b;
    CHECK(!Memory::prepareSystem(bytes,false,&o.pages,bits));
    CHECK(o.built() && !o.taken() && o.pages.held() && o.pages.cleaned);
    CHECK(fixture.prepared==1 && fixture.segment_calls==pages && fixture.metadata.size()==2);
    CHECK(fixture.physical_bytes==bytes && last_physical_op==NativeAdrenoClean);
    const uint64_t pa=o.pages.descriptor->physical_base;
    const Span first{0,pa,Unit};
    CHECK(!Memory::ownsAnyPage(&first,1));
    CHECK(!b.allocateSystem(bytes,bits,bytes,false,&o.pages));
    CHECK(o.taken() && !o.pages.held() && fixture.segment_calls==pages);
    CHECK(fixture.physical_bytes==bytes && b.spans()!=b.backingSpans());
    CHECK(b.spanCount()==b.backingSpanCount() && b.spanCount()==
          (mode==Contiguous?1:mode==Paired?(pages+1)/2:pages));
    size_t offset=0;
    for(size_t i=0;i<b.spanCount();++i) {
        const auto &s=b.spans()[i];
        CHECK(!std::memcmp(&s,&b.backingSpans()[i],sizeof(s)));
        CHECK(s.offset==offset && s.bytes && !(s.bytes%Unit));
        CHECK(s.physical==pa+offset+(mode==Contiguous?0:mode==Paired?i*Unit:offset));
        CHECK(Memory::ownsAnyPage(&s,1));
        offset+=s.bytes;
    }
    CHECK(offset==bytes);
    NativeAdrenoDeferredFree freed;
    CHECK(!b.holdForDevice() && b.releaseDeferred(freed)==kIOReturnBusy && !freed.held());
    CHECK(!b.retireAfterQuiescence() && !b.releaseDeferred(freed));
    CHECK(freed.metadataBytes()==pages*2*sizeof(Span) && !Memory::ownsAnyPage(&first,1));
    freed.discard();
    CHECK(fixture.completed==1 && fixture.released==1 && fixture.metadata.empty());
}

int main() {
    for(unsigned bits:{32,36,40,42,44,48})
        for(auto mode:{Contiguous,ScatterUnlessContiguous,Paired,Scattered})
            for(size_t bytes:{Small,Small+Unit,size_t(1)<<20})checkRuns(mode,bytes,bits);
    checkRuns(ScatterUnlessContiguous,Large,40);
    CHECK(fixture.segment_calls==20992);
    reset();
    {
        NativeAdrenoSystemPages plain{};
        Memory m;
        CHECK(!Memory::prepareSystem(Large,false,&plain,40));
        CHECK(!m.allocateSystem(Large,40,Large,false,&plain));
        CHECK(fixture.segment_calls==41984 && fixture.physical_bytes==Large);
        CHECK(!m.release());
    }
    for(auto mode:{ZeroPhysical,UnalignedPhysical,ShortSegment,HighPhysical}) {
        reset(mode);
        Offer o;
        Memory m;
        CHECK(!Memory::prepareSystem(Small,false,&o.pages,40) && !o.built() && !o.pages.cleaned);
        CHECK(fixture.metadata.empty() && o.pages.descriptor);
        CHECK(m.allocateSystem(Small,40,Small,false,&o.pages)==kIOReturnUnsupported);
        CHECK(!m.backed() && !o.taken() && !fixture.physical_bytes);
    }
    for(unsigned failure:{1,2,3,4}) {
        reset();
        Offer o;
        Memory m;
        if(failure<=2)nxFailAt=failure;
        else fail_next_physical=true;
        CHECK(!Memory::prepareSystem(Small,false,&o.pages,40) && !o.built() && !o.pages.cleaned);
        CHECK(fixture.metadata.empty() && o.pages.descriptor);
        if(failure==4)fail_next_physical=true;
        auto status=m.allocateSystem(Small,40,Small,false,&o.pages);
        CHECK(!o.taken());
        if(failure==4)CHECK(status==kIOReturnIOError && !m.backed());
        else CHECK(!status && fixture.physical_bytes==Small && !m.release());
    }
    for(unsigned path=0;path<8;++path) {
        reset();
        Offer o;
        Memory m;
        CHECK(!Memory::prepareSystem(Small,false,&o.pages,40) && o.built());
        if(path==0)Memory::discardSystem(&o.pages);
        if(path==1 || path==2) {
            CHECK(m.allocateSystem(Small,40,path==1?Small-1:Small,false,&o.pages,false,
                    path==2?Small-1:Small)==kIOReturnNoResources);
            CHECK(o.pages.held());
        }
        if(path==3) {
            CHECK(!m.allocateSystem(Small,36,Small,false,&o.pages));
            CHECK(fixture.segment_calls==2*Small/Unit && fixture.physical_bytes==2*Small);
        }
        if(path==4) {
            CHECK(!m.allocateSystem(Small+Unit,40,Small+Unit,false,&o.pages));
            CHECK(o.pages.held() && m.descriptor()!=o.pages.descriptor);
        }
        if(path==5) {
            fixture.wrong_length=true;
            CHECK(m.allocateSystem(Small,40,Small,false,&o.pages)==kIOReturnUnsupported);
        }
        if(path==6) {
            // A copied page record cannot transfer the original metadata.
            auto moved=o.pages;
            o.pages={};
            CHECK(!m.allocateSystem(Small,40,Small,false,&moved));
            CHECK(fixture.segment_calls==2*Small/Unit && fixture.physical_bytes==2*Small);
        }
        if(path==7) {
            Offer second;
            CHECK(!Memory::prepareSystem(Small,false,&second.pages,40));
            std::swap(o.pages.descriptor,second.pages.descriptor);
            CHECK(!m.allocateSystem(Small,40,Small,false,&o.pages));
            CHECK(fixture.segment_calls==3*Small/Unit && fixture.physical_bytes==3*Small);
            Memory::discardSystem(&second.pages);
        }
        CHECK(!o.taken() && !m.release());
        Memory::discardSystem(&o.pages);
    }
    for(unsigned path=0;path<5;++path) {
        reset();
        Offer o;
        Memory m;
        const size_t bytes=path==0?Small-Unit:Small;
        const bool wc=path==1, coherent=path==2;
        if(path==3)fixture.cpu_page_bytes=16384;
        CHECK(!Memory::prepareSystem(bytes,wc,&o.pages,path==4?0:40,coherent));
        CHECK(!o.built() && fixture.metadata.empty());
        CHECK(!m.allocateSystem(bytes,40,bytes,wc,&o.pages,coherent));
        CHECK(!o.taken() && fixture.physical_bytes==(wc || coherent?0:bytes));
        CHECK(!m.release());
    }
    reset();
    std::printf("PASS prepared spans %u cases. Scattered 82 MiB queries 41984 to 20992\n",checks-1);
}
