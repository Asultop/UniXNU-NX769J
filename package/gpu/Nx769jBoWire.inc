// SPDX-License-Identifier: BSD-2-Clause-Patent
// Included by the 24A446 IOMemoryDescriptor.cpp. The GPU has just created
// a private IOBufferMemoryDescriptor and has not published or mapped it.
#if !defined(NX769J_RESIDENT_IO) || NX769J_RESIDENT_IO != 1 || NX769J_GPU_BO_PREFIX != 1
#error "The BO prefix requires the NX769J Resident I/O path"
#endif

namespace {
struct NxBoWire {
    // Only the owning thread reads the fields below owner. Contenders
    // always take stock prepare(). No additional lock covers page waits.
    thread_t owner;
    const IOGeneralMemoryDescriptor *descriptor;
    const void *upl, *pages, *count;
    bool selected;
    bool invoked;

    bool begin(const IOGeneralMemoryDescriptor *d) {
        thread_t empty = nullptr, thread = current_thread();
        if (!d || !thread || !__atomic_compare_exchange_n(&owner, &empty, thread, false,
                __ATOMIC_ACQ_REL, __ATOMIC_ACQUIRE)) return false;
        descriptor = d;
        return true;
    }
    bool owned() const {
        const auto active = __atomic_load_n(&owner, __ATOMIC_ACQUIRE);
        return active && active == current_thread();
    }
    bool arm(const IOGeneralMemoryDescriptor *d, const void *u, const void *p, const void *n) {
        if (!owned() || d != descriptor || invoked || !u || !p || !n) return false;
        invoked = true;
        pages = p;
        count = n;
        upl = u;
        return true;
    }
    void disarm() {
        upl = pages = count = nullptr;
    }
    unsigned finish() {
        const unsigned result = selected ? 2u : invoked ? 1u : 0u;
        disarm();
        descriptor = nullptr;
        selected = invoked = false;
        __atomic_store_n(&owner, static_cast<thread_t>(nullptr), __ATOMIC_RELEASE);
        return result;
    }
};
static NxBoWire nxBoWire;
}

extern "C" IOReturn nx769j_bo_prepare_prefix_path(IOBufferMemoryDescriptor *, uint8_t *);
extern "C" bool nx769j_bo_claim_prefix(const void *, const void *, const void *);

extern "C" bool
nx769j_bo_claim_prefix(const void *slot, const void *pages, const void *count)
{
    if (!nxBoWire.owned() || !slot || slot != nxBoWire.upl || pages != nxBoWire.pages ||
        count != nxBoWire.count || nxBoWire.selected) return false;
    nxBoWire.selected = true;
    return true;
}

extern "C" IOReturn
nx769j_bo_prepare_prefix_path(IOBufferMemoryDescriptor *descriptor, uint8_t *path)
{
    if (!descriptor || !path) return kIOReturnBadArgument;
    *path = 0;
    if (descriptor->getCapacity() != (82ULL << 20) || descriptor->getLength() != (82ULL << 20) ||
        !nxBoWire.begin(descriptor)) return descriptor->prepare();
    const IOReturn result = descriptor->prepare();
    *path = static_cast<uint8_t>(nxBoWire.finish());
    return result;
}
