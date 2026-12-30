/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* The TDM writer is ported from 3rds/UniXNU-caihong-breezeczz/package/PadAudioReach.c, with the
 * reference's dangling include repointed at this repository's ShengGpr.h. The same packet primitives
 * also carry the NX789J-derived primary-MI2S speaker graph. Interface fields arrive as arguments
 * because their values are board facts. Comments cite the reference line numbers. */
#include "PadAudioReach.h"
#include "../ShengGpr.h"

#define PARAM_HEADER 16u
#define CMD_HEADER 16u
#define PARAM_CONTAINER_CONFIG 0x08001000u
#define PARAM_SG_CONFIG 0x08001001u
#define PARAM_MODULE_LIST 0x08001002u
#define PARAM_MODULE_PROP 0x08001003u
#define PARAM_MODULE_CONN 0x08001004u
#define PARAM_SG_LIST 0x08001005u
#define PARAM_PCM_OUTPUT 0x08001008u
#define PARAM_MEDIA_FORMAT 0x0800100Cu
#define PROP_SG_PERF 0x0800100Eu
#define PROP_SG_DIRECTION 0x0800100Fu
#define PROP_SG_SCENARIO 0x08001010u
#define PROP_CONT_CAPS 0x08001011u
#define PROP_CONT_POS 0x08001012u
#define PROP_CONT_STACK 0x08001013u
#define PROP_CONT_DOMAIN 0x08001014u
#define PROP_PORT_INFO 0x08001015u
#define PARAM_HW_EP_MF 0x08001017u
#define PARAM_I2S_INTF 0x08001019u
#define PARAM_TDM_INTF 0x0800101Bu
#define CONTAINER_GC 0x0B001001u
#define MEDIA_PCM 0x09001000u
#define PERF_LOW_LATENCY 2u
#define DIR_TX 1u
#define DIR_RX 2u
#define SCENARIO_PLAYBACK 1u
#define POS_STREAM 1u
#define DOMAIN_ADSP 2u
#define STACK 8192u
#define OUT_PORT 1u
#define IN_PORT 2u
#define INTERLEAVED 1u
#define DEINTERLEAVED_UNPACKED 3u

typedef struct {
    uint8_t *p;
    uint32_t n, cap;
    int bad;
} W;

static void put8(W *w, uint32_t v)
{
    if (w->n + 1u > w->cap) {
        w->bad = 1;
        return;
    }
    w->p[w->n++] = (uint8_t)v;
}
static void put16(W *w, uint32_t v) { put8(w, v); put8(w, v >> 8); }
static void put32(W *w, uint32_t v) { put16(w, v); put16(w, v >> 16); }
static void pad_to(W *w, uint32_t end) { while (!w->bad && w->n < end) put8(w, 0); }
static uint32_t align8(uint32_t v) { return (v + 7u) & ~7u; }
static uint32_t le32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}
static void set32(W *w, uint32_t at, uint32_t v)
{
    if (at + 4u <= w->n) {
        w->p[at] = (uint8_t)v;
        w->p[at + 1u] = (uint8_t)(v >> 8);
        w->p[at + 2u] = (uint8_t)(v >> 16);
        w->p[at + 3u] = (uint8_t)(v >> 24);
    }
}

/* The GPR header with the packet size patched in by finish. The capacity is clamped to one GLINK
 * intent, so a request that needs more than GPR_MAX_PACKET bytes cannot be packed (reference 62-71). */
static void begin(W *w, uint8_t *out, uint32_t capacity, uint32_t port, uint32_t dst, uint32_t token,
                  uint32_t opcode)
{
    w->p = out;
    w->n = 0;
    w->cap = capacity < GPR_MAX_PACKET ? capacity : GPR_MAX_PACKET;
    w->bad = 0;
    put32(w, 0);
    put32(w, GPR_DOMAIN_ADSP | (GPR_DOMAIN_APPS << 8));
    put32(w, port);
    put32(w, dst);
    put32(w, token);
    put32(w, opcode);
}

static uint32_t finish(W *w)
{
    if (w->bad) return 0;
    set32(w, 0, (GPR_VERSION & 0xfu) | ((GPR_HEADER_BYTES / 4u) << 4) | (w->n << 8));
    return w->n;
}

