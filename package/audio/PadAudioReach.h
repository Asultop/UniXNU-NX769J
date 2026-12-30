/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* The audio DSP graph manager (APM) packets for the reference TDM speaker path and the NX789J-derived
 * primary-MI2S path used by NX769J.
 *
 * The TDM builder is ported from the device-verified SM8650 macOS port:
 * 3rds/UniXNU-caihong-breezeczz/package/PadAudioReach.h
 * and .c (OPD2404 tablet, SM8650). File names, opcodes, parameter ids, module ids and instance ids are
 * the reference's. The reference includes ../sources/UniXNU-sheng/package/ShengGpr.h, a path that does
 * not exist in that checkout; the port includes this repository's package/ShengGpr.h instead.
 *
 * What the reference carried as constants and this port takes as arguments: the TDM interface block
 * (PadArTdmIntf). The reference values are the OPD2404 acdb values recorded at reference header lines
 * 5-10: LPAIF 0, SECONDARY 1, SHORT_SYNC with INTERNAL sync, slot mask 0xff, 8 slots of 32 bits, zero
 * delay and no inversion. The speaker amplifier count, its I2C buses and the TDM slot assignment are
 * board facts for NX769J and are not measured yet, so they arrive as arguments here and never as
 * constants. package/audio/README.md lists what a device run has to measure.
 *
 * Every builder writes one complete GPR packet into out (capacity bytes) and returns its size, or 0 when
 * it refuses the request: an argument is out of range, or the packet would not fit in capacity or in one
 * GLINK intent (GPR_MAX_PACKET from ShengGpr.h). Pure encoding: no I/O, no waits, no device access.
 *
 * Refusal policy, beyond the reference's own out-of-capacity check: a null pointer, a PCM format outside
 * the range the DSP format can express (rate 0, width 8..32 in whole bytes, 1..32 channels), a TDM block
 * whose slot count or slot width is out of range or whose mask selects no slot, an empty mapping, a zero
 * handle, a zero-byte write and a map length whose rounding to a page would wrap the 32-bit field are
 * refused instead of packed. The reference would emit whatever it was given for those cases; a caller
 * that reaches them has a board configuration error, and a packet carrying it would fail at the DSP
 * later and less clearly.
 */
