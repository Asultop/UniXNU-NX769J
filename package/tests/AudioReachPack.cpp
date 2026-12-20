// SPDX-License-Identifier: BSD-2-Clause-Patent
// Host fixture for package/audio/PadAudioReach.c: the APM packet builders, their refusal paths, the
// frame-size and DMA-align property block, and the answer parser.
//
// The expected bytes below are not typed from reading the port. They are the output of the reference
// implementation itself: 3rds/UniXNU-caihong-breezeczz/package/PadAudioReach.c compiled unmodified as
// C11 against this repository's package/ShengGpr.h, with its dangling ../sources/UniXNU-sheng/package/
// ShengGpr.h include satisfied, and every builder called once with the fixed argument set in main():
// port 1, token 0x1234, format {48000 Hz, 32 bits, 8 channels}, map address 0x00000000a0001000 with
// 0x2801 bytes, handle 0x42 and a 0x1000-byte write. Each array is therefore the reference byte
// layout; a mismatch here is a port defect, never an updated expectation. The staging copy lived in
// the untracked out/audio-reach/ref (the reference file beside a copy of package/ShengGpr.h at
// sources/UniXNU-sheng/package/), and the reference was linked with package/ShengGpr.c for gpr_decode.
#include "../audio/PadAudioReach.h"
#include "../ShengGpr.h"
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>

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

constexpr std::uint32_t Port = 1;
constexpr std::uint32_t Token = 0x1234;
constexpr std::uint32_t Rate = 48000;
constexpr std::uint16_t Bits = 32;
constexpr std::uint16_t Channels = 8;
constexpr std::uint64_t MapAddress = 0x00000000a0001000ull;
constexpr std::uint32_t MapBytes = 0x2801;      // rounds up to 0x3000
constexpr std::uint32_t Handle = 0x42;
constexpr std::uint32_t WriteBytes = 0x1000;

// The TDM interface block the reference hardcodes for OPD2404 (reference .c lines 38-41 and 177-191,
// reference header lines 5-10: LPAIF 0, SECONDARY 1, SHORT_SYNC with INTERNAL sync, mask 0xff, 8
// slots of 32 bits, no delay, no inversion, no output enable). NX769J supplies its own values from a
// device measurement; see package/audio/README.md.
PadArTdmIntf reference_tdm()
{
    PadArTdmIntf t = {};
    t.lpaif = 0;
    t.tdm_interface = 1;
    t.sync_type = 1;
    t.sync_mode = 1;
    t.slot_mask = 0xff;
    t.num_slots = 8;
    t.slot_width = 32;
    t.sync_data_delay = 0;
    t.sync_invert = 0;
    t.ctrl_data_out_enable = 0;
    return t;
}

PadArFormat reference_format()
{
    PadArFormat f = {};
    f.rate = Rate;
    f.bits = Bits;
    f.channels = Channels;
    return f;
}

PadArI2sIntf nx769j_i2s()
{
    PadArI2sIntf i = {};
    i.lpaif = PAD_AR_NX769J_I2S_LPAIF;
    i.i2s_interface = PAD_AR_NX769J_I2S_INTERFACE; // aw882xx is linked by pri_mi2s_rx
    i.data_line = PAD_AR_NX769J_I2S_DATA_LINE;
    i.ws_source = PAD_AR_NX769J_I2S_WS_SOURCE;
    return i;
}

PadArFormat nx769j_i2s_format()
{
    PadArFormat f = {};
    f.rate = PAD_AR_NX769J_I2S_RATE;
    f.bits = PAD_AR_NX769J_I2S_BITS; // factory ACF I2SCTRL values select 64fs
    f.channels = PAD_AR_NX769J_I2S_CHANNELS;
    return f;
}

std::uint32_t le32(const std::uint8_t *p)
{
    return std::uint32_t(p[0]) | std::uint32_t(p[1]) << 8 | std::uint32_t(p[2]) << 16 |
           std::uint32_t(p[3]) << 24;
}

const char *hex(const std::uint8_t *p, std::uint32_t n)
{
    static char text[256];
    unsigned used = 0;
    for (std::uint32_t i = 0; i < n && used + 4 < sizeof text; ++i)
        used += unsigned(std::snprintf(text + used, sizeof text - used, "%02x", p[i]));
    text[used] = 0;
    return text;
}

// The APM command payload of one packet: 24-byte GPR header, then the command header whose last word
// is the payload size (reference .c lines 80-84). Parameter blocks follow, each 16 bytes of header
// plus its size field, padded to eight bytes.
struct Param {
    std::uint32_t at, iid, id, size;
};

unsigned params(const std::uint8_t *p, std::uint32_t n, Param *out, unsigned max)
{
    if (n < 40) return 0;
    unsigned count = 0;
    std::uint32_t at = 40;
    while (at + 16 <= n && count < max) {
        Param &q = out[count++];
        q.at = at;
        q.iid = le32(p + at);
        q.id = le32(p + at + 4);
        q.size = le32(p + at + 8);
        if (q.size > n - at - 16) return count; // truncated: the caller checks the walk end
        at += 16 + q.size;
    }
    return at == n ? count : 0;
}