/* The APM command header: an in-band payload of the given size follows (reference 80-84). */
static void cmd_header(W *w, uint32_t payload)
{
    put32(w, 0);
    put32(w, 0);
    put32(w, 0);
    put32(w, payload);
}
static uint32_t cmd_payload_start(W *w)
{
    const uint32_t at = w->n;
    cmd_header(w, 0);
    return at;
}
static void cmd_payload_end(W *w, uint32_t at) { set32(w, at + 12u, w->n - at - CMD_HEADER); }
static uint32_t param_begin(W *w, uint32_t iid, uint32_t id)
{
    const uint32_t at = w->n;
    put32(w, iid);
    put32(w, id);
    put32(w, 0);
    put32(w, 0);
    return at;
}
/* param_size counts the body and its padding to eight bytes. */
static void param_end(W *w, uint32_t at)
{
    pad_to(w, at + align8(w->n - at));
    set32(w, at + 8u, w->n - at - PARAM_HEADER);
}

/* Argument bounds. rate 0, a sample width outside 8..32 or not a multiple of 8, and a channel count
 * outside 1..32 cannot describe a PCM format the DSP accepts: the slot mask is 32 bits wide (reference
 * 179) and every width field is written as written by the reference. */
static int format_ok(const PadArFormat *f)
{
    if (!f) return 0;
    if (f->rate == 0u) return 0;
    if (f->bits < 8u || f->bits > 32u || f->bits % 8u != 0u) return 0;
    return f->channels >= 1u && f->channels <= 32u;
}

/* The TDM block writes nine fields into the DSP's PARAM_ID_TDM_INTF_CFG. num_slots and slot_width are
 * the only fields with an intrinsic range: a slot count above 32 cannot be addressed by the 32-bit slot
 * mask, and a slot width must be a whole number of bytes up to the 32-bit endpoint. A zero mask selects
 * no slot at all. */
static int tdm_ok(const PadArTdmIntf *t)
{
    if (!t) return 0;
    if (t->num_slots < 1u || t->num_slots > 32u) return 0;
    if (t->slot_width < 8u || t->slot_width > 32u || t->slot_width % 8u != 0u) return 0;
    return t->slot_mask != 0u;
}

/* I2S field bounds follow the endpoint vocabulary used by the NX789J
 * implementation. The LPAIF and MI2S selectors are small indices, a data
 * lane is one of four I2S data lines, and ws_source selects the word-select
 * source. Unknown values are refused rather than sent to the DSP. */
static int i2s_ok(const PadArI2sIntf *i)
{
    if (!i) return 0;
    if (i->lpaif > 7u || i->i2s_interface > 7u) return 0;
    if (i->data_line > 3u || i->ws_source > 1u) return 0;
    return 1;
}

uint32_t pad_ar_slot_mask(uint32_t channels)
{
    return channels >= 32u ? 0xffffffffu : (channels ? (1u << channels) - 1u : 0u);
}

uint32_t pad_ar_graph_open(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                           const PadArSubgraph *sg, const PadArContainer *c,
                           const PadArModule *modules, uint32_t count,
                           const PadArLink *links, uint32_t links_count)
{
    W w;
    if (!out || !sg || !c || !count || !modules || (links_count && !links)) return 0;
    begin(&w, out, capacity, port, PAD_AR_APM_IID, token, PAD_AR_OP_GRAPH_OPEN);
    const uint32_t cmd = cmd_payload_start(&w);
    uint32_t at = param_begin(&w, PAD_AR_APM_IID, PARAM_SG_CONFIG);
    put32(&w, 1);
    put32(&w, sg->id);
    put32(&w, 3);
    put32(&w, PROP_SG_PERF);
    put32(&w, 4);
    put32(&w, sg->perf);
    put32(&w, PROP_SG_DIRECTION);
    put32(&w, 4);
    put32(&w, sg->direction);
    put32(&w, PROP_SG_SCENARIO);
    put32(&w, 4);
    put32(&w, sg->scenario);
    param_end(&w, at);

    at = param_begin(&w, PAD_AR_APM_IID, PARAM_CONTAINER_CONFIG);
    put32(&w, 1);
    put32(&w, c->id);
    put32(&w, 4);
    put32(&w, PROP_CONT_CAPS);
    put32(&w, 8);
    put32(&w, 1);
    put32(&w, CONTAINER_GC);
    put32(&w, PROP_CONT_POS);
    put32(&w, 4);
    put32(&w, c->position);
    put32(&w, PROP_CONT_STACK);
    put32(&w, 4);
    put32(&w, STACK);
    put32(&w, PROP_CONT_DOMAIN);
    put32(&w, 4);
    put32(&w, DOMAIN_ADSP);
    param_end(&w, at);

    at = param_begin(&w, PAD_AR_APM_IID, PARAM_MODULE_LIST);
    put32(&w, 1);
    put32(&w, sg->id);
    put32(&w, c->id);
    put32(&w, count);
    for (uint32_t i = 0; i < count; ++i) {
        put32(&w, modules[i].module);
        put32(&w, modules[i].iid);
    }
    param_end(&w, at);

    at = param_begin(&w, PAD_AR_APM_IID, PARAM_MODULE_PROP);
    put32(&w, count);
    for (uint32_t i = 0; i < count; ++i) {
        put32(&w, modules[i].iid);
        put32(&w, 1);
        put32(&w, PROP_PORT_INFO);
        put32(&w, 8);
        put32(&w, modules[i].inputs);
        put32(&w, modules[i].outputs);
    }
    param_end(&w, at);

    at = param_begin(&w, PAD_AR_APM_IID, PARAM_MODULE_CONN);
    put32(&w, links_count);
    for (uint32_t i = 0; i < links_count; ++i) {
        put32(&w, links[i].from);
        put32(&w, OUT_PORT);
        put32(&w, links[i].to);
        put32(&w, IN_PORT);
    }
    param_end(&w, at);

    cmd_payload_end(&w, cmd);
    return finish(&w);
}

