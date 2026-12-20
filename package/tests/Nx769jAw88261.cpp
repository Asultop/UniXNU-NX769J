// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host fixture for the read-only NX769J AW88261 chip-ID probe. No MMIO,
// device, PMIC or profile write is performed: the fake GENI engine only
// services the read transaction that GeniI2c already defines.
#include "../audio/Nx769jAw88261.h"
#include "../usb/GeniI2c.h"
#include <array>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <vector>

static unsigned checks;
#define CHECK(x)                                                                                       \
    do {                                                                                               \
        if (!(x)) {                                                                                    \
            std::fprintf(stderr, "%s:%d: %s\n", __FILE__, __LINE__, #x);                              \
            std::exit(1);                                                                              \
        }                                                                                              \
        ++checks;                                                                                      \
    } while (0)

namespace {

struct Write { std::uint32_t reg, value; };

struct FakeGeni {
    std::array<std::uint32_t, 4096> regs = {};
    std::vector<Write> writes;
    std::uint32_t rx_word = 0;
    std::uint32_t rx_words = 1;

    static std::uint32_t read(void *ctx, std::uint32_t reg) {
        FakeGeni &f = *static_cast<FakeGeni *>(ctx);
        switch (reg) {
        case GENI_FW_REVISION: return GENI_PROTO_I2C << 8;
        case GENI_CLK_CFG: return 1;
        case GENI_SCL_COUNTERS: return 0x100;
        case GENI_HW_PARAM_0: return 16u << 16;
        case GENI_HW_PARAM_1: return 16u << 16;
        case GENI_TX_FIFO_STATUS: return 0;
        case GENI_RX_FIFO_STATUS: return f.rx_words;
        case GENI_RX_FIFO: return f.rx_word;
        default: return f.regs[reg / 4];
        }
    }
    static void write(void *ctx, std::uint32_t reg, std::uint32_t value) {
        FakeGeni &f = *static_cast<FakeGeni *>(ctx);
        f.regs[reg / 4] = value;
        f.writes.push_back({reg, value});
    }
    GeniIo io() { return {read, write, this}; }
    unsigned count(std::uint32_t reg) const {
        unsigned n = 0;
        for (const Write &w : writes) n += w.reg == reg;
        return n;
    }
    std::vector<std::uint32_t> commands() const {
        std::vector<std::uint32_t> out;
        for (const Write &w : writes) if (w.reg == GENI_M_CMD0) out.push_back(w.value);
        return out;
    }
};

struct FakeResult {
    FakeGeni fake;
    Nx769jAw88261Probe probe = {};
    GeniIo geni = {};
    std::uint32_t config = 0;
};

void begin(FakeResult &r, std::uint8_t address, std::uint32_t rx_word) {
    r.fake.rx_word = rx_word;
    r.geni = r.fake.io();
    CHECK(nx769j_aw88261_probe_begin(&r.probe, &r.geni, address, &r.config) ==
          Nx769jAw88261Pending);
    CHECK(r.probe.address == address);
    CHECK((r.config >> 24) == GENI_PROTO_I2C && (r.config & 1u) == 1u);
    const auto commands = r.fake.commands();
    CHECK(commands.size() == 1);
    CHECK((commands[0] >> 27) == GENI_OP_WRITE);
    CHECK(((commands[0] >> 9) & 0x7fu) == address);
    CHECK(commands[0] & GENI_STOP_STRETCH);
    CHECK(nx769j_aw88261_probe_event(&r.probe, GENI_M_TX_WATERMARK | GENI_M_CMD_DONE) ==
          Nx769jAw88261Pending);
    const auto after = r.fake.commands();
    CHECK(after.size() == 2);
    CHECK((after[1] >> 27) == GENI_OP_READ);
    CHECK(((after[1] >> 9) & 0x7fu) == address);
    CHECK(!(after[1] & GENI_STOP_STRETCH));
}

} // namespace

int main() {
    CHECK(nx769j_aw88261_address_valid(NX769J_AW88261_BOTTOM_LEFT));
    CHECK(nx769j_aw88261_address_valid(NX769J_AW88261_TOP_RIGHT));
    CHECK(!nx769j_aw88261_address_valid(0x6a));
    CHECK(!nx769j_aw88261_address_valid(0x00));
    CHECK(nx769j_aw88261_decode_pid(0x1321u) == NX769J_AW88261_PID_2113);
    CHECK(nx769j_aw88261_decode_pid(0x1320u) == NX769J_AW88261_PID_2013);
    CHECK(nx769j_aw88261_supported_pid(NX769J_AW88261_PID_2113));
    CHECK(nx769j_aw88261_supported_pid(NX769J_AW88261_PID_2013));
    CHECK(!nx769j_aw88261_supported_pid(0x1234u));

    {
        FakeResult r;
        begin(r, NX769J_AW88261_TOP_RIGHT, 0x1321u);
        CHECK(nx769j_aw88261_probe_event(&r.probe, GENI_M_CMD_DONE | GENI_M_RX_LAST) ==
              Nx769jAw88261Supported);
        CHECK(r.probe.pid == NX769J_AW88261_PID_2113);
        CHECK(r.probe.state == Nx769jAw88261Supported);
        // Repeating a completed status is inert.
        CHECK(nx769j_aw88261_probe_event(&r.probe, GENI_M_CMD_DONE) == Nx769jAw88261Supported);
        CHECK(r.fake.commands().size() == 2);
        // The only I2C commands target 0x34, and there is no value-write phase.
        for (std::uint32_t command : r.fake.commands())
            CHECK(((command >> 9) & 0x7fu) == NX769J_AW88261_TOP_RIGHT);
    }

    {
        FakeResult r;
        begin(r, NX769J_AW88261_BOTTOM_LEFT, 0x1320u);
        CHECK(nx769j_aw88261_probe_event(&r.probe, GENI_M_CMD_DONE | GENI_M_RX_LAST) ==
              Nx769jAw88261Supported);
        CHECK(r.probe.pid == NX769J_AW88261_PID_2013);
    }

    {
        FakeResult r;
        begin(r, NX769J_AW88261_TOP_RIGHT, 0x3412u);
        CHECK(nx769j_aw88261_probe_event(&r.probe, GENI_M_CMD_DONE | GENI_M_RX_LAST) ==
              Nx769jAw88261Unsupported);
        CHECK(r.probe.pid == 0x1234u);
    }

    {
        FakeGeni fake;
        GeniIo geni = fake.io();
        Nx769jAw88261Probe probe = {};
        CHECK(nx769j_aw88261_probe_begin(&probe, &geni, 0x6a, nullptr) ==
              Nx769jAw88261Failed);
        CHECK(fake.writes.empty());
        CHECK(nx769j_aw88261_probe_begin(nullptr, &geni, NX769J_AW88261_TOP_RIGHT, nullptr) ==
              Nx769jAw88261Failed);
        CHECK(nx769j_aw88261_probe_begin(&probe, nullptr, NX769J_AW88261_TOP_RIGHT, nullptr) ==
              Nx769jAw88261Failed);
    }

    {
        FakeResult r;
        begin(r, NX769J_AW88261_TOP_RIGHT, 0x1321u);
        CHECK(nx769j_aw88261_probe_event(&r.probe, GENI_M_GP_IRQ) == Nx769jAw88261Failed);
        CHECK(r.probe.state == Nx769jAw88261Failed);
    }

    {
        FakeResult r;
        begin(r, NX769J_AW88261_BOTTOM_LEFT, 0x1321u);
        CHECK(nx769j_aw88261_probe_timeout(&r.probe) == Nx769jAw88261Pending);
        CHECK(nx769j_aw88261_probe_event(&r.probe, GENI_M_CMD_CANCEL) == Nx769jAw88261Failed);
    }

    std::printf("PASS NX769J AW88261 read-only PID probe (%u checks)\n", checks);
    return 0;
}
