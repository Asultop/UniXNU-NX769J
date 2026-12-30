// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jSsc.h"
#ifdef KERNEL
#include <libkern/libkern.h>
#else
#include <string.h>
#endif

namespace nx_ssc {
namespace {
struct Sensor { const char *type, *model; };
constexpr Sensor inventory[] = {
    {"accel","lsm6dso"}, {"gyro","lsm6dso"}, {"mag","ak0991x"},
    {"ambient_light","stk_stk3a7x"}, {"proximity","stk_stk3a7x"}
};
constexpr rw_ssc_suid lookup{RW_SSC_SUID_LOOKUP_LOW, RW_SSC_SUID_LOOKUP_HIGH};
constexpr uint64_t TimeoutMs = 5000;
static bool same(rw_ssc_suid a, rw_ssc_suid b) {return a.low==b.low && a.high==b.high;}
static uint16_t word(const uint8_t *p) {return uint16_t(p[0] | unsigned(p[1])<<8);}

// QRTR padding has already been removed. Reject duplicate control fields
// and trailing bytes before the reference codec sees the datagram.
static bool framed(const uint8_t *p, size_t n) {
    if (!p || n < 7 || n > 0x4400 || word(p+5)!=n-7) return false;
    const bool response=p[0]==RW_SSC_QMI_TYPE_RESP;
    if (!response && p[0]!=RW_SSC_QMI_TYPE_IND) return false;
    unsigned seen=0;
    for (size_t i=7; i<n;) {
        if (n-i<3) return false;
        const uint8_t tag=p[i];
        const size_t len=word(p+i+1);
        i+=3;
        if (len>n-i) return false;
        if (tag==1 || tag==2 || tag==16 || tag==17) {
            if (seen & (1u<<tag)) return false;
            seen |= 1u<<tag;
        }
        if (response && tag==2 && len!=4) return false;
        if (!response && tag==2 && (len<=2 || word(p+i)!=len-2)) return false;
        i+=len;
    }
    return true;
}
}

struct Client::Delivery {
    Client &client;
    Batch &batch;
    rw_ssc_suid found{};
    rw_ssc_attr_info info{};
    bool valid=true, matched=false, remoteError=false;
};

bool Client::live() const {
    return owner.live && owner.live(owner.context,owner.endpoint);
}

bool Client::fail() {
    state=Phase::Failed;
    return false;
}

bool Client::check(uint64_t now) {
    if (state==Phase::Idle || state==Phase::Closed || state==Phase::Failed) return false;
    if (now<lastMs || !live()) return fail();
    lastMs=now;
    if (state!=Phase::Ready && state!=Phase::Streaming && now-start>=TimeoutMs) return fail();
    return true;
}

bool Client::request(Phase next, int size) {
    if (!live() || size<=0 || size>int(sizeof(pb)) || txn==UINT16_MAX) return fail();
    int n=rw_ssc_qmi_encode_req(++txn,pb,uint16_t(size),RW_SSC_QMI_REPORT_TYPE_LARGE,wire,sizeof(wire));
    if (n<=0 || n>int(sizeof(wire))) return fail();
    state=next;
    start=lastMs;
    acknowledged=indicated=false;
    // A transport error after publication cannot prove non-delivery.
    if (next==Phase::Enabling) outstanding=true;
    if (!owner.send(owner.context,owner.endpoint,wire,size_t(n)) || !live()) return fail();
    return true;
}

bool Client::open(Kind sensor, const Owner &grant, uint64_t now) {
    const auto &e=grant.endpoint;
    if (state!=Phase::Idle || unsigned(sensor)>=sizeof(inventory)/sizeof(inventory[0]) ||
        !grant.send || !grant.live || !e.generation || e.service!=RW_SSC_QRTR_SERVICE ||
        e.node>=UINT32_MAX-1 || !e.port || e.port>=UINT32_MAX-1 ||
        !e.localPort || e.localPort>=UINT32_MAX-1) return false;
    owner=grant;
    lastMs=now;
    kind=sensor;
    return request(Phase::Lookup,rw_ssc_pb_encode_suid_req(inventory[unsigned(kind)].type,
                                                        false,true,pb,sizeof(pb)));
}

const rw_ssc_attr_info *Client::attributes() const {
    return (state==Phase::Ready || state==Phase::Streaming) && live() ? &attr : nullptr;
}

bool Client::enable(uint32_t rate, uint64_t now) {
    if (state!=Phase::Ready || !check(now)) return false;
    if (attr.stream_type==RW_SSC_STREAM_ON_CHANGE) {
        if (rate || (kind!=Kind::Light && kind!=Kind::Proximity)) return false;
        return request(Phase::Enabling,rw_ssc_pb_encode_enable_onchange(uid,pb,sizeof(pb)));
    }
    for (unsigned i=0;i<attr.rate_count;++i) {
        if (rate && rate==attr.rates_milli_hz[i])
            return request(Phase::Enabling,rw_ssc_pb_encode_enable_continuous(uid,rate,pb,sizeof(pb)));
    }
    return false;
}

bool Client::stop(uint64_t now) {
    if (state==Phase::Closed) return true;
    if (!check(now)) return false;
    closing=true;
    if (state==Phase::Disabling || state==Phase::Enabling) return true;
    if (!outstanding) {state=Phase::Closed;return true;}
    return request(Phase::Disabling,rw_ssc_pb_encode_disable(uid,pb,sizeof(pb)));
}

bool Client::advance() {
    if (!acknowledged) return true;
    if (state==Phase::Lookup && indicated)
        return request(Phase::Attributes,rw_ssc_pb_encode_attr_req(uid,pb,sizeof(pb)));
    if (state==Phase::Attributes && indicated) state=Phase::Ready;
    else if (state==Phase::Enabling) {
        state=Phase::Streaming;
        if (closing) return stop(lastMs);
    } else if (state==Phase::Disabling) {
        outstanding=false;
        state=Phase::Closed;
    }
    return true;
}

void Client::event(void *ctx,rw_ssc_suid src,uint32_t id,uint64_t ticks,
                   const uint8_t *data,size_t bytes) {
    auto &d=*static_cast<Delivery *>(ctx);
    auto &c=d.client;
    if (!d.valid) return;
    d.valid=false;
    const auto &target=inventory[unsigned(c.kind)];
    if (!same(src,c.state==Phase::Lookup?lookup:c.uid)) return;
    if (id==RW_SSC_MSG_ERROR_EVENT) {d.remoteError=true;return;}
    if (!data || !bytes) return;
    if (c.state==Phase::Lookup) {
        rw_ssc_suid_event value{};
        if (d.matched || id!=RW_SSC_MSG_SUID_EVENT ||
            !rw_ssc_pb_decode_suid_event(data,bytes,&value) || strcmp(value.data_type,target.type) ||
            value.suid_count!=1 || same(value.suids[0],lookup) || !(value.suids[0].low|value.suids[0].high))
            return;
        d.found=value.suids[0];
        d.valid=d.matched=true;
        return;
    }
    if (c.state==Phase::Attributes) {
        if (d.matched || id!=RW_SSC_MSG_ATTR_EVENT ||
            !rw_ssc_pb_decode_attr_event(data,bytes,&d.info) || !d.info.has_available ||
            !d.info.available || !d.info.has_stream_type || strcmp(d.info.name,target.model) ||
            d.info.stream_type>RW_SSC_STREAM_ON_CHANGE ||
            (d.info.stream_type==RW_SSC_STREAM_CONTINUOUS && !d.info.rate_count)) return;
        d.valid=d.matched=true;
        return;
    }
    if (c.state!=Phase::Streaming || c.closing) return;
    if (id==RW_SSC_MSG_PHYS_CONFIG_EVENT) {d.valid=true;return;}
    const auto i=d.batch.count;
    if (i>=RW_SSC_MAX_IND_EVENTS || ticks<=(i?d.batch.samples[i-1].ticks:c.lastTicks)) return;
    Sample s{ticks,{},-1,-1};
    if (c.kind==Kind::Proximity) {
        rw_ssc_prox_event v{};
        if ((id!=RW_SSC_MSG_PROX_EVENT && id!=RW_SSC_MSG_PROX_EVENT_REC) ||
            !rw_ssc_pb_decode_prox_event(data,bytes,&v) || (v.near!=0 && v.near!=1)) return;
        s.nearState=v.near;
    } else {
        rw_ssc_std_event v{};
        const unsigned axes=c.kind==Kind::Light ? 1 : 3;
        if (id!=RW_SSC_MSG_STD_EVENT || !rw_ssc_pb_decode_std_sensor_event(data,bytes,&v) ||
            v.count<axes || v.total_count!=v.count || (axes==1 && v.val_milli[0]<0)) return;
        for (unsigned j=0;j<axes;++j) {
            if (!v.val_valid[j] || v.val_milli[j]<INT32_MIN || v.val_milli[j]>INT32_MAX) return;
            s.milli[j]=int32_t(v.val_milli[j]);
        }
        if (v.has_accuracy) s.accuracy=v.accuracy;
    }
    d.batch.samples[i]=s;
    d.batch.count=i+1;
    d.valid=true;
}

bool Client::receive(const Endpoint &from, const uint8_t *bytes, size_t n, uint64_t now, Batch &out) {
    out.count=0;
    if (!from.matches(owner.endpoint) || !check(now) || !framed(bytes,n)) return false;
    if (bytes[0]==RW_SSC_QMI_TYPE_RESP) {
        rw_ssc_qmi_resp ack{};
        if (acknowledged || !rw_ssc_qmi_decode_resp(bytes,n,&ack) || ack.txn_id!=txn) return false;
        // A matching transaction on another client cannot fail this session.
        if (haveId && ack.has_client_id && ack.client_id!=clientId) return false;
        if (ack.error || ack.result || (ack.has_sns_result && ack.sns_result)) return fail();
        if (!ack.has_client_id) return false;
        if (!live()) return fail();
        haveId=acknowledged=true;
        clientId=ack.client_id;
    } else {
        rw_ssc_qmi_ind ind{};
        if (!rw_ssc_qmi_decode_ind(bytes,n,&ind) || !ind.has_client_id ||
            (haveId && ind.client_id!=clientId) || indicated) return false;
        Delivery delivery{*this,out};
        const int count=rw_ssc_pb_decode_event_msg(ind.pb_data,ind.pb_len,event,&delivery);
        if (!live() || delivery.remoteError) {out.count=0;return fail();}
        if (count<=0 || !delivery.valid) {out.count=0;return false;}
        if (state==Phase::Lookup) uid=delivery.found;
        if (state==Phase::Attributes) attr=delivery.info;
        indicated=delivery.matched;
        clientId=ind.client_id;
        haveId=true;
        if (out.count) lastTicks=out.samples[out.count-1].ticks;
    }
    return advance();
}
} // namespace nx_ssc
