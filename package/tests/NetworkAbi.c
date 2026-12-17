/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <assert.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include "nw_abi.h"
#include "nw_control_endpoint.h"
#include "qbt.h"

static uint64_t now_ms(void) { return 1; }
static void sleep_ms(unsigned int ms) { (void)ms; }
static void poll_cb(void) {}
static void log_cb(int level, const char *line) { (void)level; (void)line; }
static void halt_cb(void) {}
static void *alloc_cb(size_t n) { (void)n; return NULL; }
static void free_cb(void *p) { (void)p; }
static void *dma_alloc_cb(size_t n, uint64_t *bus) { (void)n; *bus = 0; return NULL; }
static void dma_free_cb(size_t n, void *p, uint64_t bus) { (void)n; (void)p; (void)bus; }
static uint64_t dma_map_cb(void *p, size_t n, int dir) { (void)p; (void)n; (void)dir; return 0; }
static void dma_sync_cb(uint64_t bus, size_t n, int dir) { (void)bus; (void)n; (void)dir; }
static int fw_get_cb(const char *name, const uint8_t **data, size_t *size) {
    (void)name; *data = NULL; *size = 0; return -1;
}
static int qfw_get(void *ctx, const char *name, const uint8_t **data, size_t *size) {
    (void)ctx; return fw_get_cb(name, data, size);
}
static uint64_t now_ns_cb(void) { return 2; }
static uint64_t qnow_ns(void *ctx) { (void)ctx; return 2; }
static uint64_t boot_ns_cb(void) { return 3; }
static void busy_cb(unsigned int us) { (void)us; }
static void preempt_cb(void) {}
static int cfg_read_cb(int off, int size, uint32_t *v) { (void)off; (void)size; *v = 0; return 0; }
static int cfg_write_cb(int off, int size, uint32_t v) { (void)off; (void)size; (void)v; return 0; }
static int msi_cb(uint32_t *lo, uint32_t *hi, uint32_t *data) { *lo = *hi = *data = 0; return 0; }
static void *qalloc(void *ctx, size_t n) { (void)ctx; (void)n; return NULL; }
static void qrelease(void *ctx, void *p, size_t n) { (void)ctx; (void)p; (void)n; }
static size_t uart_write(void *ctx, const uint8_t *p, size_t n) { (void)ctx; (void)p; return n; }
static bool uart_drained(void *ctx) { (void)ctx; return true; }
static int uart_speed(void *ctx, uint32_t speed) { (void)ctx; (void)speed; return 0; }
static int uart_flow(void *ctx, bool on) { (void)ctx; (void)on; return 0; }
static int clock_cb(void *ctx, bool on) { (void)ctx; (void)on; return 0; }
static void pump_cb(void *ctx) { (void)ctx; }
static void wait_cb(void *ctx, uint64_t deadline) { (void)ctx; (void)deadline; }
static size_t receive_cb(void *ctx, const uint8_t *p, size_t n) { (void)ctx; (void)p; return n; }
static void qlog(void *ctx, int level, const char *line) { (void)ctx; (void)level; (void)line; }

int main(void) {
    struct lx_platform platform = {
        now_ms, sleep_ms, poll_cb, log_cb, halt_cb, alloc_cb, free_cb,
        dma_alloc_cb, dma_free_cb, dma_map_cb, dma_sync_cb, fw_get_cb,
        now_ns_cb, boot_ns_cb, busy_cb, preempt_cb, preempt_cb
    };
    struct nw_board board = {
        NULL, 0, 0x1107, 0, 0, cfg_read_cb, cfg_write_cb, msi_cb, NULL, 0
    };
    struct qbt_platform qbt = {
        NULL, qalloc, qrelease, qnow_ns, uart_write, uart_drained,
        uart_speed, uart_flow, clock_cb, pump_cb, wait_cb, receive_cb,
        qfw_get, NULL, qlog, NULL
    };
    struct nw_control_transport transport = {NULL, NULL, NULL};
    struct nw_control_dispatch dispatch = {NULL, NULL, NULL, NULL};
    assert(platform.now_ms() == 1 && platform.now_ns() == 2 && platform.boottime_ns() == 3);
    assert(board.device_id == 0x1107 && board.bar_len == 0);
    assert(qbt.now_ns(NULL) == 2 && qbt.uart_write(NULL, NULL, 3) == 3);
    assert(transport.context == NULL && dispatch.context == NULL);
    return 0;
}
