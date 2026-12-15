// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "PeerService.h"

namespace nx769j_power {
PeerService::Result PeerService::poll(Stamp when, Battmgr::Sample &sample, Battmgr::Supply &supply) {
    supply = {};
    const auto rc = poll(when, sample);
    if (rc != Result::Sample) return rc;
    if (sample.supply(when.ms, supply)) return rc;
    sample = {};
    return result_ = Result::InvalidSample;
}
} // namespace nx769j_power