// Every builder's packet: one GPR header for an ADSP destination from the APPS domain on the requested
// port and token, with the packet size covering exactly the bytes written.
void check_header(const std::uint8_t *p, std::uint32_t n, std::uint32_t opcode, std::uint32_t dst)
{
    GprPacket g = {};
    CHECK(gpr_decode(p, n, &g) == GprOk);
    CHECK(g.size == n && g.header_bytes == GPR_HEADER_BYTES && g.payload_bytes == n - GPR_HEADER_BYTES);
    CHECK(g.dst_domain == GPR_DOMAIN_ADSP && g.src_domain == GPR_DOMAIN_APPS);
    CHECK(g.src_port == Port && g.dst_port == dst);
    CHECK(g.token == Token && g.opcode == opcode);
}

// The parameter-carrying commands also write the APM command header, whose fourth word is the size of
// everything after it (reference .c lines 80-82). MEM_MAP, MEM_UNMAP and WRITE carry a bare command
// body instead (reference lines 280-314), so they do not.
void check_command(const std::uint8_t *p, std::uint32_t n) { CHECK(le32(p + 36) == n - 40); }

} // namespace

static const uint8_t kSpeakerOpen[] = {
    0x60, 0x28, 0x01, 0x00, 0x02, 0x03, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x34, 0x12, 0x00, 0x00, 0x00, 0x10, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x01, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x10, 0x00, 0x08,
    0x30, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x05, 0x40, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00, 0x0e, 0x10, 0x00, 0x08,
    0x04, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x0f, 0x10, 0x00, 0x08,
    0x04, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x10, 0x10, 0x00, 0x08,
    0x04, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x00, 0x10, 0x00, 0x08, 0x40, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x05, 0x40, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00,
    0x11, 0x10, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x10, 0x00, 0x0b, 0x12, 0x10, 0x00, 0x08, 0x04, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x13, 0x10, 0x00, 0x08, 0x04, 0x00, 0x00, 0x00,
    0x00, 0x20, 0x00, 0x00, 0x14, 0x10, 0x00, 0x08, 0x04, 0x00, 0x00, 0x00,
    0x02, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x02, 0x10, 0x00, 0x08,
    0x18, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x05, 0x40, 0x00, 0x00, 0x05, 0x40, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x0e, 0x10, 0x00, 0x07, 0x51, 0x60, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x03, 0x10, 0x00, 0x08, 0x20, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x51, 0x60, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x15, 0x10, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x04, 0x10, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};
static constexpr uint32_t kSpeakerOpenBytes = 296;

static const uint8_t kSpeakerCfg[] = {
    0x60, 0xa8, 0x00, 0x00, 0x02, 0x03, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x34, 0x12, 0x00, 0x00, 0x06, 0x10, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x80, 0x00, 0x00, 0x00, 0x51, 0x60, 0x00, 0x00, 0x1b, 0x10, 0x00, 0x08,
    0x20, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x01, 0x00, 0xff, 0x00, 0x00, 0x00,
    0x08, 0x00, 0x20, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x51, 0x60, 0x00, 0x00, 0x17, 0x10, 0x00, 0x08,
    0x10, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x80, 0xbb, 0x00, 0x00,
    0x20, 0x00, 0x08, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x51, 0x60, 0x00, 0x00, 0x18, 0x10, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x51, 0x60, 0x00, 0x00, 0x6a, 0x10, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};
static constexpr uint32_t kSpeakerCfgBytes = 168;

static const uint8_t kPlaybackOpen[] = {
    0x60, 0x98, 0x01, 0x00, 0x02, 0x03, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x34, 0x12, 0x00, 0x00, 0x00, 0x10, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x70, 0x01, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x10, 0x00, 0x08,
    0x30, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x40, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00, 0x0e, 0x10, 0x00, 0x08,
    0x04, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x0f, 0x10, 0x00, 0x08,
    0x04, 0x00, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x10, 0x10, 0x00, 0x08,
    0x04, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x00, 0x10, 0x00, 0x08, 0x40, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x01, 0x40, 0x00, 0x00, 0x04, 0x00, 0x00, 0x00,
    0x11, 0x10, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x10, 0x00, 0x0b, 0x12, 0x10, 0x00, 0x08, 0x04, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x13, 0x10, 0x00, 0x08, 0x04, 0x00, 0x00, 0x00,
    0x00, 0x20, 0x00, 0x00, 0x14, 0x10, 0x00, 0x08, 0x04, 0x00, 0x00, 0x00,
    0x02, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x02, 0x10, 0x00, 0x08,
    0x28, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x40, 0x00, 0x00, 0x01, 0x40, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00,
    0x00, 0x10, 0x00, 0x07, 0x01, 0x60, 0x00, 0x00, 0x05, 0x10, 0x00, 0x07,
    0x02, 0x60, 0x00, 0x00, 0x03, 0x10, 0x00, 0x07, 0x03, 0x60, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x03, 0x10, 0x00, 0x08, 0x50, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00, 0x01, 0x60, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x15, 0x10, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x02, 0x60, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x15, 0x10, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x03, 0x60, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x15, 0x10, 0x00, 0x08, 0x08, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x04, 0x10, 0x00, 0x08, 0x38, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x03, 0x00, 0x00, 0x00, 0x01, 0x60, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x02, 0x60, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00,
    0x02, 0x60, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x03, 0x60, 0x00, 0x00,
    0x02, 0x00, 0x00, 0x00, 0x03, 0x60, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x51, 0x60, 0x00, 0x00, 0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};
static constexpr uint32_t kPlaybackOpenBytes = 408;

