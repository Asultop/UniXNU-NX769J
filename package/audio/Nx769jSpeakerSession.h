// SPDX-License-Identifier: BSD-2-Clause-Patent
// One serialized adsp_apps client. This class encodes requests and consumes
// replies. The caller owns GLINK, the DMA mapping, its cache and the hardware.
#pragma once
#include "PadAudioReach.h"
#include "../ShengGpr.h"

namespace nx_audio {
class SpeakerSession {
public:
    static constexpr uint32_t Frames = 480;
    static constexpr uint32_t FrameBytes = PAD_AR_NX769J_I2S_CHANNELS * PAD_AR_NX769J_PCM_BITS / 8;
    static constexpr uint32_t PeriodBytes = Frames * FrameBytes;
    struct Link {
        void *context;
        bool (*live)(void *, uint64_t);
        uint64_t generation;
        uint32_t port;
    };
    enum class Reply { Ignored, NotReady, Advanced, Written, Closed, Failed };
    enum class Fault { None, Revoked, Clock, Timeout, Exhausted, Rejected, Uncertain };

    SpeakerSession() = default;
    SpeakerSession(const SpeakerSession &) = delete;
    SpeakerSession &operator=(const SpeakerSession &) = delete;

    // The owner supplies a non-overlapping token sequence for this port.
    // A page-rounded mapping may not borrow bytes from the next allocation.
    bool begin(Link owner, uint32_t previousToken, uint64_t dma, uint32_t bytes,
               const PadArI2sIntf &bus) {
        if (link.generation || !owner.generation || !owner.port || !owner.live ||
            !dma || !bytes || ((dma | bytes) & 4095u) || dma > UINT64_MAX-(bytes-1u) ||
            previousToken==UINT32_MAX || bus.lpaif>7 || bus.i2s_interface>7 ||
            bus.data_line>3 || bus.ws_source>1) return false;
        link=owner;
        token=previousToken;
        base=dma;
        span=bytes;
        route=bus;
        return check(0);
    }

    // A positive result arms the deadline before the caller sends the
    // packet. The reply may arrive synchronously. Never replay a lost send.
    uint32_t next(uint8_t *out, uint32_t capacity, uint64_t now, uint64_t deadline) {
        if (!check(now) || waiting() || !out || deadline<=now) return 0;
        Action action;
        if (drain) {
            action=cleanup();
            if (action==Action::None) return 0;
        } else if (!spf) action=Action::Query;
        else if (!handle) action=Action::Map;
        else if (step<PadArSpeakerSteps) action=Action::Setup;
        else return 0;
        return encode(action,out,capacity,deadline);
    }

    // The period is a complete, already committed stereo S16LE block.
    // Its address is always derived from the currently mapped region.
    uint32_t writePeriod(uint8_t *out, uint32_t capacity, uint64_t now, uint64_t deadline,
                         uint32_t offset, uint32_t bytes) {
        if (!check(now) || !ready() || !out || deadline<=now || bytes!=PeriodBytes ||
            offset%FrameBytes || offset>span-bytes) return 0;
        address=base+offset;
        return encode(Action::Write,out,capacity,deadline);
    }

    // A stop request may race startup or an outstanding period. Wait for
    // that exact result before deciding which resources need to be closed.
    bool stop(uint64_t now) {
        if (!check(now)) return false;
        drain=true;
        finish();
        return true;
    }

    Reply receive(uint64_t generation, uint64_t now, const uint8_t *in, uint32_t length) {
        if (!generation || generation!=link.generation || closed) return Reply::Ignored;
        if (!check(now)) return Reply::Failed;
        GprPacket p{};
        if (!waiting() || !in || length>GPR_MAX_PACKET || gpr_decode(in,length,&p)!=GprOk ||
            p.size!=length || p.header_bytes!=GPR_HEADER_BYTES || p.token!=token ||
            p.dst_domain!=GPR_DOMAIN_APPS || p.src_domain!=GPR_DOMAIN_ADSP ||
            p.dst_port!=link.port || p.src_port!=peer) return Reply::Ignored;
        PadArAnswer a{};
        const int kind=pad_ar_parse(in,length,&a);
        Reply result=Reply::Advanced;
        if (kind==PadArBasicResult) {
            if (a.result_opcode!=opcode) return Reply::Ignored;
            if (a.status) return fail(Fault::Rejected);
            // An ACK alone proves neither readiness, a mapping nor a
            // completed DMA read of the submitted period.
            if (pending==Action::Query || pending==Action::Map || pending==Action::Write)
                return Reply::Ignored;
        } else if (pending==Action::Query && kind==PadArFrameworkState) {
            if (a.status>1) return fail(Fault::Rejected);
            if (!a.status) result=Reply::NotReady;
        } else if (pending==Action::Map && kind==PadArMapped) {
            if (!a.handle) return fail(Fault::Rejected);
        } else if (pending==Action::Write && kind==PadArWriteDone) {
            if (a.address!=address || a.handle!=handle) return Reply::Ignored;
            if (a.status) return fail(Fault::Rejected);
            result=Reply::Written;
        } else return Reply::Ignored;
        if (!check(now)) return Reply::Failed;
        switch (pending) {
        case Action::Query: spf=a.status==1; break;
        case Action::Map: handle=a.handle; break;
        case Action::Setup: ++step; break;
        case Action::Write:
            frames+=Frames;
            // Do not offer another period if only teardown tokens remain.
            if (UINT32_MAX-token==ShutdownTokens) drain=true;
            break;
        case Action::StopStream: step=PadArStartStream; break;
        case Action::StopSink: step=PadArStartSink; break;
        case Action::CloseStream: step=PadArOpenStream; break;
        case Action::CloseSink: step=PadArOpenSink; break;
        case Action::Unmap: handle=0; break;
        case Action::None: return Reply::Ignored;
        }
        pending=Action::None;
        finish();
        return closed ? Reply::Closed : result;
    }