uint32_t pad_ar_open_speaker_device(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token)
{
    static const PadArSubgraph sg = { PAD_AR_SG_SPEAKER, PERF_LOW_LATENCY, DIR_TX, SCENARIO_PLAYBACK };
    static const PadArContainer c = { PAD_AR_SG_SPEAKER, POS_STREAM };
    static const PadArModule m[] = { { PAD_AR_MOD_TDM_SINK, PAD_AR_IID_SPEAKER_TDM, 1, 0 } };
    return pad_ar_graph_open(out, capacity, port, token, &sg, &c, m, 1, 0, 0);
}

uint32_t pad_ar_open_i2s_speaker_device(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token)
{
    static const PadArSubgraph sg = { PAD_AR_SG_SPEAKER, PERF_LOW_LATENCY, DIR_TX, SCENARIO_PLAYBACK };
    static const PadArContainer c = { PAD_AR_SG_SPEAKER, POS_STREAM };
    static const PadArModule m[] = { { PAD_AR_MOD_I2S_SINK, PAD_AR_IID_SPEAKER_I2S, 1, 0 } };
    return pad_ar_graph_open(out, capacity, port, token, &sg, &c, m, 1, 0, 0);
}

uint32_t pad_ar_open_playback_stream(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token)
{
    static const PadArSubgraph sg = { PAD_AR_SG_PLAY, PERF_LOW_LATENCY, DIR_RX, SCENARIO_PLAYBACK };
    static const PadArContainer c = { PAD_AR_SG_PLAY, POS_STREAM };
    static const PadArModule m[] = {
        { PAD_AR_MOD_WR_SHMEM, PAD_AR_IID_PLAY_SHMEM, 0, 1 },
        { PAD_AR_MOD_PCM_DEC, PAD_AR_IID_PLAY_DEC, 1, 1 },
        { PAD_AR_MOD_PCM_CNV, PAD_AR_IID_PLAY_CNV, 1, 1 },
    };
    static const PadArLink l[] = {
        { PAD_AR_IID_PLAY_SHMEM, PAD_AR_IID_PLAY_DEC },
        { PAD_AR_IID_PLAY_DEC, PAD_AR_IID_PLAY_CNV },
        { PAD_AR_IID_PLAY_CNV, PAD_AR_IID_SPEAKER_TDM },
    };
    return pad_ar_graph_open(out, capacity, port, token, &sg, &c, m, 3, l, 3);
}

