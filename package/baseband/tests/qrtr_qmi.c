// SPDX-License-Identifier: BSD-2-Clause-Patent
// A scripted IPCRTR peer. Only the byte transport is supplied by the test.
#include <assert.h>
#include <errno.h>
#include <stdio.h>
#include <string.h>
#include <sys/redwood_qmi.h>
#include <sys/redwood_qrtr_router.h>
#include "Nx769jBaseband.h"

enum { DMS = 2, GET_MODE = 0x2d, SERVER_PORT = 0x22, CLIENT_PORT = 0x4000 };
#define CTRL 0xfffffffeu
#define BCAST 0xffffffffu

static struct {
    uint8_t bytes[32 + 8192];
    size_t length;
    unsigned calls;
    int error;
} wire;

static int
capture(void *context, const void *bytes, size_t length)
{
    assert(context == &wire && length <= sizeof(wire.bytes));
    ++wire.calls;
    memcpy(wire.bytes, bytes, length);
    wire.length = length;
    return wire.error;
}

static const struct redwood_qrtr_endpoint endpoint = {&wire, capture};

// Both supported hosts are little-endian. memcpy keeps unaligned RX safe.
static void
expect_tx(const uint32_t header[8], const void *data, size_t size)
{
    assert(wire.length == 32 + ((size + 3) & ~(size_t)3));
    assert(!memcmp(header, wire.bytes, 32));
    assert(!memcmp(data, wire.bytes + 32, size));
    for (size_t i = 32 + size; i < wire.length; ++i) {
        assert(wire.bytes[i] == 0);
    }
}

static int
control(uint32_t type, uint32_t service, uint32_t word, uint32_t node, uint32_t port)
{
    const uint32_t packet[] = {1, type, 0, CTRL, 0, 20, 1, CTRL, type, service, word, node, port};
    return redwood_qrtr_router_receive(packet, sizeof(packet));
}

static unsigned arrivals, departures;

static int
connect_dms(struct qmi_handle *handle, struct qmi_service *service)
{
    assert(service->service == DMS && service->version == 1 && service->instance == 0x1234);
    assert(service->node == 0 && service->port == SERVER_PORT);
    ++arrivals;
    return redwood_qmi_connect(handle->sock, service->node, service->port);
}

static void
disconnect_dms(struct qmi_handle *handle, struct qmi_service *service)
{
    assert(handle && service->service == DMS && service->port == SERVER_PORT);
    ++departures;
}

static const struct qmi_ops ops = {.new_server = connect_dms, .del_server = disconnect_dms};

struct mode_reply {
    struct qmi_response_type_v01 result;
    uint8_t mode;
};

static const struct qmi_elem_info mode_ei[] = {
    {QMI_STRUCT, 1, sizeof(struct qmi_response_type_v01), NO_ARRAY, 2,
        offsetof(struct mode_reply, result), qmi_response_type_v01_ei},
    {QMI_UNSIGNED_1_BYTE, 1, 1, NO_ARRAY, 1, offsetof(struct mode_reply, mode), NULL},
    {QMI_EOTI, 0, 0, NO_ARRAY, 0, 0, NULL},
};

static void
test_contract(void)
{
    struct nx769j_baseband_contract c = nx769j_baseband_sm8650;
    assert(nx769j_baseband_contract_valid(&c));
    assert(!strcmp(c.os_profile, "ios-27.0.1-24A446"));
    assert(!strcmp(c.apple_product, "iPhone17,2") && !strcmp(c.apple_board, "D94AP"));
    assert(!c.has_modem_mhi && !c.apple_abi_qualified);
    assert(c.glink_mbox_signal == 0 && c.smp2p_mbox_signal == 2);
    assert(c.modem_pas_id == 4 && c.modem_dtb_pas_id == 0x26 && c.ssctl_qmi_instance == 0x12);
    c.glink_mbox_signal = 2;
    assert(!nx769j_baseband_contract_valid(&c));
    c = nx769j_baseband_sm8650;
    c.mpss.size -= 4096;
    assert(!nx769j_baseband_contract_valid(&c));
    c = nx769j_baseband_sm8650;
    c.modem_mhi = c.adsp_mhi;
    assert(!nx769j_baseband_contract_valid(&c));
    assert(!strcmp(nx769j_baseband_stage_name((enum nx769j_baseband_stage)-1), "invalid"));
    assert(nx769j_baseband_stage_follows(Nx769jBasebandGlinkQrtr, Nx769jBasebandQmiControl));
    assert(!nx769j_baseband_stage_follows(Nx769jBasebandGlinkQrtr, Nx769jBasebandAppleAbm));
}