static const uint8_t kPlaybackCfg[] = {
    0x60, 0x98, 0x00, 0x00, 0x02, 0x03, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x34, 0x12, 0x00, 0x00, 0x06, 0x10, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x70, 0x00, 0x00, 0x00, 0x02, 0x60, 0x00, 0x00, 0x08, 0x10, 0x00, 0x08,
    0x28, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x00, 0x10, 0x00, 0x09, 0x18, 0x00, 0x00, 0x00, 0x20, 0x00, 0x01, 0x00,
    0x20, 0x00, 0x1f, 0x00, 0x01, 0x00, 0x01, 0x00, 0x00, 0x00, 0x08, 0x00,
    0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x00, 0x00, 0x00, 0x00,
    0x03, 0x60, 0x00, 0x00, 0x08, 0x10, 0x00, 0x08, 0x28, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x10, 0x00, 0x09,
    0x18, 0x00, 0x00, 0x00, 0x20, 0x00, 0x01, 0x00, 0x20, 0x00, 0x1f, 0x00,
    0x01, 0x00, 0x03, 0x00, 0x00, 0x00, 0x08, 0x00, 0x01, 0x02, 0x03, 0x04,
    0x05, 0x06, 0x07, 0x08, 0x00, 0x00, 0x00, 0x00,
};
static constexpr uint32_t kPlaybackCfgBytes = 152;

static const uint8_t kShmemCfg[] = {
    0x60, 0x60, 0x00, 0x00, 0x02, 0x03, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x60, 0x00, 0x00, 0x34, 0x12, 0x00, 0x00, 0x06, 0x10, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x38, 0x00, 0x00, 0x00, 0x01, 0x60, 0x00, 0x00, 0x0c, 0x10, 0x00, 0x08,
    0x28, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x00, 0x10, 0x00, 0x09, 0x2c, 0x00, 0x00, 0x00, 0x80, 0xbb, 0x00, 0x00,
    0x20, 0x00, 0x01, 0x00, 0x20, 0x00, 0x1f, 0x00, 0x01, 0x00, 0x08, 0x00,
    0x01, 0x02, 0x03, 0x04, 0x05, 0x06, 0x07, 0x08, 0x00, 0x00, 0x00, 0x00,
};
static constexpr uint32_t kShmemCfgBytes = 96;

static const uint8_t kGraphStart[] = {
    0x60, 0x40, 0x00, 0x00, 0x02, 0x03, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x34, 0x12, 0x00, 0x00, 0x02, 0x10, 0x00, 0x01,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x18, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00, 0x05, 0x10, 0x00, 0x08,
    0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x05, 0x40, 0x00, 0x00,
};
static constexpr uint32_t kGraphStartBytes = 64;

static const uint8_t kMap[] = {
    0x60, 0x3c, 0x00, 0x00, 0x02, 0x03, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x34, 0x12, 0x00, 0x00, 0x0c, 0x10, 0x00, 0x01,
    0x03, 0x00, 0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x10, 0x00, 0xa0,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x30, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};
static constexpr uint32_t kMapBytes = 60;

static const uint8_t kUnmap[] = {
    0x60, 0x2c, 0x00, 0x00, 0x02, 0x03, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x00, 0x00, 0x00, 0x34, 0x12, 0x00, 0x00, 0x0d, 0x10, 0x00, 0x01,
    0x42, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};
static constexpr uint32_t kUnmapBytes = 44;

static const uint8_t kWrite[] = {
    0x60, 0x44, 0x00, 0x00, 0x02, 0x03, 0x00, 0x00, 0x01, 0x00, 0x00, 0x00,
    0x01, 0x60, 0x00, 0x00, 0x34, 0x12, 0x00, 0x00, 0x0a, 0x10, 0x00, 0x04,
    0x00, 0x10, 0x00, 0xa0, 0x00, 0x00, 0x00, 0x00, 0x42, 0x00, 0x00, 0x00,
    0x00, 0x10, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
    0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
};
static constexpr uint32_t kWriteBytes = 68;


