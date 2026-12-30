// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "ObserverPolicy.h"
namespace nx_resident_epss {
// Reuse the R89 firmware inventory and single-request-slot contract.
// Return a lower request only. Domain 0 also clocks the observer.
inline bool select(const nx769j_epss::Table &table,unsigned domain,uint32_t enable,
    uint32_t control,uint32_t request,unsigned cap,unsigned &selected) {
    if(domain<1 || domain>3 || !table.matches(domain) || enable==UINT32_MAX || !(enable&1) ||
        control==UINT32_MAX || (control&1) || !table.containsRequest(request) ||
        cap<table.lowest || cap>table.highest)return false;
    unsigned row=table.atMost(cap);
    unsigned current=(table.words[request]&255u)*nx769j_epss::XoKHz;
    selected=current>table.khz[row]?table.index[row]:request;
    return true;
}
}
