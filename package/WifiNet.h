// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once
#include "nw_abi.h"

namespace nx_wifi::net {
// Register before start. The single wireless executor calls all three
// lifecycle functions. Only ifnet output and ioctls may run concurrently.
const nw_wifi_events &events();
// Forward the native platform log from startup to catch nw_board_mac's
// generated-address fallback. Local assignment alone has no such meaning.
void observeLog(const char *line);
int attach(void (*wake)()); // stationReady(), once per boot. Returns a BSD errno.
void service();            // after each successful step
void detach();             // before nw_wifi_stop, including fault unwinds
} // namespace nx_wifi::net