    // Poll even when no packets arrive. A failed or uncertain session
    // cannot release a possible DSP mapping or restart under a fresh grant.
    bool poll(uint64_t now) { return check(now); }
    void uncertain() { if (waiting() && fault==Fault::None) fail(Fault::Uncertain); }
    bool waiting() const { return pending!=Action::None; }
    bool ready() const {
        return !closed && !drain && fault==Fault::None && !waiting() && handle && step==PadArSpeakerSteps;
    }
    bool released() const { return closed; }
    bool mappingPinned() const { return handle || pending==Action::Map; }
    Fault error() const { return fault; }
    uint32_t lastToken() const { return token; }
    uint64_t completedFrames() const { return frames; }

private:
    // Stop both graphs, close both graphs, then unmap. Reserve these
    // before exposing a DMA address, even when SPF needed several probes.
    static constexpr uint32_t ShutdownTokens = 2 + 2 + 1;
    static constexpr uint32_t FromMap = 1 + PadArSpeakerSteps + 1 + ShutdownTokens;
    enum class Action { None, Query, Map, Setup, Write, StopStream, StopSink, CloseStream, CloseSink, Unmap };
    Link link{};
    PadArI2sIntf route{};
    uint64_t base=0, address=0, frames=0, last=0, until=0;
    uint32_t span=0, token=0, peer=0, opcode=0, handle=0, step=0;
    Action pending=Action::None;
    Fault fault=Fault::None;
    bool spf=false, drain=false, closed=false;

    Reply fail(Fault why) { fault=why; return Reply::Failed; }
    bool check(uint64_t now) {
        if (!link.generation || closed || fault!=Fault::None) return false;
        if (!link.live(link.context,link.generation)) fail(Fault::Revoked);
        else if (now<last) fail(Fault::Clock);
        else if (waiting() && now>=until) fail(Fault::Timeout);
        last=now;
        return fault==Fault::None;
    }
    // step counts successful setup replies. Only stop a started graph,
    // close an open graph and unmap a confirmed handle, in that order.
    Action cleanup() const {
        if (step>PadArStartStream) return Action::StopStream;
        if (step>PadArStartSink) return Action::StopSink;
        if (step>PadArOpenStream) return Action::CloseStream;
        if (step>PadArOpenSink) return Action::CloseSink;
        return handle ? Action::Unmap : Action::None;
    }
    void finish() { closed=drain && !waiting() && cleanup()==Action::None; }
    uint32_t encode(Action action, uint8_t *out, uint32_t cap, uint64_t deadline) {
        if (token==UINT32_MAX || (action==Action::Map && UINT32_MAX-token<FromMap)) {
            fail(Fault::Exhausted);
            return 0;
        }
        const uint32_t nextToken=token+1;
        uint32_t n=0;
        switch (action) {
        case Action::Query: {
            if (cap<GPR_HEADER_BYTES) return 0;
            GprSpfProbe probe{};
            gpr_spf_init(&probe,link.port,1);
            probe.token=token;
            n=gpr_spf_next(&probe,out);
            break;
        }
        case Action::Map: n=pad_ar_map(out,cap,link.port,nextToken,base,span); break;
        case Action::Setup:
            n=pad_ar_nx769j_speaker_step(out,cap,link.port,nextToken,
                static_cast<PadArSpeakerStep>(step),&route);
            break;
        case Action::Write:
            n=pad_ar_write(out,cap,link.port,nextToken,address,handle,PeriodBytes); break;
        case Action::StopStream: case Action::StopSink:
        case Action::CloseStream: case Action::CloseSink:
            n=pad_ar_graph_command(out,cap,link.port,nextToken,
                action==Action::StopStream || action==Action::StopSink ?
                    PAD_AR_OP_GRAPH_STOP : PAD_AR_OP_GRAPH_CLOSE,
                action==Action::StopStream || action==Action::CloseStream ?
                    PAD_AR_SG_PLAY : PAD_AR_SG_SPEAKER);
            break;
        case Action::Unmap: n=pad_ar_unmap(out,cap,link.port,nextToken,handle); break;
        case Action::None: return 0;
        }
        if (!n) return 0;
        GprPacket sent{};
        if (gpr_decode(out,n,&sent)!=GprOk || sent.token!=nextToken || !check(last)) return 0;
        token=nextToken;
        opcode=sent.opcode;
        peer=sent.dst_port;
        pending=action;
        until=deadline;
        return n;
    }
};
} // namespace nx_audio
