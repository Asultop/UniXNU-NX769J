// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "MpssSnapshot.h"
#include "../battery/adsp/HoujiSmemSurvey.h"
#include <stddef.h>
#include <string.h>
#include <sys/redwood_qrtr_router.h>

_Static_assert(NX769J_BASEBAND_MAX_QMI_PACKET == REDWOOD_QRTR_MAX_PAYLOAD,
    "QMI datagrams must fit a single QRTR payload");

const struct nx769j_baseband_contract nx769j_baseband_sm8650 = {
    .schema = NX769J_BASEBAND_CONTRACT_SCHEMA,
    .os_profile = "ios-27.0.1-24A446",
    .apple_product = "iPhone17,2",
    .apple_board = "D94AP",
    .mss_compatible = "qcom,pineapple-modem-pas",
    .mss = {0x04080000u, 0x00010000u},
    .mpss = {0x8bc00000u, 0x0f400000u},
    .modem_dtb = {0x9b000000u, 0x00080000u},
    .dsm1 = {0x86b00000u, 0x04900000u},
    .dsm2 = {0x8b400000u, 0x00800000u},
    .qlink_log = {0x84800000u, 0x00200000u},
    .ipa = {0x03e00000u, 0x00084000u},
    .gsi = {0x03e04000u, 0x000fc000u},
    .ipa_fw = {0x9b080000u, 0x00010000u},
    .ipa_gsi_fw = {0x9b090000u, 0x0000a000u},
    .ipa_iova = {0x20000000u, 0x20000000u},
    .smem = {0x81d00000u, 0x00200000u},
    .rmtfs = {0u, 0x00400000u},
    .adsp_mhi = {0x81f00000u, 0x00020000u},
    .modem_mhi = {0u, 0u},
    .modem_pas_id = 4u,
    .modem_dtb_pas_id = 0x26u,
    .ipa_pas_id = 15u,
    .ipa_hw_ver = 0x18u,
    .ipa_ap_sid = 0x4a0u,
    .ipa_uc_sid = 0x4a2u,
    .ipa_wlan_sid = 0x4a1u,
    .ipa_spi = 654u,
    .gsi_spi = 432u,
    .ipa_ee = 0u,
    .smp2p_smem_in = 435u,
    .smp2p_smem_out = 428u,
    .telemetry_local_pid = 0u,
    .remote_pid = 1u,
    .glink_mbox_client = 2u,
    .glink_mbox_signal = 0u,
    .smp2p_mbox_signal = 2u,
    .qrtr_local_node = 1u,
    .qrtr_remote_node = 0u,
    .qrtr_control_port = REDWOOD_QRTR_PORT_CONTROL,
    .qrtr_first_ephemeral_port = REDWOOD_QRTR_PORT_FIRST,
    .qrtr_last_ephemeral_port = REDWOOD_QRTR_PORT_LAST,
    .ssctl_qmi_instance = 0x12u,
    .rmtfs_client_id = 1u,
    .has_modem_mhi = false,
    .apple_abi_qualified = false,
};

static bool
region_valid(struct nx769j_baseband_region region)
{
    return region.size != 0 && !(region.base & 0xfffu) && !(region.size & 0xfffu) &&
        region.base <= UINT64_MAX - region.size;
}

const char *
nx769j_baseband_stage_name(enum nx769j_baseband_stage stage)
{
    static const char *const names[Nx769jBasebandStageCount] = {
        "board-contract",
        "power-clock-reset",
        "ipa-firmware",
        "modem-dtb-pas",
        "modem-pas",
        "smp2p-ready",
        "glink-qrtr",
        "qmi-control",
        "ipa-v5-data",
        "apple-abm",
        "commcenter",
    };

    return (unsigned)stage < Nx769jBasebandStageCount ? names[stage] : "invalid";
}

