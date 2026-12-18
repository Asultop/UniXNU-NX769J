// SPDX-License-Identifier: BSD-2-Clause-Patent
// NX769J modem resources and SM8650 protocol defaults. This file contains no hardware
// access. A platform owner supplies resources and advances stages only after
// the corresponding evidence exists.
#pragma once

#include <stdbool.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define NX769J_BASEBAND_CONTRACT_SCHEMA 2u
#define NX769J_BASEBAND_MAX_QMI_PACKET 8192u

enum nx769j_baseband_stage {
    Nx769jBasebandBoardContract = 0,
    Nx769jBasebandPowerReset,
    Nx769jBasebandIpaFirmware,
    Nx769jBasebandModemDtbPas,
    Nx769jBasebandModemPas,
    Nx769jBasebandSmp2p,
    Nx769jBasebandGlinkQrtr,
    Nx769jBasebandQmiControl,
    Nx769jBasebandIpaData,
    Nx769jBasebandAppleAbm,
    Nx769jBasebandCommCenter,
    Nx769jBasebandStageCount
};

struct nx769j_baseband_region {
    uint64_t base;
    uint64_t size;
};

struct nx769j_baseband_contract {
    uint32_t schema;
    const char *os_profile;
    const char *apple_product;
    const char *apple_board;

    const char *mss_compatible;
    struct nx769j_baseband_region mss;
    struct nx769j_baseband_region mpss;
    struct nx769j_baseband_region modem_dtb;
    struct nx769j_baseband_region dsm1;
    struct nx769j_baseband_region dsm2;
    struct nx769j_baseband_region qlink_log;
    struct nx769j_baseband_region ipa;
    struct nx769j_baseband_region gsi;
    struct nx769j_baseband_region ipa_fw;
    struct nx769j_baseband_region ipa_gsi_fw;
    struct nx769j_baseband_region ipa_iova;
    struct nx769j_baseband_region smem;
    struct nx769j_baseband_region rmtfs;
    struct nx769j_baseband_region adsp_mhi;
    struct nx769j_baseband_region modem_mhi;

    uint32_t modem_pas_id;
    uint32_t modem_dtb_pas_id;
    uint32_t ipa_pas_id;
    uint32_t ipa_hw_ver;
    uint32_t ipa_ap_sid;
    uint32_t ipa_uc_sid;
    uint32_t ipa_wlan_sid;
    uint32_t ipa_spi;
    uint32_t gsi_spi;
    uint32_t ipa_ee;

    uint32_t smp2p_smem_in;
    uint32_t smp2p_smem_out;
    uint32_t telemetry_local_pid;
    uint32_t remote_pid;
    uint32_t glink_mbox_client;
    uint32_t glink_mbox_signal;
    uint32_t smp2p_mbox_signal;

    uint32_t qrtr_local_node;
    uint32_t qrtr_remote_node;
    uint32_t qrtr_control_port;
    uint32_t qrtr_first_ephemeral_port;
    uint32_t qrtr_last_ephemeral_port;

    uint32_t ssctl_qmi_instance;
    uint32_t rmtfs_client_id;
    bool has_modem_mhi;
    bool apple_abi_qualified;
};

extern const struct nx769j_baseband_contract nx769j_baseband_sm8650;

const char *nx769j_baseband_stage_name(enum nx769j_baseband_stage stage);
// This is an evidence ledger, not an execution schedule. It accepts only the
// immediate transition so a caller cannot skip an unproven dependency.
bool nx769j_baseband_stage_follows(enum nx769j_baseband_stage previous,
    enum nx769j_baseband_stage next);
bool nx769j_baseband_contract_valid(const struct nx769j_baseband_contract *contract);

#ifdef __cplusplus
}
#endif
