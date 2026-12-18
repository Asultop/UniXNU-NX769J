// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "../WifiTransport.h"
#include <cassert>
#include <cstring>

using namespace nx_wifi::transport;

#ifdef NX_WIFI_PCI
extern "C" int nx_wifi_test_vectors(const nw_board *, uint32_t, uint32_t);
#endif

static uint8_t cfg[4096];
static unsigned reads, writes, failAt;
static int readConfig(int off, int width, uint32_t *out) {
    assert(off >= 0 && off <= 4096 - width);
    if (++reads == failAt) return -1;
    *out = 0;
    std::memcpy(out, cfg + off, width);
    return 0;
}
static int writeConfig(int off, int width, uint32_t value) {
    assert(off >= 0 && off <= 4096 - width);
    ++writes;
    std::memcpy(cfg + off, &value, width);
    return 0;
}

int main() {
    static_assert(sizeof(nx769jWifiRails) / sizeof(nx769jWifiRails[0]) == 8);
    static_assert(sizeof(nx769jWifiPhySequence) / sizeof(nx769jWifiPhySequence[0]) == 114);
    alignas(4096) static uint8_t dma[8192];
    static uint8_t bar[0x200000];
    const uint8_t firmware[] = {1, 2, 3, 4};
    const Resources r = {readConfig, writeConfig, bar, 0x60400000, sizeof(bar),
                         dma, 0xa0000000, sizeof(dma), 0x100, 0x1401, 0x1401,
                         0xaffff040, 32, 1000, {firmware, 1}, {firmware, 2},
                         {firmware, 3}, {firmware, 4}};
    nw_board board{};
    lx_platform platform{};
    auto reject = [&](Resources bad) {
        assert(!bind(bad, board, platform));
        assert(!board.cfg_read && !platform.fw_get && !active.msi && !writes);
    };
    auto bad = r;
    bad.stream = 0x1400; reject(bad);
    bad = r; bad.itsDevice = 0x1400; reject(bad);
    bad = r; bad.requester = 0; reject(bad);
    bad = r; bad.arenaIova = 0xaffff000; reject(bad);
    bad = r; bad.arenaBytes = 0xfffff000; reject(bad);
    bad = r; bad.doorbellIova = 0xa0001040; reject(bad);
    bad = r; bad.doorbellIova = 0xb0000040; reject(bad);
    bad = r; bad.doorbellIova = 0xb0010000; reject(bad);
    bad = r; bad.firstEvent = 1; reject(bad);
    bad = r; bad.barAddress = 0x60200000; reject(bad);
    bad = r; bad.barAddress = 0x64000000; reject(bad);
    bad = r; bad.board.data = nullptr; reject(bad);
    bad = r; bad.amss.bytes = 0; reject(bad);
    bad = r; bad.amss.data = dma; reject(bad);
    bad = r; bad.regdb.data = bar + sizeof(bar) - 1; reject(bad);
    bad = r; bad.bar = dma; reject(bad);
    assert(!reads);
    auto reset = [] {
        std::memset(cfg, 0, sizeof(cfg));
        writeConfig(0, 4, 0x110717cb);
        writeConfig(4, 4, 0x100002);
        writeConfig(0x10, 4, 0x60400004);
        writeConfig(0x34, 1, 0x50);
        writeConfig(0x50, 4, 0x008a7005);
        writeConfig(0x70, 4, 0x00020010);
        writeConfig(0x78, 4, 0xabcdf010);
        writes = reads = failAt = 0;
    };
    const struct { int at; uint8_t byte; } changes[] = {
        {0, 0xff}, {4, 6}, {6, 0}, {0xe, 1}, {0x10, 1}, {0x14, 1},
        {0x34, 0x51}, {0x34, 0x10}, {0x51, 0x50}, {0x51, 0},
        {0x52, 0x88}, {0x52, 0x8b}, {0x70, 5}, {0x71, 0x50}, {0x71, 0x58}
    };
    for (auto change : changes) {
        reset();
        cfg[change.at] = change.byte;
        reject(r);
    }
    for (unsigned i = 1; i <= 8; ++i) {
        reset();
        failAt = i;
        reject(r);
    }
    reset();
    assert(bind(r, board, platform) && !writes && !bind(r, board, platform));
    assert(board.device_id == 0x1107 && board.msi_cap == 0x50 && board.bar == bar);
    uint32_t value, lo, hi, data;
    assert(!board.cfg_read(int(0x80000008u), 2, &value) && value == 0xf010);
    assert(!board.cfg_write(int(0x80000008u), 2, value & ~0x7000u));
    assert(!board.cfg_read(0x78, 4, &value) && value == 0xabcd8010);
    assert(!board.msi_target(&lo, &hi, &data) && lo == r.doorbellIova && !hi && data == 32);
    assert(board.cfg_write(board.msi_cap, 4, 0x00db7005) && writes == 1);
#ifdef NX_WIFI_PCI
    assert(nx_wifi_test_vectors(&board, lo, data));
#else
    assert(!board.cfg_write(board.msi_cap + 4, 4, lo));
    assert(!board.cfg_write(board.msi_cap + 8, 4, hi));
    assert(!board.cfg_write(board.msi_cap + 12, 4, data));
    assert(!board.cfg_write(board.msi_cap, 4, 0x00db7005));
#endif
    assert(!board.cfg_read(0x50, 4, &value) && value == 0x00db7005);
    assert(!board.cfg_read(0x54, 4, &value) && value == lo);
    assert(!board.cfg_read(0x58, 4, &value) && !value);
    assert(!board.cfg_read(0x5c, 4, &value) && value == data);
    assert(board.cfg_write(0x54, 4, lo + 4) && board.cfg_write(0x58, 4, 1));
    assert(board.cfg_write(0x5c, 4, data + 1) && board.cfg_write(0x50, 4, 0xffff));
    assert(board.cfg_write(4, 2, 6) && board.cfg_write(0x10, 4, 0));
    assert(board.cfg_read(4096, 4, &value) && board.cfg_read(-1, 1, &value));
    assert(board.cfg_read(0x51, 2, &value) && board.cfg_read(0x50, 3, &value));
    assert(board.cfg_read(int(0x80000014u), 1, &value) && writes == 5);
    assert(platform.dma_map(dma, sizeof(dma), 0) == r.arenaIova);
    assert(platform.dma_map(dma + 8191, 1, 0) == r.arenaIova + 8191);
    assert(!platform.dma_map(dma + 8191, 2, 0) && !platform.dma_map(dma, SIZE_MAX, 0));
    assert(!platform.dma_map(nullptr, 1, 0) && !platform.dma_map(dma, 0, 0));
    const uint8_t *bytes;
    size_t size;
    const char *paths[] = {"ath12k/WCN7850/hw2.0/amss.bin", "m3.bin", "board.bin", "regdb.bin"};
    for (unsigned i = 0; i < 4; ++i) {
        assert(!platform.fw_get(paths[i], &bytes, &size) && bytes == firmware && size == i + 1);
    }
    assert(platform.fw_get("board-2.bin", &bytes, &size) && !bytes && !size);
    assert(platform.fw_get("amss.bin.bak", &bytes, &size) && !bytes && !size);

    // Android 0000:01:00.0 has PM at 0x40, MSI at 0x50 and PCIe at
    // 0x70. Replay the capability chain after a cold reset and BAR assignment.
    active = {};
    reset();
    writeConfig(0x34, 1, 0x40);
    writeConfig(0x40, 4, 0xc8035001);
    writeConfig(0x50, 4, 0x010a7005);
    writeConfig(0x58, 4, 0x5aa5ffff);
    writeConfig(0x5c, 4, 0x04461000);
    writes = 0;
    Resources live = r;
    live.arenaIova = 0xa0001000;
    live.doorbellIova = 0xa0000040;
    live.firstEvent = 0;
    assert(bind(live, board, platform) && !active.wideMsi() && active.vectorMasks());
    assert(board.cfg_write(0x5c, 4, 0) && !writes);
    assert(!board.cfg_write(0x54, 4, live.doorbellIova));
    assert(!board.cfg_write(0x58, 4, 0));
    assert(board.cfg_write(0x50, 4, 0x015b7005));
    assert(!board.cfg_read(0x5c, 4, &value) && value == 0x04461000);
    assert(!board.cfg_read(0x58, 4, &value) && value == 0x5aa50000);
    writeConfig(0x5c, 4, 0);
    writeConfig(0x60, 4, 1);
    assert(board.cfg_write(0x50, 4, 0x015b7005));
    writeConfig(0x60, 4, 0);
#ifdef NX_WIFI_PCI
    assert(nx_wifi_test_vectors(&board, live.doorbellIova, live.firstEvent));
#else
    assert(!board.cfg_write(0x50, 4, 0x015b7005));
#endif
    assert(!board.cfg_read(0x50, 4, &value) && value == 0x015b7005);
    assert(board.cfg_write(0x58, 4, 0));
    assert(active.targetReady(false));
    active = {};
    reset();
    writeConfig(0x50, 4, 0x010a6005); // PM/PCIe alias inside MSI pending register.
    writeConfig(0x60, 4, 0x00020010);
    writes = 0;
    board = {};
    platform = {};
    reject(r);
}
