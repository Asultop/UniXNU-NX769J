// SPDX-License-Identifier: BSD-2-Clause-Patent
#include "Nx769jBaseband.h"
#include <stddef.h>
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
        !region_valid(c->dsm1) || !region_valid(c->dsm2) || !region_valid(c->ipa) ||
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
    return c->mpss.base + c->mpss.size == c->modem_dtb.base &&
        c->modem_dtb.base + c->modem_dtb.size == c->ipa_fw.base &&
        c->ipa_fw.base + c->ipa_fw.size == c->ipa_gsi_fw.base &&
        c->dsm1.base + c->dsm1.size == c->dsm2.base &&
        c->dsm2.base + c->dsm2.size == c->mpss.base;
}