int main()
{
    const PadArFormat f = reference_format();
    const PadArTdmIntf tdm = reference_tdm();
    std::uint8_t buf[600];

    // One known argument set, nine packets, compared with the reference's own bytes.
    std::memset(buf, 0, sizeof buf);
    CHECK(pad_ar_open_speaker_device(buf, sizeof buf, Port, Token) == kSpeakerOpenBytes);
    CHECK(!std::memcmp(buf, kSpeakerOpen, kSpeakerOpenBytes));
    check_header(buf, kSpeakerOpenBytes, PAD_AR_OP_GRAPH_OPEN, PAD_AR_APM_IID);
    check_command(buf, kSpeakerOpenBytes);
    {
        Param q[8];
        CHECK(params(buf, kSpeakerOpenBytes, q, 8) == 5);
        CHECK(q[0].id == 0x08001001u && q[1].id == 0x08001000u && q[2].id == 0x08001002u);
        CHECK(q[3].id == 0x08001003u && q[4].id == 0x08001004u);
        CHECK(q[2].size == 24 && q[4].size == 8); // one module, no link
    }

    std::memset(buf, 0, sizeof buf);
    CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &f, &tdm) == kSpeakerCfgBytes);
    CHECK(!std::memcmp(buf, kSpeakerCfg, kSpeakerCfgBytes));
    check_header(buf, kSpeakerCfgBytes, PAD_AR_OP_SET_CFG, PAD_AR_APM_IID);
    check_command(buf, kSpeakerCfgBytes);
    {
        Param q[8];
        CHECK(params(buf, kSpeakerCfgBytes, q, 8) == 4);
        CHECK(q[0].id == 0x0800101Bu && q[0].size == 32 && q[0].iid == PAD_AR_IID_SPEAKER_TDM);
        CHECK(q[1].id == 0x08001017u && q[1].size == 16);
    }

    std::memset(buf, 0, sizeof buf);
    CHECK(pad_ar_open_playback_stream(buf, sizeof buf, Port, Token) == kPlaybackOpenBytes);
    CHECK(!std::memcmp(buf, kPlaybackOpen, kPlaybackOpenBytes));
    check_header(buf, kPlaybackOpenBytes, PAD_AR_OP_GRAPH_OPEN, PAD_AR_APM_IID);
    check_command(buf, kPlaybackOpenBytes);

    std::memset(buf, 0, sizeof buf);
    CHECK(pad_ar_config_playback_stream(buf, sizeof buf, Port, Token, &f) == kPlaybackCfgBytes);
    CHECK(!std::memcmp(buf, kPlaybackCfg, kPlaybackCfgBytes));
    check_header(buf, kPlaybackCfgBytes, PAD_AR_OP_SET_CFG, PAD_AR_APM_IID);
    check_command(buf, kPlaybackCfgBytes);

    std::memset(buf, 0, sizeof buf);
    CHECK(pad_ar_config_playback_shmem(buf, sizeof buf, Port, Token, &f) == kShmemCfgBytes);
    CHECK(!std::memcmp(buf, kShmemCfg, kShmemCfgBytes));
    check_header(buf, kShmemCfgBytes, PAD_AR_OP_SET_CFG, PAD_AR_IID_PLAY_SHMEM);
    check_command(buf, kShmemCfgBytes);

    std::memset(buf, 0, sizeof buf);
    CHECK(pad_ar_graph_command(buf, sizeof buf, Port, Token, PAD_AR_OP_GRAPH_START, PAD_AR_SG_SPEAKER) ==
          kGraphStartBytes);
    CHECK(!std::memcmp(buf, kGraphStart, kGraphStartBytes));
    check_header(buf, kGraphStartBytes, PAD_AR_OP_GRAPH_START, PAD_AR_APM_IID);
    check_command(buf, kGraphStartBytes);

    std::memset(buf, 0, sizeof buf);
    CHECK(pad_ar_map(buf, sizeof buf, Port, Token, MapAddress, MapBytes) == kMapBytes);
    CHECK(!std::memcmp(buf, kMap, kMapBytes));
    check_header(buf, kMapBytes, PAD_AR_OP_MEM_MAP, PAD_AR_APM_IID);
    CHECK(le32(buf + 24) == 0x00010003u);        // command 3, one map request (reference 284-286)
    CHECK(le32(buf + 32) == 0xa0001000u);        // address low word
    CHECK(le32(buf + 36) == 0);                  // address high word
    CHECK(le32(buf + 40) == 0x3000u);            // 0x2801 rounded up to one 4 KiB page

    std::memset(buf, 0, sizeof buf);
    CHECK(pad_ar_unmap(buf, sizeof buf, Port, Token, Handle) == kUnmapBytes);
    CHECK(!std::memcmp(buf, kUnmap, kUnmapBytes));
    check_header(buf, kUnmapBytes, PAD_AR_OP_MEM_UNMAP, PAD_AR_APM_IID);

    std::memset(buf, 0, sizeof buf);
    CHECK(pad_ar_write(buf, sizeof buf, Port, Token, MapAddress, Handle, WriteBytes) == kWriteBytes);
    CHECK(!std::memcmp(buf, kWrite, kWriteBytes));
    check_header(buf, kWriteBytes, PAD_AR_OP_WRITE, PAD_AR_IID_PLAY_SHMEM);
    CHECK(le32(buf + 24) == 0xa0001000u && le32(buf + 28) == 0 && le32(buf + 32) == Handle);
    CHECK(le32(buf + 36) == WriteBytes);

    // NX769J I2S-SINK path, kept alongside the caihong TDM builder. The
    // module differs but the graph and packet sizes must describe the same
    // one-sink device and three-module playback chain.
    {
        const PadArI2sIntf i2s = nx769j_i2s();
        const PadArFormat i2s_format = nx769j_i2s_format();
        std::memset(buf, 0, sizeof buf);
        CHECK(pad_ar_open_i2s_speaker_device(buf, sizeof buf, Port, Token) == kSpeakerOpenBytes);
        check_header(buf, kSpeakerOpenBytes, PAD_AR_OP_GRAPH_OPEN, PAD_AR_APM_IID);
        check_command(buf, kSpeakerOpenBytes);
        Param q[8];
        CHECK(params(buf, kSpeakerOpenBytes, q, 8) == 5);
        CHECK(le32(buf + q[2].at + 32) == PAD_AR_MOD_I2S_SINK);
        CHECK(le32(buf + q[2].at + 36) == PAD_AR_IID_SPEAKER_I2S);

        std::memset(buf, 0, sizeof buf);
        CHECK(pad_ar_open_i2s_playback_stream(buf, sizeof buf, Port, Token) == kPlaybackOpenBytes);
        check_header(buf, kPlaybackOpenBytes, PAD_AR_OP_GRAPH_OPEN, PAD_AR_APM_IID);
        check_command(buf, kPlaybackOpenBytes);
        CHECK(params(buf, kPlaybackOpenBytes, q, 8) == 5);
        CHECK(q[4].id == 0x08001004u && q[4].size == 56);
        // The sink is a separate module in the speaker subgraph. The third
        // playback link targets its instance in the module-connection block.
        CHECK(le32(buf + q[4].at + 16 + 44) == PAD_AR_IID_SPEAKER_I2S);

        std::memset(buf, 0, sizeof buf);
        CHECK(pad_ar_config_i2s_speaker_device(buf, sizeof buf, Port, Token, &i2s_format, &i2s) == 128);
        check_header(buf, 128, PAD_AR_OP_SET_CFG, PAD_AR_APM_IID);
        check_command(buf, 128);
        CHECK(params(buf, 128, q, 8) == 3);
        CHECK(q[0].id == PAD_AR_PARAM_I2S_INTF_CFG && q[0].iid == PAD_AR_IID_SPEAKER_I2S);
        CHECK(q[0].size == 16 && q[1].id == PAD_AR_PARAM_HW_EP_MF_CFG && q[1].size == 16);
        CHECK(q[2].id == PAD_AR_PARAM_FRAME_SIZE_FACTOR && q[2].size == 8);
        CHECK(le32(buf + q[0].at + 16) == i2s.lpaif);
        CHECK(le32(buf + q[0].at + 20) == i2s.i2s_interface);
        CHECK(buf[q[0].at + 24] == i2s.data_line && buf[q[0].at + 25] == 0);
        CHECK(buf[q[0].at + 26] == i2s.ws_source && buf[q[0].at + 27] == 0);
        CHECK(le32(buf + q[1].at + 16) == 48000);
        CHECK(buf[q[1].at + 20] == 32 && le32(buf + q[2].at + 16) == 1);

        const uint32_t ops[] = {PAD_AR_OP_GRAPH_OPEN, PAD_AR_OP_SET_CFG, PAD_AR_OP_GRAPH_OPEN,
            PAD_AR_OP_SET_CFG, PAD_AR_OP_SET_CFG, PAD_AR_OP_GRAPH_PREPARE, PAD_AR_OP_GRAPH_PREPARE,
            PAD_AR_OP_GRAPH_START, PAD_AR_OP_GRAPH_START};
        for (unsigned i = 0; i < PadArSpeakerSteps; ++i) {
            const auto step = static_cast<PadArSpeakerStep>(i);
            const unsigned n = pad_ar_nx769j_speaker_step(buf, sizeof buf, Port, Token, step, &i2s);
            CHECK(n && n <= GPR_MAX_PACKET);
            check_header(buf, n, ops[i], step == PadArConfigureInput ? PAD_AR_IID_PLAY_SHMEM : PAD_AR_APM_IID);
            check_command(buf, n);
            if (step == PadArConfigureStream) {
                CHECK(params(buf, n, q, 8) == 2);
                CHECK(q[0].iid == PAD_AR_IID_PLAY_DEC && q[1].iid == PAD_AR_IID_PLAY_CNV);
                CHECK(le32(buf + q[0].at + 28) == 0x10010 && le32(buf + q[0].at + 32) == 0xf0010);
                CHECK(le32(buf + q[1].at + 28) == 0x10020 && le32(buf + q[1].at + 32) == 0x1f0020);
                CHECK(le32(buf + q[0].at + 36) == 0x10001 && le32(buf + q[1].at + 36) == 0x30001);
            } else if (step == PadArConfigureInput) {
                CHECK(params(buf, n, q, 8) == 1);
                CHECK(le32(buf + q[0].at + 28) == 48000 && le32(buf + q[0].at + 32) == 0x10010);
            } else if (step >= PadArPrepareSink) {
                CHECK(params(buf, n, q, 8) == 1);
                CHECK(le32(buf + q[0].at + 20) == ((i & 1) ? PAD_AR_SG_SPEAKER : PAD_AR_SG_PLAY));
            }
            CHECK(!pad_ar_nx769j_speaker_step(buf, n - 1, Port, Token, step, &i2s));
        }
        CHECK(!pad_ar_nx769j_speaker_step(buf, sizeof buf, Port, Token, PadArSpeakerSteps, &i2s));
        CHECK(!pad_ar_nx769j_speaker_step(buf, sizeof buf, Port, Token, PadArOpenSink, nullptr));
        CHECK(pad_ar_config_i2s_speaker_device(buf, 127, Port, Token, &i2s_format, &i2s) == 0);
        CHECK(pad_ar_open_i2s_speaker_device(buf, kSpeakerOpenBytes - 1, Port, Token) == 0);
        CHECK(pad_ar_open_i2s_playback_stream(buf, kPlaybackOpenBytes - 1, Port, Token) == 0);
        CHECK(pad_ar_config_i2s_speaker_device(nullptr, sizeof buf, Port, Token, &i2s_format, &i2s) == 0);
        PadArI2sIntf bad = i2s;
        bad.data_line = 4;
        CHECK(pad_ar_config_i2s_speaker_device(buf, sizeof buf, Port, Token, &i2s_format, &bad) == 0);
        bad = i2s;
        bad.ws_source = 2;
        CHECK(pad_ar_config_i2s_speaker_device(buf, sizeof buf, Port, Token, &i2s_format, &bad) == 0);
    }

    // The generic opener must reproduce the reference's one-module speaker graph exactly.
    {
        PadArSubgraph sg = {PAD_AR_SG_SPEAKER, 2, 1, 1};
        PadArContainer c = {PAD_AR_SG_SPEAKER, 1};
        PadArModule m = {PAD_AR_MOD_TDM_SINK, PAD_AR_IID_SPEAKER_TDM, 1, 0};
        std::memset(buf, 0, sizeof buf);
        CHECK(pad_ar_graph_open(buf, sizeof buf, Port, Token, &sg, &c, &m, 1, nullptr, 0) ==
              kSpeakerOpenBytes);
        CHECK(!std::memcmp(buf, kSpeakerOpen, kSpeakerOpenBytes));
    }

    // The property block: the frame-size factor and the DMA data alignment, in that order, each a
    // 16-byte parameter header, an eight-byte body and four bytes of padding (reference .c 202-209).
    {
        const std::uint8_t frame_size[24] = {0x51, 0x60, 0x00, 0x00, 0x18, 0x10, 0x00, 0x08,
                                             0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
                                             0x01, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
        const std::uint8_t dma_align[24] = {0x51, 0x60, 0x00, 0x00, 0x6a, 0x10, 0x00, 0x08,
                                            0x08, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00,
                                            0x02, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00, 0x00};
        Param q[8];
        CHECK(params(kSpeakerCfg, kSpeakerCfgBytes, q, 8) == 4);
        CHECK(q[2].id == PAD_AR_PARAM_FRAME_SIZE_FACTOR && q[3].id == PAD_AR_PARAM_DMA_DATA_ALIGN);
        CHECK(q[2].size == 8 && q[3].size == 8);
        CHECK(!std::memcmp(kSpeakerCfg + q[2].at, frame_size, sizeof frame_size));
        CHECK(!std::memcmp(kSpeakerCfg + q[3].at, dma_align, sizeof dma_align));
        CHECK(le32(kSpeakerCfg + q[2].at + 16) == PAD_AR_FRAME_SIZE_FACTOR);
        CHECK(le32(kSpeakerCfg + q[3].at + 16) == PAD_AR_DMA_DATA_ALIGN_MSB);
        CHECK(PAD_AR_FRAME_SIZE_FACTOR == 1 && PAD_AR_DMA_DATA_ALIGN_MSB == 2);
        // The same bytes from the builder, so the property block is not only a memory image.
        std::memset(buf, 0, sizeof buf);
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &f, &tdm) == kSpeakerCfgBytes);
        CHECK(!std::memcmp(buf + q[2].at, frame_size, sizeof frame_size));
        CHECK(!std::memcmp(buf + q[3].at, dma_align, sizeof dma_align));
    }

    // Undersized capacity: one byte short of the packet, an empty buffer, and a buffer shorter than the
    // GPR header are all refused, and nothing beyond the offered capacity is written.
    {
        const std::uint32_t sizes[] = {kSpeakerOpenBytes, kSpeakerCfgBytes, kPlaybackOpenBytes,
                                       kPlaybackCfgBytes, kShmemCfgBytes, kGraphStartBytes, kMapBytes,
                                       kUnmapBytes, kWriteBytes};
        for (std::uint32_t i = 0; i < sizeof sizes / sizeof sizes[0]; ++i) {
            const std::uint32_t short_by_one = sizes[i] - 1;
            std::memset(buf, 0xAA, sizeof buf);
            switch (i) {
            case 0: CHECK(pad_ar_open_speaker_device(buf, short_by_one, Port, Token) == 0); break;
            case 1:
                CHECK(pad_ar_config_speaker_device(buf, short_by_one, Port, Token, &f, &tdm) == 0);
                break;
            case 2: CHECK(pad_ar_open_playback_stream(buf, short_by_one, Port, Token) == 0); break;
            case 3:
                CHECK(pad_ar_config_playback_stream(buf, short_by_one, Port, Token, &f) == 0);
                break;
            case 4:
                CHECK(pad_ar_config_playback_shmem(buf, short_by_one, Port, Token, &f) == 0);
                break;
            case 5:
                CHECK(pad_ar_graph_command(buf, short_by_one, Port, Token, PAD_AR_OP_GRAPH_CLOSE,
                                           PAD_AR_SG_SPEAKER) == 0);
                break;
            case 6: CHECK(pad_ar_map(buf, short_by_one, Port, Token, MapAddress, MapBytes) == 0); break;
            case 7: CHECK(pad_ar_unmap(buf, short_by_one, Port, Token, Handle) == 0); break;
            default:
                CHECK(pad_ar_write(buf, short_by_one, Port, Token, MapAddress, Handle, WriteBytes) == 0);
                break;
            }
            for (std::uint32_t b = short_by_one; b < sizeof buf; ++b) CHECK(buf[b] == 0xAA);
        }
        // The same packet at the exact capacity is accepted, which pins the refusal to the one byte.
        std::memset(buf, 0, sizeof buf);
        CHECK(pad_ar_graph_command(buf, kGraphStartBytes, Port, Token, PAD_AR_OP_GRAPH_START,
                                   PAD_AR_SG_SPEAKER) == kGraphStartBytes);
        CHECK(pad_ar_open_speaker_device(buf, 0, Port, Token) == 0);
        CHECK(pad_ar_open_speaker_device(buf, GPR_HEADER_BYTES, Port, Token) == 0);
        CHECK(pad_ar_open_speaker_device(nullptr, sizeof buf, Port, Token) == 0);
        CHECK(pad_ar_config_speaker_device(nullptr, sizeof buf, Port, Token, &f, &tdm) == 0);
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, nullptr, &tdm) == 0);
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &f, nullptr) == 0);
    }

    // Oversized request: a topology whose encoding needs more than one GLINK intent is refused even
    // when the caller offers a larger buffer, because begin() clamps to GPR_MAX_PACKET (reference 62-71).
    {
        PadArSubgraph sg = {PAD_AR_SG_SPEAKER, 2, 1, 1};
        PadArContainer c = {PAD_AR_SG_SPEAKER, 1};
        PadArModule m[16] = {};
        for (std::uint32_t i = 0; i < 16; ++i) {
            m[i].module = PAD_AR_MOD_TDM_SINK;
            m[i].iid = 0x6000u + i;
            m[i].inputs = 1;
        }
        std::memset(buf, 0xAA, sizeof buf);
        CHECK(pad_ar_graph_open(buf, 600, Port, Token, &sg, &c, m, 16, nullptr, 0) == 0);
        // The clamp stops the writer at one GLINK intent, so nothing beyond 512 bytes is touched even
        // though 600 were offered; the refused packet is not a partial one to be sent.
        for (std::uint32_t b = GPR_MAX_PACKET; b < sizeof buf; ++b) CHECK(buf[b] == 0xAA);
        CHECK(pad_ar_graph_open(buf, GPR_MAX_PACKET, Port, Token, &sg, &c, m, 16, nullptr, 0) == 0);
        CHECK(pad_ar_graph_open(buf, 4096, Port, Token, &sg, &c, m, 16, nullptr, 0) == 0);
        // Four modules fit in one intent: 296 + 3 * 8 + 3 * 24 bytes.
        CHECK(pad_ar_graph_open(buf, sizeof buf, Port, Token, &sg, &c, m, 4, nullptr, 0) == 392);
        CHECK(pad_ar_graph_open(buf, 391, Port, Token, &sg, &c, m, 4, nullptr, 0) == 0);
        CHECK(pad_ar_graph_open(buf, sizeof buf, Port, Token, &sg, &c, nullptr, 1, nullptr, 0) == 0);
        CHECK(pad_ar_graph_open(buf, sizeof buf, Port, Token, nullptr, &c, m, 1, nullptr, 0) == 0);
        CHECK(pad_ar_graph_open(buf, sizeof buf, Port, Token, &sg, nullptr, m, 1, nullptr, 0) == 0);
        CHECK(pad_ar_graph_open(buf, sizeof buf, Port, Token, &sg, &c, m, 0, nullptr, 0) == 0);
        CHECK(pad_ar_graph_open(buf, sizeof buf, Port, Token, &sg, &c, m, 1, nullptr, 1) == 0);
    }

    // Out-of-range arguments: the fields the builders write are bounded by what the DSP format can
    // express, not by defaults this port would have to guess.
    {
        PadArFormat bad = reference_format();
        bad.rate = 0;
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &bad, &tdm) == 0);
        CHECK(pad_ar_config_playback_stream(buf, sizeof buf, Port, Token, &bad) == 0);
        CHECK(pad_ar_config_playback_shmem(buf, sizeof buf, Port, Token, &bad) == 0);
        bad = reference_format();
        bad.bits = 0;
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &bad, &tdm) == 0);
        bad.bits = 7;
        CHECK(pad_ar_config_playback_stream(buf, sizeof buf, Port, Token, &bad) == 0);
        bad.bits = 12;
        CHECK(pad_ar_config_playback_shmem(buf, sizeof buf, Port, Token, &bad) == 0);
        bad.bits = 40;
        CHECK(pad_ar_config_playback_stream(buf, sizeof buf, Port, Token, &bad) == 0);
        bad = reference_format();
        bad.channels = 0;
        CHECK(pad_ar_config_playback_stream(buf, sizeof buf, Port, Token, &bad) == 0);
        bad.channels = 33;
        CHECK(pad_ar_config_playback_stream(buf, sizeof buf, Port, Token, &bad) == 0);
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &bad, &tdm) == 0);

        PadArTdmIntf bad_tdm = reference_tdm();
        bad_tdm.num_slots = 0;
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &f, &bad_tdm) == 0);
        bad_tdm.num_slots = 33;
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &f, &bad_tdm) == 0);
        bad_tdm = reference_tdm();
        bad_tdm.slot_width = 7;
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &f, &bad_tdm) == 0);
        bad_tdm.slot_width = 40;
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &f, &bad_tdm) == 0);
        bad_tdm = reference_tdm();
        bad_tdm.slot_mask = 0;
        CHECK(pad_ar_config_speaker_device(buf, sizeof buf, Port, Token, &f, &bad_tdm) == 0);

        CHECK(pad_ar_map(buf, sizeof buf, Port, Token, MapAddress, 0) == 0);
        // A length whose rounding would wrap the 32-bit field is refused; 0xfffff000 rounds to itself.
        CHECK(pad_ar_map(buf, sizeof buf, Port, Token, MapAddress, 0xfffff001u) == 0);
        CHECK(pad_ar_map(buf, sizeof buf, Port, Token, MapAddress, 0xfffff000u) == kMapBytes);
        CHECK(le32(buf + 40) == 0xfffff000u);
        CHECK(pad_ar_unmap(buf, sizeof buf, Port, Token, 0) == 0);
        CHECK(pad_ar_write(buf, sizeof buf, Port, Token, MapAddress, 0, WriteBytes) == 0);
        CHECK(pad_ar_write(buf, sizeof buf, Port, Token, MapAddress, Handle, 0) == 0);
        CHECK(pad_ar_graph_command(nullptr, sizeof buf, Port, Token, PAD_AR_OP_GRAPH_START, 1) == 0);
        CHECK(pad_ar_map(nullptr, sizeof buf, Port, Token, MapAddress, MapBytes) == 0);
        CHECK(pad_ar_unmap(nullptr, sizeof buf, Port, Token, Handle) == 0);
        CHECK(pad_ar_write(nullptr, sizeof buf, Port, Token, MapAddress, Handle, WriteBytes) == 0);
    }

    // The slot mask helper keeps the reference's saturating rule (reference .c line 179).
    CHECK(pad_ar_slot_mask(0) == 0 && pad_ar_slot_mask(1) == 1 && pad_ar_slot_mask(2) == 3);
    CHECK(pad_ar_slot_mask(8) == 0xff && pad_ar_slot_mask(32) == 0xffffffffu);
    CHECK(pad_ar_slot_mask(33) == 0xffffffffu);

    // Answers: opcode classification, the payload fields and the malformed cases. The packets are
    // built with the shared GPR codec, so the parser is exercised against the same wire format.
    {
        PadArAnswer a = {};
        std::uint8_t answer[GPR_MAX_PACKET];
        GprPacket p = {};
        p.dst_domain = GPR_DOMAIN_APPS;
        p.src_domain = GPR_DOMAIN_ADSP;
        p.src_port = PAD_AR_APM_IID;
        p.dst_port = Port;
        p.token = Token;

        const std::uint32_t basic[2] = {PAD_AR_OP_GRAPH_START, 0};
        p.opcode = GPR_OP_BASIC_RESULT;
        std::uint32_t n = gpr_encode(answer, sizeof answer, &p, basic, sizeof basic);
        CHECK(pad_ar_parse(answer, n, &a) == PadArBasicResult);
        CHECK(a.opcode == GPR_OP_BASIC_RESULT && a.token == Token && a.src_port == PAD_AR_APM_IID);
        CHECK(a.result_opcode == PAD_AR_OP_GRAPH_START && a.status == 0);

        const std::uint32_t state[1] = {1};
        p.opcode = GPR_OP_APM_SPF_STATE;
        n = gpr_encode(answer, sizeof answer, &p, state, sizeof state);
        CHECK(pad_ar_parse(answer, n, &a) == PadArFrameworkState);
        CHECK(a.status == 1);

        const std::uint32_t mapped[1] = {Handle};
        p.opcode = PAD_AR_OP_MEM_MAP_DONE;
        n = gpr_encode(answer, sizeof answer, &p, mapped, sizeof mapped);
        CHECK(pad_ar_parse(answer, n, &a) == PadArMapped);
        CHECK(a.handle == Handle);

        const std::uint32_t written[4] = {std::uint32_t(MapAddress), std::uint32_t(MapAddress >> 32),
                                          Handle, 0};
        p.opcode = PAD_AR_OP_WRITE_DONE;
        n = gpr_encode(answer, sizeof answer, &p, written, sizeof written);
        CHECK(pad_ar_parse(answer, n, &a) == PadArWriteDone);
        CHECK(a.address == MapAddress && a.handle == Handle && a.status == 0);

        p.opcode = 0x03001000u; // an opcode this layer does not read
        n = gpr_encode(answer, sizeof answer, &p, written, 4);
        CHECK(pad_ar_parse(answer, n, &a) == PadArUnknown);

        // Short payloads are a bad answer, not a misread one.
        p.opcode = GPR_OP_BASIC_RESULT;
        n = gpr_encode(answer, sizeof answer, &p, basic, 4);
        CHECK(pad_ar_parse(answer, n, &a) == PadArBad);
        p.opcode = PAD_AR_OP_WRITE_DONE;
        n = gpr_encode(answer, sizeof answer, &p, written, 12);
        CHECK(pad_ar_parse(answer, n, &a) == PadArBad);
        p.opcode = PAD_AR_OP_MEM_MAP_DONE;
        n = gpr_encode(answer, sizeof answer, &p, nullptr, 0);
        CHECK(pad_ar_parse(answer, n, &a) == PadArBad);
        // A truncated or corrupt packet is refused by the codec, so the parser reports it as bad.
        p.opcode = GPR_OP_APM_SPF_STATE;
        n = gpr_encode(answer, sizeof answer, &p, state, sizeof state);
        CHECK(pad_ar_parse(answer, GPR_HEADER_BYTES - 1, &a) == PadArBad);
        answer[0] = 0x61;
        CHECK(pad_ar_parse(answer, n, &a) == PadArBad);
        CHECK(pad_ar_parse(nullptr, n, &a) == PadArBad);
        CHECK(pad_ar_parse(answer, n, nullptr) == PadArBad);
        // Every field is cleared before a bad answer is reported.
        PadArAnswer zero = {};
        CHECK(!std::memcmp(&a, &zero, sizeof a));
    }

    std::printf("PASS AudioReach packing against the reference byte layout\n");
    std::printf("  packets: speaker open %u, speaker cfg %u, playback open %u, playback cfg %u, "
                "shmem cfg %u, graph start %u, map %u, unmap %u, write %u bytes\n",
                kSpeakerOpenBytes, kSpeakerCfgBytes, kPlaybackOpenBytes, kPlaybackCfgBytes,
                kShmemCfgBytes, kGraphStartBytes, kMapBytes, kUnmapBytes, kWriteBytes);
    std::printf("  map header %s, frame size block value 1, dma align block value 2\n",
                hex(kMap, 24));
    std::printf("  %u checks\n", checks);
    return 0;
}
