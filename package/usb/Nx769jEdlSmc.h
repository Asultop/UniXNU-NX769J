/* SPDX-License-Identifier: MIT */
#ifndef NX769J_EDL_SMC_H
#define NX769J_EDL_SMC_H
/* SMCCC 1.x, including the Qualcomm interrupted-call continuation in x6. */
static struct nx_edl_result edl_smc_call(uint32_t fid, uint64_t arg1, uint64_t arg2, uint64_t arg3, int trace_usb)
{
    /* A timed-out poller can be holding busy in MMIO. The watchdog must
     * never touch the controller, not even to print the reset trace. */
#ifndef NX_EDL_QUIET_ONLY
    if (trace_usb) edl_trace_call(fid, arg1);
#else
    (void)trace_usb;
#endif
    register uint64_t x0 __asm__("x0") = fid, x1 __asm__("x1") = arg1;
    register uint64_t x2 __asm__("x2") = arg2, x3 __asm__("x3") = arg3;
    register uint64_t x4 __asm__("x4") = 0, x5 __asm__("x5") = 0;
    register uint64_t x6 __asm__("x6") = 0, x7 __asm__("x7") = 0;
    for (unsigned attempt = 0; attempt < 64; attempt++) {
        __asm__ volatile("dsb sy\n\tsmc #0\n\tisb" : "+r"(x0), "+r"(x1), "+r"(x2), "+r"(x3),
                         "+r"(x4), "+r"(x5), "+r"(x6), "+r"(x7) ::
                         "x8", "x9", "x10", "x11", "x12", "x13", "x14", "x15", "x16", "x17", "cc", "memory");
        /* Stock ResetRuntimeDxe reissues yielding SCM32 calls with the
         * returned registers while w0 is positive. SCM64 I/O resumes with
         * the original arguments and the continuation in x6. */
        if ((fid >> 24) == 0x02 && (int32_t)x0 > 0) continue;
        if ((fid >> 24) != 0xc2 || x0 != 1) {
#ifndef NX_EDL_QUIET_ONLY
            char trace[] = "\r\nNX769J EDL SMC 0000000000000000 0000000000000000\r\n";
            nx_edl_hex(trace + sizeof("\r\nNX769J EDL SMC ") - 1, fid);
            nx_edl_hex(trace + sizeof("\r\nNX769J EDL SMC 0000000000000000 ") - 1, x0);
            if (trace_usb) dwc3_queue(dev, trace, sizeof(trace) - 1);
#endif
            return (struct nx_edl_result){(int32_t)x0, x1};
        }
        x1 = arg1;
        x2 = arg2;
        x3 = arg3;
        x4 = x5 = x7 = 0;
    }
    return (struct nx_edl_result){-1, 0};
}

#ifndef NX_EDL_QUIET_ONLY
static struct nx_edl_result edl_smc(uint32_t fid, uint64_t a, uint64_t b, uint64_t c)
{
    return edl_smc_call(fid, a, b, c, 1);
}
#endif

static struct nx_edl_result edl_smc_quiet(uint32_t fid, uint64_t a, uint64_t b, uint64_t c)
{
    return edl_smc_call(fid, a, b, c, 0);
}

#endif