uint32_t pad_ar_open_i2s_playback_stream(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token)
{
    static const PadArSubgraph sg = { PAD_AR_SG_PLAY, PERF_LOW_LATENCY, DIR_RX, SCENARIO_PLAYBACK };
    static const PadArContainer c = { PAD_AR_SG_PLAY, POS_STREAM };
    static const PadArModule m[] = {
        { PAD_AR_MOD_WR_SHMEM, PAD_AR_IID_PLAY_SHMEM, 0, 1 },
        { PAD_AR_MOD_PCM_DEC, PAD_AR_IID_PLAY_DEC, 1, 1 },
        { PAD_AR_MOD_PCM_CNV, PAD_AR_IID_PLAY_CNV, 1, 1 },
    };
    static const PadArLink l[] = {
        { PAD_AR_IID_PLAY_SHMEM, PAD_AR_IID_PLAY_DEC },
        { PAD_AR_IID_PLAY_DEC, PAD_AR_IID_PLAY_CNV },
        { PAD_AR_IID_PLAY_CNV, PAD_AR_IID_SPEAKER_I2S },
    };
    return pad_ar_graph_open(out, capacity, port, token, &sg, &c, m, 3, l, 3);
}

static void channel_map(W *w, unsigned channels)
{
    for (unsigned i = 0; i < channels; ++i) put8(w, i + 1u);
}

uint32_t pad_ar_config_speaker_device(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                      const PadArFormat *f, const PadArTdmIntf *tdm)
{
    W w;
    if (!out || !format_ok(f) || !tdm_ok(tdm)) return 0;
    begin(&w, out, capacity, port, PAD_AR_APM_IID, token, PAD_AR_OP_SET_CFG);
    const uint32_t cmd = cmd_payload_start(&w);

    /* PARAM_ID_TDM_INTF_CFG (0x0800101B): a 28-byte body, the TDM interface in use. The reference
     * writes its board's values here (its lines 177-191); this port writes the caller's. */
    uint32_t at = param_begin(&w, PAD_AR_IID_SPEAKER_TDM, PARAM_TDM_INTF);
    put32(&w, tdm->lpaif);
    put32(&w, tdm->tdm_interface);
    put16(&w, tdm->sync_type);
    put16(&w, tdm->sync_mode);
    put32(&w, tdm->slot_mask);
    put16(&w, tdm->num_slots);
    put16(&w, tdm->slot_width);
    put16(&w, tdm->sync_data_delay);
    put16(&w, tdm->sync_invert);
    put16(&w, tdm->ctrl_data_out_enable);
    put16(&w, 0); /* reserved, zero in the reference (its line 190) */
    param_end(&w, at);

    /* PARAM_ID_HW_EP_MF_CFG (0x08001017): rate, width, channels, fixed-point. */
    at = param_begin(&w, PAD_AR_IID_SPEAKER_TDM, PARAM_HW_EP_MF);
    put32(&w, f->rate);
    put16(&w, f->bits);
    put16(&w, f->channels);
    put32(&w, 1);
    param_end(&w, at);

    /* PARAM_ID_FRAME_SIZE_FACTOR (0x08001018): the reference records 1 only. */
    at = param_begin(&w, PAD_AR_IID_SPEAKER_TDM, PAD_AR_PARAM_FRAME_SIZE_FACTOR);
    put32(&w, PAD_AR_FRAME_SIZE_FACTOR);
    param_end(&w, at);

    /* PARAM_ID_HW_EP_DMA_DATA_ALIGN (0x0800106A): 2, MSB aligned for the 32-bit TDM endpoint. */
    at = param_begin(&w, PAD_AR_IID_SPEAKER_TDM, PAD_AR_PARAM_DMA_DATA_ALIGN);
    put32(&w, PAD_AR_DMA_DATA_ALIGN_MSB);
    param_end(&w, at);

    cmd_payload_end(&w, cmd);
    return finish(&w);
}

uint32_t pad_ar_config_i2s_speaker_device(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                          const PadArFormat *f, const PadArI2sIntf *i2s)
{
    W w;
    if (!out || !format_ok(f) || !i2s_ok(i2s)) return 0;
    begin(&w, out, capacity, port, PAD_AR_APM_IID, token, PAD_AR_OP_SET_CFG);
    const uint32_t cmd = cmd_payload_start(&w);

    uint32_t at = param_begin(&w, PAD_AR_IID_SPEAKER_I2S, PARAM_I2S_INTF);
    put32(&w, i2s->lpaif);
    put32(&w, i2s->i2s_interface);
    put16(&w, i2s->data_line);
    put16(&w, i2s->ws_source);
    param_end(&w, at);

    at = param_begin(&w, PAD_AR_IID_SPEAKER_I2S, PARAM_HW_EP_MF);
    put32(&w, f->rate);
    put16(&w, f->bits);
    put16(&w, f->channels);
    put32(&w, 1);
    param_end(&w, at);

    at = param_begin(&w, PAD_AR_IID_SPEAKER_I2S, PAD_AR_PARAM_FRAME_SIZE_FACTOR);
    put32(&w, PAD_AR_FRAME_SIZE_FACTOR);
    param_end(&w, at);

    cmd_payload_end(&w, cmd);
    return finish(&w);
}

