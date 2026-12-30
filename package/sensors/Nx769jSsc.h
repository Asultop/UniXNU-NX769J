// SPDX-License-Identifier: BSD-2-Clause-Patent
// One serialized owner per dedicated ADSP IPCRTR client, one sensor per
// client. The transport owns the channel, routing and session generation.
#pragma once
#include "redwood_sensors.h"

namespace nx_ssc {
enum class Kind : uint8_t { Accel, Gyro, Mag, Light, Proximity };
enum class Phase : uint8_t {
    Idle, Lookup, Attributes, Ready, Enabling, Streaming, Disabling, Closed, Failed
};

struct Endpoint {
    uint64_t generation;
    uint32_t service, node, port, localPort;
    bool matches(const Endpoint &e) const {
        return generation == e.generation && service == e.service && node == e.node &&
               port == e.port && localPort == e.localPort;
    }
};

struct Owner {
    Endpoint endpoint;
    void *context;
    // Verify the current authenticated ADSP generation, the service
    // announcement and the exclusive AP port. Never reenter the client.
    bool (*live)(void *, const Endpoint &);
    // Copy the complete QMI datagram synchronously. No retained pointers.
    bool (*send)(void *, const Endpoint &, const uint8_t *, size_t);
};

struct Sample {
    uint64_t ticks;          // Unmodified SSC time. No host-time substitution.
    int32_t milli[3];        // m/s^2, rad/s, microtesla or lux, times 1000.
    int32_t accuracy;        // -1 if absent.
    int32_t nearState;       // Proximity is a state, not a distance in mm.
};

struct Batch {
    Sample samples[RW_SSC_MAX_IND_EVENTS];
    unsigned count;
};

// Keep the client and the output batch outside the kernel stack. The
// transport must not release a possibly active stream on a local failure.
class Client final {
public:
    Client() = default;
    Client(const Client &) = delete;
    Client &operator=(const Client &) = delete;
    bool open(Kind, const Owner &, uint64_t nowMs);
    bool enable(uint32_t milliHz, uint64_t nowMs);
    bool receive(const Endpoint &, const uint8_t *, size_t, uint64_t nowMs, Batch &);
    bool check(uint64_t nowMs);
    bool stop(uint64_t nowMs);
    Phase phase() const {return state;}
    bool mayBeStreaming() const {return outstanding;}
    const rw_ssc_attr_info *attributes() const;
private:
    Owner owner{};
    Kind kind{};
    Phase state = Phase::Idle;
    rw_ssc_suid uid{};
    rw_ssc_attr_info attr{};
    uint8_t pb[RW_SSC_MAX_REQ_PB]{}, wire[RW_SSC_MAX_QMI_REQ]{};
    uint64_t start=0, lastMs=0, lastTicks=0, clientId=0;
    uint16_t txn=0;
    bool acknowledged=false, indicated=false, haveId=false, outstanding=false, closing=false;

    struct Delivery;
    static void event(void *, rw_ssc_suid, uint32_t, uint64_t, const uint8_t *, size_t);
    bool request(Phase, int);
    bool advance();
    bool live() const;
    bool fail();
};
} // namespace nx_ssc