static void
test_start_and_reject(void)
{
    const uint32_t hello[] = {1, 2, 0, CTRL, 0, 4, 1, CTRL, 2};
    assert(redwood_qrtr_router_receive(hello, sizeof(hello)) == -ENOTCONN);
    wire.error = EAGAIN;
    assert(redwood_qrtr_router_start(&endpoint, 1) == EAGAIN);
    assert(!redwood_qrtr_router_active());
    assert(redwood_qrtr_router_statistics()->tx_errors == 1);
    wire.error = 0;
    assert(!redwood_qrtr_router_start(&endpoint, nx769j_baseband_sm8650.qrtr_local_node));
    expect_tx((uint32_t[]){1, 2, 1, CTRL, 0, 20, BCAST, CTRL}, (uint32_t[]){2, 0, 0, 0, 0}, 20);
    unsigned calls = wire.calls;
    uint32_t bad[] = {1, 4, 9, CTRL, 0, 20, 1, CTRL, 4, DMS, 1, 9, SERVER_PORT, 0};
    for (size_t length = 0; length < 52; ++length) {
        assert(redwood_qrtr_router_receive(bad, length) == -EINVAL);
    }
    assert(redwood_qrtr_router_receive(bad, sizeof(bad)) == -EINVAL);
    bad[8] = 5;
    assert(redwood_qrtr_router_receive(bad, 52) == -EINVAL);
    bad[8] = 4;
    bad[11] = 0;
    assert(redwood_qrtr_router_receive(bad, 52) == -EINVAL);
    assert(control(4, DMS, 1, 0, CTRL) == -EINVAL);
    assert(redwood_qrtr_router_statistics()->servers_added == 0);
    assert(!redwood_qrtr_router_receive(hello, sizeof(hello)));
    assert(!redwood_qrtr_router_receive(hello, sizeof(hello)));
    assert(wire.calls == calls); // No HELLO echo loop or output from malformed traffic.
    assert(control(4, 0, 0, 0, 0) == 0);
    assert(redwood_qrtr_router_statistics()->servers_added == 0);
}

static void
test_dms(void)
{
    struct qmi_handle handle;
    struct qmi_txn txn;
    struct mode_reply reply = {{0xffff, 0xffff}, 0xff};
    redwood_qmi_set_transport(redwood_qrtr_router_transport());
    assert(!qmi_handle_init(&handle, 128, &ops, NULL));
    assert(!qmi_add_lookup(&handle, DMS, 1, 0x1234));
    assert(!control(4, DMS, 0x123402, 0, SERVER_PORT));
    assert(!arrivals);
    assert(!control(4, DMS, 0x123401, 0, SERVER_PORT));
    assert(!control(4, DMS, 0x123401, 0, SERVER_PORT));
    assert(!control(5, DMS, 0x123402, 0, SERVER_PORT)); // stale deletion
    assert(arrivals == 1 && !departures);

    assert(qmi_txn_init(&handle, &txn, mode_ei, &reply) == 1);
    wire.error = EAGAIN;
    assert(qmi_send_request(&handle, NULL, &txn, GET_MODE, 0, NULL, NULL) == -EAGAIN);
    wire.error = 0;
    assert(!qmi_send_request(&handle, NULL, &txn, GET_MODE, 0, NULL, NULL));
    expect_tx((uint32_t[]){1, 1, 1, CLIENT_PORT, 0, 7, 0, SERVER_PORT},
        (uint8_t[]){0, 1, 0, GET_MODE, 0, 0, 0}, 7);

    uint8_t storage[53] = {0};
    uint8_t *packet = storage + 1;
    memcpy(packet, (uint32_t[]){1, 1, 0, SERVER_PORT, 0, 18, 1, CLIENT_PORT}, 32);
    // Independent wire fixture. Result TLV followed by operating mode TLV.
    memcpy(packet + 32, (uint8_t[]){2, 1, 0, GET_MODE, 0, 11, 0,
        2, 4, 0, 0, 0, 0, 0, 1, 1, 0, 3}, 18);
    packet[8] = 7;
    assert(redwood_qrtr_router_receive(packet, 52) == -EINVAL);
    packet[8] = 0;
    const unsigned mismatch[] = {12, 33, 35, 37}; // source, transaction, message, QMI length
    for (unsigned i = 0; i < sizeof(mismatch) / sizeof(mismatch[0]); ++i) {
        packet[mismatch[i]] ^= 1;
        assert(!redwood_qrtr_router_receive(packet, 52));
        packet[mismatch[i]] ^= 1;
        assert(!txn.done && reply.mode == 0xff);
    }
    packet[16] = 1;
    wire.error = EAGAIN;
    assert(redwood_qrtr_router_receive(packet, 52) == -EAGAIN);
    assert(!txn.done);
    wire.error = 0;
    assert(!redwood_qrtr_router_receive(packet, 52));
    expect_tx((uint32_t[]){1, 7, 1, CLIENT_PORT, 0, 20, 0, SERVER_PORT},
        (uint32_t[]){7, 1, CLIENT_PORT, 0, 0}, 20);
    assert(redwood_qmi_txn_wait_ms(&txn, 0) == 18);
    assert(reply.result.result == 0 && reply.result.error == 0 && reply.mode == 3);

    assert(qmi_txn_init(&handle, &txn, mode_ei, &reply) == 2);
    assert(!qmi_send_request(&handle, NULL, &txn, GET_MODE, 0, NULL, NULL));
    assert(!control(5, DMS, 0x123401, 0, SERVER_PORT));
    assert(redwood_qmi_txn_wait_ms(&txn, 0) == -ENOTCONN && departures == 1);
    assert(qmi_txn_init(&handle, &txn, mode_ei, &reply) == 3);
    assert(qmi_send_request(&handle, NULL, &txn, GET_MODE, 0, NULL, NULL) == -ENOTCONN);
    qmi_txn_cancel(&txn);
    assert(!control(4, DMS, 0x123401, 0, SERVER_PORT));
    assert(!control(3, 0, 0, 0, 0));
    assert(arrivals == 2 && departures == 2);
    assert(!control(4, DMS, 0x123401, 0, SERVER_PORT));
    qmi_handle_release(&handle);
    expect_tx((uint32_t[]){1, 6, 1, CTRL, 0, 20, 0, CTRL},
        (uint32_t[]){6, 1, CLIENT_PORT, 0, 0}, 20);
    assert(redwood_qrtr_router_receive(packet, 52) == -ENOENT);

    assert(!qmi_handle_init(&handle, 128, &ops, NULL));
    assert(!qmi_add_lookup(&handle, DMS, 0, 0));
    assert(!qmi_add_lookup(&handle, DMS, 0, 0));
    assert(arrivals == 4); // existing server replayed once with its actual version
    assert(qmi_txn_init(&handle, &txn, mode_ei, &reply) == 1);
    assert(!qmi_send_request(&handle, NULL, &txn, GET_MODE, 0, NULL, NULL));
    assert(redwood_qmi_txn_wait_ms(&txn, 0) == -ETIMEDOUT);
    // A valid frame with a corrupt inner TLV must produce a decode error.
    struct sockaddr_qrtr destination = {.sq_node = 0, .sq_port = SERVER_PORT};
    assert(qmi_txn_init(&handle, &txn, mode_ei, &reply) == 2);
    assert(!qmi_send_request(&handle, &destination, &txn, GET_MODE, 0, NULL, NULL));
    packet[16] = 0;
    packet[28] = 1; // second client port, 0x4001
    packet[33] = 2;
    packet[40] = 0xff;
    assert(!redwood_qrtr_router_receive(packet, 52));
    assert(redwood_qmi_txn_wait_ms(&txn, 0) == -EINVAL);
    // Preserve the modem's actual QMI error even when decoding succeeds.
    assert(qmi_txn_init(&handle, &txn, mode_ei, &reply) == 3);
    assert(!qmi_send_request(&handle, &destination, &txn, GET_MODE, 0, NULL, NULL));
    packet[33] = 3;
    packet[40] = 4;
    packet[42] = QMI_RESULT_FAILURE_V01;
    packet[44] = QMI_ERR_MALFORMED_MSG_V01;
    assert(!redwood_qrtr_router_receive(packet, 52));
    assert(redwood_qmi_txn_wait_ms(&txn, 0) == 18);
    assert(reply.result.result == QMI_RESULT_FAILURE_V01 && reply.result.error == QMI_ERR_MALFORMED_MSG_V01);
    qmi_handle_release(&handle);
    redwood_qmi_set_transport(NULL);
    assert(!control(3, 0, 0, 0, 0));
    assert(departures == 2);
    assert(redwood_qrtr_router_statistics()->data_tx == 5);
    assert(redwood_qrtr_router_statistics()->tx_errors == 2);
}

