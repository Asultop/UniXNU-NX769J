// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jVmReport.h"
#include <cassert>
#include <cstring>

int main() {
    Nx769jVmReport::Snapshot snapshot{
        32768, 4096, 8192, 6144, 12288, 1024, 512, 7168, 128ull << 20, 4096, 12345678
    };
    char line[512] = {};
    const int length = Nx769jVmReport::format(line, sizeof(line), snapshot);
    assert(length > 0 && length < int(sizeof(line)));
    assert(std::strstr(line, "max_bytes=134217728") != nullptr);
    assert(std::strstr(line, "page_size=4096") != nullptr);
    assert(std::strstr(line, "free=4096") != nullptr);
    assert(std::strstr(line, "available_bytes=29360128") != nullptr);
    assert(std::strstr(line, "sample_us=12345678") != nullptr);
    snapshot.maxBytes = 14904442880ull;
    snapshot.availablePages = 3u << 20;
    assert(Nx769jVmReport::format(line, sizeof(line), snapshot) > 0);
    assert(std::strstr(line, "max_bytes=14904442880") != nullptr);
    assert(std::strstr(line, "available_bytes=12884901888") != nullptr);
    assert(Nx769jVmReport::format(line, 32, snapshot) < 0);
    assert(Nx769jVmReport::format(nullptr, sizeof(line), snapshot) < 0);
    assert(Nx769jVmReport::format(line, 0, snapshot) < 0);
    snapshot.pageSize = 0;
    assert(Nx769jVmReport::format(line, sizeof(line), snapshot) < 0);
    return 0;
}