static void pcm_output(W *w, uint32_t iid, const PadArFormat *f, uint32_t interleaving)
{
    const uint32_t at = param_begin(w, iid, PARAM_PCM_OUTPUT);
    put32(w, 1);
    put32(w, MEDIA_PCM);
    put32(w, (16u + f->channels + 3u) & ~3u);
    put16(w, f->bits);
    put16(w, 1); /* LSB aligned */
    put16(w, f->bits);
    put16(w, f->bits - 1u);
    put16(w, 1); /* little endian */
    put16(w, interleaving);
    put16(w, 0);
    put16(w, f->channels);
    channel_map(w, f->channels);
    param_end(w, at);
}

static uint32_t playback_formats(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                 const PadArFormat *input, const PadArFormat *sink)
{
    W w;
    if (!out || !format_ok(input) || !format_ok(sink)) return 0;
    begin(&w, out, capacity, port, PAD_AR_APM_IID, token, PAD_AR_OP_SET_CFG);
    const uint32_t cmd = cmd_payload_start(&w);
    pcm_output(&w, PAD_AR_IID_PLAY_DEC, input, INTERLEAVED);
    pcm_output(&w, PAD_AR_IID_PLAY_CNV, sink, DEINTERLEAVED_UNPACKED);
    cmd_payload_end(&w, cmd);
    return finish(&w);
}

uint32_t pad_ar_config_playback_stream(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                       const PadArFormat *f)
{
    return playback_formats(out, capacity, port, token, f, f);
}

uint32_t pad_ar_nx769j_speaker_step(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                   enum PadArSpeakerStep step, const PadArI2sIntf *bus)
{
    const PadArFormat pcm = {PAD_AR_NX769J_I2S_RATE, PAD_AR_NX769J_PCM_BITS, PAD_AR_NX769J_I2S_CHANNELS};
    const PadArFormat sink = {pcm.rate, PAD_AR_NX769J_I2S_BITS, pcm.channels};
    if (!i2s_ok(bus)) return 0;
    switch (step) {
    case PadArOpenSink:
        return pad_ar_open_i2s_speaker_device(out, capacity, port, token);
    case PadArConfigureSink:
        return pad_ar_config_i2s_speaker_device(out, capacity, port, token, &sink, bus);
    case PadArOpenStream:
        return pad_ar_open_i2s_playback_stream(out, capacity, port, token);
    case PadArConfigureStream:
        return playback_formats(out, capacity, port, token, &pcm, &sink);
    case PadArConfigureInput:
        return pad_ar_config_playback_shmem(out, capacity, port, token, &pcm);
    case PadArPrepareSink:
    case PadArPrepareStream:
    case PadArStartSink:
    case PadArStartStream:
        return pad_ar_graph_command(out, capacity, port, token,
            step < PadArStartSink ? PAD_AR_OP_GRAPH_PREPARE : PAD_AR_OP_GRAPH_START,
            step == PadArPrepareSink || step == PadArStartSink ? PAD_AR_SG_SPEAKER : PAD_AR_SG_PLAY);
    default:
        return 0;
    }
}

uint32_t pad_ar_config_playback_shmem(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                      const PadArFormat *f)
{
    W w;
    if (!out || !format_ok(f)) return 0;
    begin(&w, out, capacity, port, PAD_AR_IID_PLAY_SHMEM, token, PAD_AR_OP_SET_CFG);
    const uint32_t cmd = cmd_payload_start(&w);
    const uint32_t at = param_begin(&w, PAD_AR_IID_PLAY_SHMEM, PARAM_MEDIA_FORMAT);
    const uint32_t body = align8(12u + 16u + f->channels);
    put32(&w, 1);
    put32(&w, MEDIA_PCM);
    put32(&w, body + PARAM_HEADER - 12u);
    put32(&w, f->rate);
    put16(&w, f->bits);
    put16(&w, 1);
    put16(&w, f->bits);
    put16(&w, f->bits - 1u);
    put16(&w, 1);
    put16(&w, f->channels);
    channel_map(&w, f->channels);
    param_end(&w, at);
    cmd_payload_end(&w, cmd);
    return finish(&w);
}