static void
test_capacity(void)
{
    const struct redwood_qrtr_ops *transport = redwood_qrtr_router_transport();
    struct redwood_qrtr_port *ports[16];
    static const uint8_t data[8193] = {1};
    for (unsigned i = 0; i < 16; ++i) {
        ports[i] = transport->open(NULL, NULL, NULL);
        assert(ports[i]);
    }
    assert(!transport->open(NULL, NULL, NULL));
    assert(transport->lookup(ports[0], DMS, 256, 0) == EINVAL);
    for (unsigned i = 1; i <= 64; ++i) {
        assert(!transport->lookup(ports[0], i, 1, 0));
        assert(!control(4, i, 1, 0, i));
    }
    assert(control(4, 65, 1, 0, 65) == -ENOSPC);
    assert(transport->lookup(ports[1], 65, 1, 0) == ENOSPC);
    assert(!transport->send(ports[0], 0, SERVER_PORT, data, 8192));
    assert(wire.length == sizeof(wire.bytes));
    assert(transport->send(ports[0], 0, SERVER_PORT, data, sizeof(data)) == EINVAL);
    assert(transport->send(ports[0], 9, SERVER_PORT, data, 1) == ENOTCONN);
    transport->close(ports[0]);
    assert(!transport->lookup(ports[1], 65, 1, 0));
    for (unsigned i = 1; i < 16; ++i) {
        transport->close(ports[i]);
    }
    redwood_qrtr_router_stop();
    assert(!redwood_qrtr_router_active());
    assert(!transport->open(NULL, NULL, NULL));
}

int
main(void)
{
    test_contract();
    test_start_and_reject();
    test_dms();
    test_capacity();
    puts("PASS: QRTR v1, QMI DMS transaction, flow control, loss and capacity");
    return 0;
}
