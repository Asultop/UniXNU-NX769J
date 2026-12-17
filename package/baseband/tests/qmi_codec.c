/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <assert.h>
#include <errno.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/redwood_qmi.h>

struct reply {
    struct qmi_response_type_v01 response;
};

int main(void) {
    const struct qmi_elem_info ei[] = {
        {QMI_STRUCT, 1, sizeof(struct qmi_response_type_v01), NO_ARRAY, 2,
         offsetof(struct reply, response), qmi_response_type_v01_ei},
        {QMI_EOTI, 0, 0, NO_ARRAY, 0, 0, NULL},
    };
    struct reply source = {{QMI_RESULT_SUCCESS_V01, QMI_ERR_NONE_V01}};
    uint8_t message[64] = {0};
    int length = redwood_qmi_encode(QMI_RESPONSE, 0x1234, 0x5678, ei, &source, message, sizeof(message));
    assert(length == QMI_HEADER_SIZE + 7);
    assert(message[0] == QMI_RESPONSE && message[1] == 0x78 && message[2] == 0x56);
    assert(message[3] == 0x34 && message[4] == 0x12);
    assert(message[5] == (uint8_t)(length - QMI_HEADER_SIZE) && message[6] == 0);
    struct reply decoded = {{0xffff, 0xffff}};
    assert(redwood_qmi_decode(message, (size_t)length, ei, &decoded) == length);
    assert(decoded.response.result == QMI_RESULT_SUCCESS_V01);
    assert(decoded.response.error == QMI_ERR_NONE_V01);
    for (size_t size = 0; size < (size_t)length; ++size) {
        struct reply truncated = {{0xffff, 0xffff}};
        assert(redwood_qmi_decode(message, size, ei, &truncated) < 0);
    }
    uint8_t tiny[16] = {0};
    assert(redwood_qmi_encode(QMI_RESPONSE, 1, 2, ei, &source, tiny, QMI_HEADER_SIZE + 6) < 0);
    length = redwood_qmi_encode(QMI_RESPONSE, 0x1234, 0x5678, ei, &source, message, sizeof(message));
    assert(length == QMI_HEADER_SIZE + 7);
    message[5]++;
    struct reply malformed = {{0xffff, 0xffff}};
    assert(redwood_qmi_decode(message, (size_t)length, ei, &malformed) < 0);
    puts("PASS: QMI response TLV encode/decode, header, truncation, capacity and declared length");
    return 0;
}