uint32_t pad_ar_graph_command(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                              uint32_t opcode, uint32_t sg)
{
    W w;
    if (!out) return 0;
    begin(&w, out, capacity, port, PAD_AR_APM_IID, token, opcode);
    const uint32_t cmd = cmd_payload_start(&w);
    const uint32_t at = param_begin(&w, PAD_AR_APM_IID, PARAM_SG_LIST);
    put32(&w, 1);
    put32(&w, sg);
    param_end(&w, at);
    cmd_payload_end(&w, cmd);
    return finish(&w);
}

/* MEM_MAP: a 20-byte command followed by sixteen zero bytes, so the command occupies a whole APM
 * command header (reference 280-292). The length is rounded up to a 4 KiB page, and a length whose
 * rounding would wrap the 32-bit field is refused instead of packed: the largest length that rounds to
 * itself is 0xfffff000. */
uint32_t pad_ar_map(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token, uint64_t address,
                    uint32_t bytes)
{
    W w;
    if (!out || !bytes || bytes > 0xfffff000u) return 0;
    const uint32_t rounded = (bytes + 4095u) & ~4095u;
    if (address > UINT64_MAX - (rounded - 1u)) return 0;
    begin(&w, out, capacity, port, PAD_AR_APM_IID, token, PAD_AR_OP_MEM_MAP);
    put16(&w, 3);
    put16(&w, 1);
    put32(&w, 0);
    put32(&w, (uint32_t)address);
    put32(&w, (uint32_t)(address >> 32));
    put32(&w, rounded);
    pad_to(&w, w.n + CMD_HEADER);
    return finish(&w);
}

uint32_t pad_ar_unmap(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token, uint32_t handle)
{
    W w;
    if (!out || !handle) return 0;
    begin(&w, out, capacity, port, PAD_AR_APM_IID, token, PAD_AR_OP_MEM_UNMAP);
    put32(&w, handle);
    pad_to(&w, w.n + CMD_HEADER);
    return finish(&w);
}

/* WRITE: the buffer address, the map handle and the byte count, then the reference's seven zero words
 * of reserved space (reference 303-314). */
uint32_t pad_ar_write(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token, uint64_t address,
                      uint32_t handle, uint32_t bytes)
{
    W w;
    if (!out || !handle || !bytes || address > UINT64_MAX - (bytes - 1u)) return 0;
    begin(&w, out, capacity, port, PAD_AR_IID_PLAY_SHMEM, token, PAD_AR_OP_WRITE);
    put32(&w, (uint32_t)address);
    put32(&w, (uint32_t)(address >> 32));
    put32(&w, handle);
    put32(&w, bytes);
    put32(&w, 0);
    put32(&w, 0);
    put32(&w, 0);
    put32(&w, 0);
    put32(&w, 0);
    put32(&w, 0);
    put32(&w, 0);
    return finish(&w);
}

int pad_ar_parse(const uint8_t *in, uint32_t length, PadArAnswer *a)
{
    GprPacket p;
    if (!a) return PadArBad;
    for (unsigned i = 0; i < sizeof(*a); ++i) ((uint8_t *)a)[i] = 0;
    if (!in || gpr_decode(in, length, &p) != GprOk) return PadArBad;
    int kind = PadArUnknown;
    const uint8_t *d = p.payload;
    switch (p.opcode) {
    case GPR_OP_BASIC_RESULT:
        if (p.payload_bytes < 8u) return PadArBad;
        a->result_opcode = le32(d);
        a->status = le32(d + 4);
        kind = PadArBasicResult;
        break;
    case GPR_OP_APM_SPF_STATE:
        if (p.payload_bytes < 4u) return PadArBad;
        a->status = le32(d);
        kind = PadArFrameworkState;
        break;
    case PAD_AR_OP_MEM_MAP_DONE:
        if (p.payload_bytes < 4u) return PadArBad;
        a->handle = le32(d);
        kind = PadArMapped;
        break;
    case PAD_AR_OP_WRITE_DONE:
        if (p.payload_bytes < 16u) return PadArBad;
        a->address = (uint64_t)le32(d) | ((uint64_t)le32(d + 4) << 32);
        a->handle = le32(d + 8);
        a->status = le32(d + 12);
        kind = PadArWriteDone;
        break;
    }
    a->opcode = p.opcode;
    a->token = p.token;
    a->src_port = p.src_port;
    return kind;
}