bool
nx769j_baseband_stage_follows(enum nx769j_baseband_stage previous,
    enum nx769j_baseband_stage next)
{
    return (unsigned)previous < Nx769jBasebandStageCount &&
        (unsigned)next < Nx769jBasebandStageCount && (unsigned)next == (unsigned)previous + 1u;
}

bool
nx769j_baseband_contract_valid(const struct nx769j_baseband_contract *c)
{
    if (c == NULL || c->schema != NX769J_BASEBAND_CONTRACT_SCHEMA ||
        !c->os_profile || !c->apple_product || !c->apple_board || !c->mss_compatible) {
        return false;
    }
    if (c->mss.base == 0 || c->mpss.base == 0 || c->modem_dtb.base == 0 ||
        c->ipa.base == 0 || c->gsi.base == 0 || c->ipa_fw.base == 0 ||
        c->ipa_gsi_fw.base == 0 || c->smem.base == 0) {
        return false;
    }
    if (!region_valid(c->mss) || !region_valid(c->mpss) || !region_valid(c->modem_dtb) ||
        !region_valid(c->dsm1) || !region_valid(c->dsm2) || !region_valid(c->qlink_log) || !region_valid(c->ipa) ||
        !region_valid(c->gsi) || !region_valid(c->ipa_fw) || !region_valid(c->ipa_gsi_fw) ||
        !region_valid(c->ipa_iova) || !region_valid(c->smem) || !region_valid(c->adsp_mhi)) {
        return false;
    }
    if (!region_valid(c->rmtfs)) {
        return false;
    }
    if (c->modem_pas_id == 0 || c->modem_dtb_pas_id == 0 || c->ipa_pas_id == 0 ||
        c->ipa_hw_ver == 0 || c->ipa_ap_sid == 0 || c->ipa_uc_sid == 0 ||
        c->ipa_wlan_sid == 0 || c->ipa_spi == 0 || c->gsi_spi == 0 ||
        c->remote_pid == c->telemetry_local_pid ||
        c->glink_mbox_client != 2 || c->glink_mbox_signal != 0 || c->smp2p_mbox_signal != 2 ||
        c->qrtr_local_node != 1 || c->qrtr_remote_node != 0 ||
        c->qrtr_control_port != REDWOOD_QRTR_PORT_CONTROL ||
        c->qrtr_first_ephemeral_port != REDWOOD_QRTR_PORT_FIRST ||
        c->qrtr_last_ephemeral_port != REDWOOD_QRTR_PORT_LAST) {
        return false;
    }
    if (c->has_modem_mhi || c->modem_mhi.base || c->modem_mhi.size || c->apple_abi_qualified) {
        return false;
    }
    // The stock PIL FULL_MODEM override starts at 0x8a200000, inside
    // DSM1. Only the NX769J remoteproc addresses are valid here.
    return c->modem_pas_id == 4 && c->modem_dtb_pas_id == 38 &&
        c->dsm1.base == 0x86b00000 && c->dsm1.size == 0x4900000 &&
        c->dsm2.base == 0x8b400000 && c->dsm2.size == 0x800000 &&
        c->qlink_log.base == 0x84800000 && c->qlink_log.size == 0x200000 &&
        c->mpss.base == 0x8bc00000 && c->mpss.size == 0xf400000 &&
        c->modem_dtb.base == 0x9b000000 && c->modem_dtb.size == 0x80000 &&
        c->mpss.base + c->mpss.size == c->modem_dtb.base &&
        c->modem_dtb.base + c->modem_dtb.size == c->ipa_fw.base &&
        c->ipa_fw.base + c->ipa_fw.size == c->ipa_gsi_fw.base &&
        c->dsm1.base + c->dsm1.size == c->dsm2.base &&
        c->dsm2.base + c->dsm2.size == c->mpss.base;
}

// NX769J FAT16 split files. The relocatable IPA image uses offsets from zero.
// The two MPSS images already use their vendor reservation bases.
struct image_spec {
    const char *path;
    uint32_t size, count;
    const char *sha384[2];
};