#ifndef PAD_AUDIOREACH_H
#define PAD_AUDIOREACH_H
#include <stdint.h>
#ifdef __cplusplus
extern "C" {
#endif

/* APM instance id and opcodes (reference header lines 19-30). */
#define PAD_AR_APM_IID 1u
#define PAD_AR_OP_GRAPH_OPEN 0x01001000u
#define PAD_AR_OP_GRAPH_PREPARE 0x01001001u
#define PAD_AR_OP_GRAPH_START 0x01001002u
#define PAD_AR_OP_GRAPH_STOP 0x01001003u
#define PAD_AR_OP_GRAPH_CLOSE 0x01001004u
#define PAD_AR_OP_SET_CFG 0x01001006u
#define PAD_AR_OP_MEM_MAP 0x0100100Cu
#define PAD_AR_OP_MEM_UNMAP 0x0100100Du
#define PAD_AR_OP_MEM_MAP_DONE 0x02001001u
#define PAD_AR_OP_WRITE 0x0400100Au
#define PAD_AR_OP_WRITE_DONE 0x05001004u

/* Module ids: the TDM path from the SM8650 reference and the I2S path
 * used by the later NX789J-compatible speaker graph. */
#define PAD_AR_MOD_WR_SHMEM 0x07001000u
#define PAD_AR_MOD_PCM_CNV 0x07001003u
#define PAD_AR_MOD_PCM_DEC 0x07001005u
#define PAD_AR_MOD_I2S_SINK 0x0700100Au
#define PAD_AR_MOD_TDM_SINK 0x0700100Eu

/* Subgraph and instance ids (reference header lines 37-42). */
#define PAD_AR_SG_PLAY 0x4001u
#define PAD_AR_SG_SPEAKER 0x4005u
#define PAD_AR_IID_PLAY_SHMEM 0x6001u
#define PAD_AR_IID_PLAY_DEC 0x6002u
#define PAD_AR_IID_PLAY_CNV 0x6003u
#define PAD_AR_IID_SPEAKER_TDM 0x6051u
#define PAD_AR_IID_SPEAKER_I2S 0x6051u

/* The hardware endpoint's frame-size factor and DMA data alignment (reference .c lines 202-209). The
 * reference records one value for each: PARAM_ID_FRAME_SIZE_FACTOR 1, and DMA_DATA_ALIGN 2 whose comment
 * says MSB aligned for the 32-bit TDM endpoint. The reference records no other encoding, so this port
 * carries only these two and names no LSB-aligned value. */
#define PAD_AR_PARAM_HW_EP_MF_CFG 0x08001017u
#define PAD_AR_PARAM_FRAME_SIZE_FACTOR 0x08001018u
#define PAD_AR_PARAM_I2S_INTF_CFG 0x08001019u
#define PAD_AR_PARAM_DMA_DATA_ALIGN 0x0800106Au
#define PAD_AR_FRAME_SIZE_FACTOR 1u
#define PAD_AR_DMA_DATA_ALIGN_MSB 2u

typedef struct {
    uint32_t rate;          /* Hz */
    uint16_t bits;          /* PCM sample width, 8 to 32, a multiple of 8 */
    uint16_t channels;      /* 1 to 32, the width of the slot mask */
} PadArFormat;

/* PARAM_ID_TDM_INTF_CFG (0x0800101B) for the speaker TDM sink. Every field is a board fact: the
 * interface pair, the sync shape, the slot mask and the slot width all belong to the board's wiring and
 * to the codec, not to SM8650. The reference's one recorded set is in the comment at the top of this
 * file; a board supplies its own. The reserved halfword the reference also writes (its line 190) is
 * always zero and stays out of this struct.
 *
 * num_slots and slot_width frame the bus; PadArFormat channels and bits describe the PCM the DSP
 * converts. They are independent: a bus can carry more slots than the PCM has channels. This port
 * therefore does not require them to match, and a board where they disagree has a configuration
 * question, not a packing error. */
typedef struct {
    uint32_t lpaif;                 /* reference LPAIF_MAIN 0, .c line 38 */
    uint32_t tdm_interface;         /* reference TDM_SECONDARY 1, .c line 39 */
    uint16_t sync_type;             /* reference TDM_SHORT_SYNC 1, .c line 40 */
    uint16_t sync_mode;             /* reference TDM_SYNC_INTERNAL 1, .c line 41 */
    uint32_t slot_mask;             /* reference 0xff for eight slots, .c line 179 */
    uint16_t num_slots;             /* 1 to 32 */
    uint16_t slot_width;            /* bits per slot, 8 to 32, a multiple of 8 */
    uint16_t sync_data_delay;
    uint16_t sync_invert;
    uint16_t ctrl_data_out_enable;
} PadArTdmIntf;

/* PARAM_ID_I2S_INTF_CFG (0x08001019) for an I2S sink. This is the
 * NX789J-compatible counterpart to the older TDM interface block. NX769J's
 * sound card selects MI2S instead of TDM, so a caller supplies the decoded
 * LPAIF, interface, data-line and word-select source fields. The known
 * NX769J board values live in the host fixture until the ACDB value is
 * confirmed on hardware. */
typedef struct {
    uint32_t lpaif;
    uint32_t i2s_interface;
    uint16_t data_line;
    uint16_t ws_source;
} PadArI2sIntf;

/* NX769J's sound card enables MI2S, disables TDM, and links both AW88261
 * amplifiers on pri_mi2s_rx. The factory ACF selects 48 kHz, 32-bit stereo.
 * Data line 2 and internal word-select match the NX789J-compatible ACF
 * direction and remain a device-readback checkpoint before sound enable. */
#define PAD_AR_NX769J_I2S_LPAIF 0u
#define PAD_AR_NX769J_I2S_INTERFACE 0u
#define PAD_AR_NX769J_I2S_DATA_LINE 2u
#define PAD_AR_NX769J_I2S_WS_SOURCE 1u
#define PAD_AR_NX769J_I2S_RATE 48000u
#define PAD_AR_NX769J_I2S_BITS 32u
#define PAD_AR_NX769J_I2S_CHANNELS 2u
#define PAD_AR_NX769J_PCM_BITS 16u

/* After MEM_MAP_DONE, issue one request per successful, token-matched
 * reply. The transport owns timeouts, teardown and the amplifier lease. */
enum PadArSpeakerStep {
    PadArOpenSink, PadArConfigureSink, PadArOpenStream, PadArConfigureStream,
    PadArConfigureInput, PadArPrepareSink, PadArPrepareStream, PadArStartSink,
    PadArStartStream, PadArSpeakerSteps
};
uint32_t pad_ar_nx769j_speaker_step(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                   enum PadArSpeakerStep step, const PadArI2sIntf *bus);

/* One subgraph, its container, its modules and its links. The two fixed graphs below are the
 * reference's; a board with a different module count builds its own through pad_ar_graph_open. */
typedef struct {
    uint32_t id, perf, direction, scenario;
} PadArSubgraph;

typedef struct {
    uint32_t id, position;
} PadArContainer;

typedef struct {
    uint32_t module, iid, inputs, outputs;
} PadArModule;

typedef struct {
    uint32_t from, to;
} PadArLink;

/* The slot mask for a contiguous slot assignment starting at slot 0, with the reference's own rule for
 * 32 and above (.c line 179). channels is validated by the callers to 1..32; this helper repeats the
 * reference's saturating expression so a caller computing a mask from a channel count gets 8 slots ->
 * 0xff, 32 slots -> 0xffffffff and never a shift by 32. */
uint32_t pad_ar_slot_mask(uint32_t channels);

/* Signals {opcode, status}, MEM_MAP_DONE {handle} and WRITE_DONE {address, handle, status} answers
 * (reference header lines 44-64). */
typedef struct {
    uint32_t opcode, token, src_port;
    uint32_t result_opcode, status;
    uint32_t handle;
    uint64_t address;
} PadArAnswer;

enum {
    PadArUnknown = 0,
    PadArBasicResult = 1,
    PadArMapped = 2,
    PadArWriteDone = 3,
    PadArFrameworkState = 4,
    PadArBad = -1
};

/* One graph with one container: GRAPH_OPEN carrying the subgraph, container, module and connection
 * parameters. The reference's two graphs below are this function with a fixed topology. */
uint32_t pad_ar_graph_open(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                           const PadArSubgraph *sg, const PadArContainer *c,
                           const PadArModule *modules, uint32_t count,
                           const PadArLink *links, uint32_t links_count);

/* The reference's speaker device graph: subgraph 0x4005, one TDM sink, no link. */
uint32_t pad_ar_open_speaker_device(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token);
/* The same speaker graph with the I2S sink module used by the NX789J path. */
uint32_t pad_ar_open_i2s_speaker_device(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token);
/* The reference's playback stream graph: subgraph 0x4001, shmem -> decoder -> converter -> the speaker
 * TDM sink. */
uint32_t pad_ar_open_playback_stream(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token);
/* The same playback graph connected to the I2S sink instance. */
uint32_t pad_ar_open_i2s_playback_stream(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token);
/* The speaker endpoint's hardware configuration: TDM interface, hardware endpoint media format,
 * frame-size factor and DMA data alignment. tdm carries the board's TDM interface. */
uint32_t pad_ar_config_speaker_device(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                      const PadArFormat *f, const PadArTdmIntf *tdm);
/* I2S endpoint media format and frame-size factor. The I2S configuration
 * intentionally has no TDM-only DMA-data-alignment parameter. */
uint32_t pad_ar_config_i2s_speaker_device(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                          const PadArFormat *f, const PadArI2sIntf *i2s);
/* PCM output formats for the decoder (interleaved) and the converter (deinterleaved unpacked). */
uint32_t pad_ar_config_playback_stream(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                       const PadArFormat *f);
/* The shared memory endpoint's media format. */
uint32_t pad_ar_config_playback_shmem(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                                      const PadArFormat *f);
/* GRAPH_PREPARE, GRAPH_START, GRAPH_STOP or GRAPH_CLOSE for the one subgraph sg. */
uint32_t pad_ar_graph_command(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token,
                              uint32_t opcode, uint32_t sg);
/* Maps one physically contiguous region, rounded up to 4 KiB; the answer is MEM_MAP_DONE with a handle. */
uint32_t pad_ar_map(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token, uint64_t address,
                    uint32_t bytes);
uint32_t pad_ar_unmap(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token, uint32_t handle);
/* One playback buffer for the shared memory endpoint; the answer is WRITE_DONE with the same token. */
uint32_t pad_ar_write(uint8_t *out, uint32_t capacity, uint32_t port, uint32_t token, uint64_t address,
                      uint32_t handle, uint32_t bytes);

/* Classifies one received packet. PadArBad leaves the provided answer empty
 * on a malformed or short reply. PadArUnknown reports an unhandled opcode.
 * The session must also check both domains and ports, the token and the expected operation. */
int pad_ar_parse(const uint8_t *in, uint32_t length, PadArAnswer *a);

#ifdef __cplusplus
}
#endif
#endif
