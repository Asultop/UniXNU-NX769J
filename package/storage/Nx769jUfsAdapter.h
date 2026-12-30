// SPDX-License-Identifier: BSD-2-Clause-Patent
// Fresh storage-service boundary for the native driver framework.
#pragma once
#include "Nx769jLoaderUfs.h"
#include "../drivers/Nx769jDriverManager.h"
namespace nx769j_ufs_adapter {
using namespace nx769j_loader_ufs;
struct Backend {
    void *context;
    uint64_t (*controller)(void *);
    bool (*idle)(void *);
    bool (*captureUefiList)(void *, TransferList &);
    TransferList (*loaderList)(void *);
    bool (*programLoaderList)(void *, const TransferList &);
    bool (*listIsLoader)(void *, const TransferList &);
    bool (*listIsUefi)(void *, const TransferList &);
    bool (*restoreUefiList)(void *, const TransferList &);
    Status (*submit)(void *, const Request &, uint64_t, uint64_t, uint64_t);
    unsigned (*partitionCount)(void *);
    bool (*partition)(void *, unsigned, const char **, uint8_t *, uint64_t *, uint64_t *);
    uint64_t generation;
};
struct State {
    Backend *backend;
    bool probed, published, retired, armed, poisoned;
};
int initialize(State *, Backend *);
const struct nx_driver_ops &operations();
bool ready(const State *);
bool poisoned(const State *);
}
extern "C" const struct nx_driver_ops nx769j_driver_ops_storage;