static const struct image_spec images[NxMpssCount] = {
    {"image/ipa_fws.mdt", 4204, 5, {
        "e7d26859c7e7c0d40f4a84ef078e8a83755be2d339b670e04f57969499f5ddc63587eb4de29f41c9fdf454dcc6af6c35",
        "f064abfa684cccf67ef50d6539e5b5cc1bdba9c10f58379ca9bd51978344fb413bc7a7b7863ab663175a29e8f9c8a3d1"}},
    {"image/modem_dtb.mdt", 4620, 3, {
        "93535312c7012caa15d36a6d2a047dd9ed9c198f0626bc3d301315d949ac94d2e655847989d79fb29bab1699415ee663",
        "91c7bb13a6934384810400119580ce5f47a757f3ef103a6d4a9ec221a228a7a2dbc37d11b825057854d11fb5c00c4586"}},
    {"image/modem.mdt", 8140, 47, {
        "d5cb15a0bb3c22f0c7c87c8efaca2177790cf555e9b6eb65cdb05a0b106bb1f907a1513253aa83eed5ecf1df2dca9f25",
        "93850154451109542f5b7cb3a4c433a05221791915be1b1f312910fb34841429c297864c65c3f8e383715208059df9d2"}},
};

static uint32_t
word(const uint8_t *p)
{
    return p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static bool
pinned(const uint8_t digest[48], const char *hex)
{
    const char digits[] = "0123456789abcdef";
    for (unsigned i = 0; i < 48; i++) {
        if (digits[digest[i] >> 4] != hex[i * 2] || digits[digest[i] & 15] != hex[i * 2 + 1])
            return false;
    }
    return true;
}

static enum nx769j_mpss_result
read_piece(const struct nx769j_mpss_source *s, struct nx769j_mpss_workspace *w,
    const char *path, uint8_t *dst, uint32_t bytes)
{
    FatFile file = {0};
    int rc = s->open(s->fat, path, &file);
    if (!bytes) return rc == FatNotFound ? NxMpssOk : NxMpssDirectory;
    if (rc || file.directory || file.size != bytes) return NxMpssDirectory;
    while (file.size) {
        size_t used = 0;
        uint32_t before = file.size;
        if (++w->runs > 10000 || s->read_run(s->fat, &file, w->run, sizeof(w->run), &used) ||
            !used || used > sizeof(w->run) || used > before || before - used != file.size)
            return NxMpssRead;
        if (dst) {
            memcpy(dst, w->run, used);
            dst += used;
        } else if (used != bytes) {
            return NxMpssRead; // Header and hash copies must each fit a single run.
        }
    }
    return NxMpssOk;
}

static enum nx769j_mpss_result
stage_image(const struct nx769j_mpss_source *s, struct nx769j_mpss_workspace *w,
    uint8_t *memory, struct nx769j_baseband_region region)
{
    const struct image_spec *spec = &images[w->image];
    const uint8_t *mdt = w->mdt[w->image];
    uint32_t prefix = 52 + spec->count * 32;
    const uint8_t *tail = mdt + prefix;
    uint32_t origin = w->image == NxMpssIpa ? 0 : (uint32_t)region.base;
    uint64_t last = origin;
    uint8_t digest[48];
    if (memcmp(mdt, "\177ELF\1\1\1", 7) || word(mdt + 28) != 52 ||
        word(mdt + 40) != (52 | 32u << 16) || (word(mdt + 44) & 0xffff) != spec->count ||
        word(tail + 4) != 7 || word(tail + 20) != spec->count * 48 ||
        prefix + 0x120 + spec->count * 48 > spec->size) return NxMpssFormat;

    char name[sizeof("image/modem_dtb.b00")];
    size_t n = strlen(spec->path);
    memcpy(name, spec->path, n + 1);
    name[n - 3] = 'b';
    for (w->program = 0; w->program < spec->count; w->program++) {
        uint32_t i = w->program;
        const uint8_t *p = mdt + 52 + i * 32;
        uint32_t kind = word(p), address = word(p + 12), bytes = word(p + 16);
        uint32_t size = word(p + 20), flags = word(p + 24);
        const uint8_t *expected = tail + 0x120 + i * 48;
        const bool terminal = i == spec->count - 1;
        uint8_t *dst = NULL;
        name[n - 2] = (char)('0' + i / 10);
        name[n - 1] = (char)('0' + i % 10);
        if (!i || terminal) {
            if (kind || bytes != (terminal ? spec->size - prefix : prefix) ||
                flags != (terminal ? 0x02000000u : 0x07000000u)) return NxMpssFormat;
        } else {
            if (kind != 1 || !(flags & 0x08000000u) || !size || bytes > size ||
                address < last || (i == 1 && address != origin) ||
                (uint64_t)address + size > origin + region.size) return NxMpssLayout;
            last = (uint64_t)address + size;
            dst = memory + (region.base - nx769j_baseband_sm8650.mpss.base) + (address - origin);
            w->loads++;
            w->copied += bytes;
            w->bss += size - bytes;
        }
        enum nx769j_mpss_result rc = read_piece(s, w, name, dst, bytes);
        if (rc) return rc;
        if (!dst && memcmp(w->run, terminal ? tail : mdt, bytes)) return NxMpssMetadata;
        if (terminal || !bytes) {
            static const uint8_t empty[48] = {0};
            if (memcmp(expected, empty, sizeof(empty))) return NxMpssFormat;
        } else if (!s->sha384(dst ? dst : w->run, bytes, digest) ||
                   memcmp(digest, expected, sizeof(digest))) return NxMpssDigest;
    }
    return NxMpssOk;
}

enum nx769j_mpss_result
nx769j_mpss_inventory(const struct nx769j_mpss_source *s, struct nx769j_mpss_workspace *w)
{
    const struct nx769j_baseband_contract *c = &nx769j_baseband_sm8650;
    if (!w) return NxMpssInput;
    memset(w, 0, sizeof(*w));
    if (!s || !s->fat || s->fat->fat32 || s->fat->cluster_bytes != 16384 ||
        s->fat->sector_bytes != 4096 || !s->open || !s->read_run || !s->sha384 ||
        !nx769j_baseband_contract_valid(c) ||
        c->ipa_gsi_fw.base + c->ipa_gsi_fw.size - c->mpss.base != NX769J_MPSS_STAGE_BYTES) return NxMpssInput;

    // Pin the complete MDT set before modifying private staging memory.
    uint32_t family = 3;
    for (w->image = 0; w->image < NxMpssCount; w->image++) {
        const struct image_spec *spec = &images[w->image];
        uint8_t *mdt = w->mdt[w->image], digest[48];
        enum nx769j_mpss_result rc = read_piece(s, w, spec->path, mdt, spec->size);
        if (rc) return rc;
        if (!s->sha384(mdt, spec->size, digest)) return NxMpssDigest;
        family &= (pinned(digest, spec->sha384[0]) ? 1u : 0u) |
                  (pinned(digest, spec->sha384[1]) ? 2u : 0u);
        if (!family) return NxMpssFamily;
        w->mdt_bytes[w->image] = spec->size;
    }
    w->family = family;
    return NxMpssOk;
}

enum nx769j_mpss_result
nx769j_mpss_stage(const struct nx769j_mpss_source *s, struct nx769j_mpss_workspace *w,
    uint8_t *memory, size_t capacity)
{
    const struct nx769j_baseband_contract *c = &nx769j_baseband_sm8650;
    // Android selects ipa_gsi_region, leaving the adjacent ipa_fw_region untouched.
    const struct nx769j_baseband_region regions[] = {c->ipa_gsi_fw, c->modem_dtb, c->mpss};
    if (!memory || capacity != NX769J_MPSS_STAGE_BYTES) {
        if (w) memset(w, 0, sizeof(*w));
        return NxMpssInput;
    }
    const enum nx769j_mpss_result result = nx769j_mpss_inventory(s, w);
    if (result != NxMpssOk) return result;
    const uint32_t family = w->family;
    w->family = 0;
    // Includes pure BSS segments, end padding and gaps between PT_LOADs.
    memset(memory, 0, capacity);
    for (w->image = 0; w->image < NxMpssCount; w->image++) {
        enum nx769j_mpss_result rc = stage_image(s, w, memory, regions[w->image]);
        if (rc) {
            memset(memory, 0, capacity);
            return rc;
        }
    }
    w->family = family;
    return NxMpssOk;
}

// AP (0) and MPSS (1) have their own partition. The ADSP uses the same
// GLINK item IDs in a different partition and must never satisfy this probe.
static bool
slave_state(HoujiSmemReader *r, const HoujiSmemPart *p, struct nx769j_mpss_sample *s)
{
    uint32_t size, magic, pids, counts;
    if (houji_smem_item_ro(r, p, 435, &s->input, &size) || size < 340 ||
        !houji_smem_read(r, s->input, &magic) || magic != 0x504d5324 ||
        !houji_smem_read(r, s->input + 4, &s->features) || (s->features & 255) != 1 ||
        !houji_smem_read(r, s->input + 8, &pids) || pids != 1 ||
        !houji_smem_read(r, s->input + 12, &counts) ||
        !houji_smem_read(r, s->input + 16, &s->flags)) return false;
    uint32_t used = counts >> 16, total = counts & 0xffff;
    if (total > 16 || used > total) return false;
    s->partition = p->offset;
    bool found = false;
    for (unsigned i = 0; i < used; ++i) {
        uint32_t entry = s->input + 20 + i * 20;
        uint32_t name[4];
        for (unsigned j = 0; j < 4; j++)
            if (!houji_smem_read(r, entry + 4 * j, &name[j])) return false;
        if (memcmp(name, "slave-kernel", sizeof("slave-kernel"))) continue;
        if (found || !houji_smem_read(r, entry + 16, &s->slave)) return false;
        s->slot = i;
        found = true;
    }
    return found;
}

static bool
fifo_pending(uint32_t size, uint32_t tail, uint32_t head, uint32_t *pending)
{
    if (size < 32 || ((size | tail | head) & 7) || tail >= size || head >= size) return false;
    *pending = head >= tail ? head - tail : size - tail + head;
    return true;
}

static bool
observe_glink(HoujiSmemReader *r, const HoujiSmemPart *p, struct nx769j_mpss_sample *s,
    struct mpss_snapshot *snapshot)
{
    uint32_t desc, bytes, tx, tx_size, rx, rx_size, cursors[4];
    int rc = houji_smem_item_ro(r, p, 478, &desc, &bytes);
    if (rc == HoujiSmemMissing) return true;
    if (rc || bytes != 32) return false;
    rc = houji_smem_item_ro(r, p, 479, &tx, &tx_size);
    if (rc == HoujiSmemMissing) return true;
    if (rc) return false;
    rc = houji_smem_item_ro(r, p, 480, &rx, &rx_size);
    if (rc == HoujiSmemMissing) return true;
    if (rc) return false;
    for (unsigned i = 0; i < 4; i++)
        if (!houji_smem_read(r, desc + 4 * i, &cursors[i])) return false;
    if (!fifo_pending(tx_size, cursors[0], cursors[1], &s->tx_pending) ||
        !fifo_pending(rx_size, cursors[2], cursors[3], &s->rx_pending)) return false;
    if (s->rx_pending >= 16) {
        uint32_t at = cursors[2], cmd, len;
        if (!houji_smem_read(r, rx + at, &cmd) || !houji_smem_read(r, rx + at + 4, &len))
            return false;
        if ((cmd & 0xffff) == 2 && (len & 0xffff) == sizeof("IPCRTR")) {
            uint32_t name[2];
            at = (at + 8) % rx_size;
            if (!houji_smem_read(r, rx + at, &name[0]) ||
                !houji_smem_read(r, rx + at + 4, &name[1])) return false;
            s->ipcrtr_open_pending = !memcmp(name, "IPCRTR", sizeof("IPCRTR"));
        }
    }
    for (unsigned i = 0; i < 4; i++) {
        uint32_t again;
        if (!houji_smem_read(r, desc + i * 4, &again) || cursors[i] != again) return false;
    }
    s->rings_valid = true;
    if (snapshot) *snapshot = (struct mpss_snapshot){
        .rings = {desc, tx, tx_size, rx, rx_size},
        .tx_tail = cursors[0], .tx_head = cursors[1], .rx_tail = cursors[2], .rx_head = cursors[3]};
    return true;
}

bool
nx769j_mpss_observe(nx769j_smem_read32 read, void *context, struct nx769j_mpss_sample *state)
{
    return nx769j_mpss_snapshot(read, context, state, NULL, NULL);
}

bool
nx769j_mpss_snapshot(nx769j_smem_read32 read, void *context, struct nx769j_mpss_sample *state,
    struct mpss_snapshot *snapshot, const struct mpss_snapshot *prior)
{
    if (!state) return false;
    struct nx769j_mpss_sample old = *state, sample = {0}, again = {0};
    *state = sample;
    HoujiSmemReader r = {.read = read, .context = context,
        .size = (uint32_t)nx769j_baseband_sm8650.smem.size, .limit = 16384};
    HoujiSmemPart part;
    if (houji_smem_partition_ro(&r, 0, 1, &part)) return false;
    const bool bound = prior && prior->partition;
    if (bound && (part.offset != prior->partition || part.size != prior->bytes ||
        part.hosts != prior->hosts || part.cacheline != prior->line ||
        part.uncached < prior->uncached || part.cached > prior->cached)) return false;
    uint32_t off = 0, len = 0;
    const int rc = houji_smem_item_ro(&r, &part, 435, &off, &len);
    const bool absent = rc == HoujiSmemMissing;
    if (absent) {
        // Only the exclusively owned end point can remember a cold absence.
        // The public observer still reports an unreadable peer as unavailable.
        if (!snapshot || !prior || old.input) return false;
        sample.partition = part.offset;
    } else if (rc || !slave_state(&r, &part, &sample) || sample.input != off) return false;
    if (!observe_glink(&r, &part, &sample, snapshot)) return false;
    if (absent) {
        if (houji_smem_item_ro(&r, &part, 435, &off, &len) != HoujiSmemMissing ||
            sample.tx_pending || sample.rx_pending) return false;
    } else if (!slave_state(&r, &part, &again) || again.input != sample.input ||
               again.slot != sample.slot || again.flags != sample.flags ||
               again.features != sample.features || again.slave != sample.slave) return false;
    if (houji_smem_same_header(&r, &part)) return false;
    if (snapshot) {
        snapshot->partition = part.offset;
        snapshot->bytes = part.size;
        snapshot->hosts = part.hosts;
        snapshot->line = part.cacheline;
        snapshot->uncached = part.uncached;
        snapshot->cached = part.cached;
    }

    // Android names the slave IRQs fatal, ready, handover, stop-ack and
    // shutdown-ack at bits 0, 1, 2, 3 and 7. A high first sample is undated.
    const uint32_t ready = 2, mask = 1 | ready | 8 | 128;
    const bool appended = bound && !old.input && !absent;
    if (appended && (len < 340 || off < part.offset + prior->uncached + 16 ||
        off > part.offset + part.uncached || len > part.offset + part.uncached - off))
        return false;
    sample.ready_edge = (appended || (old.partition == sample.partition && old.input == sample.input &&
        old.slot == sample.slot && old.features == sample.features && old.flags == sample.flags &&
        !(old.slave & mask))) && (sample.slave & mask) == ready;
    *state = sample;
    return true;
}
