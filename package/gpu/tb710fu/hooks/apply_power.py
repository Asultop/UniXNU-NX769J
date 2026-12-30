# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Apply after the TB build has verified and sliced the NX Resident owner."""


def patch_power(text):
    def change(old, new):
        nonlocal text
        if text.count(old) != 1:
            raise ValueError('Unexpected or already patched NX vote owner at ' + old[:64])
        text = text.replace(old, new)
    change('extern "C" __attribute__((weak,noinline)) uint64_t nx769j_last_touch_abs(void) { return 0; }',
           '''#if !defined(NX769J_TB_BRIDGE) || !NX769J_TB_BRIDGE
#error "The TB view requires a paired NX governor bridge"
#endif
extern "C" uint64_t nx769j_last_touch_abs(void);
extern "C" uint64_t tb710fu_touch_last_mach(void);
extern "C" void tb710fu_governor_wait(unsigned, uint64_t);''')
    change('''// The static bootstrap link cannot resolve an absent weak_import. The
// touch provider overrides this no-input fallback in the resident link.
''','')
    change('unsigned gVoteState;', '''unsigned gVoteState;
// A single writer publishes the original poll time and acknowledged OPP
// together. Rounding down by at most 15 Mach ticks cannot renew a lease.
uint64_t gTbVoteReceipt;''')
    change('''    for (;;) {
        nx_observer_usb_status s{};''','''    for (;;) {
        // Start before any observation so a simultaneous HID edge is seen
        // either by this sample or by the arm/recheck below.
        const uint64_t sampleStart = mach_absolute_time();
        nx_observer_usb_status s{};''')
    change('const uint64_t lastTouch = interactive ? nx769j_last_touch_abs() : 0;',
           'const uint64_t lastTouch = interactive ? tb710fu_touch_last_mach() : 0;')
    change('''        if (stopping && policy.current == Vote::Floor) break;''',
           '''        static_assert(Vote::Touch < 16 && Vote::Render < 16);
        const bool confirmed = !stopping && healthy && supervised && mv &&
            target == policy.current && (target == Vote::Touch || target == Vote::Render);
        __atomic_store_n(&gTbVoteReceipt, confirmed ? (sampleStart & ~15ull) | target : 0ull,
                         __ATOMIC_RELEASE);
        if (stopping && policy.current == Vote::Floor) break;''')
    change('''        IOSleep(stopping ? 1 : 8);''',
           '''        if (stopping) IOSleep(1);
        else tb710fu_governor_wait(8, sampleStart);''')
    signature='extern "C" void nx769j_resident_gpu_vote_start(unsigned (*supplyMv)(int))'
    change(signature,'''extern "C" uint64_t nx769j_tb_vote_receipt(void)
{
    const uint64_t receipt = __atomic_load_n(&gTbVoteReceipt, __ATOMIC_ACQUIRE);
    return __atomic_load_n(&gVoteState, __ATOMIC_ACQUIRE) == Running ? receipt : 0;
}

'''+signature)
    return text
