/* Exercise the handset's unmatched USB stream and an inactive console-only map. */
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include "ArmSmmu4KContext.h"
#include "Dwc3.h"
#include "QcomUsbQualify.h"

/* The owner read these registers on the handset. The valid slot index and
 * unrelated SID are synthetic because the panel reports aggregate counts. */
#define HANDSET_ID0 0x4c017e6bu
#define HANDSET_ID2 0x5111u

struct capture {
    uint32_t id1, cr0;
    unsigned extended;
    uint32_t sid;
};

static int read_register(void *cookie, QUSB_U64 address, QUSB_U32 *value)
{
    const struct capture *boot = cookie;
    unsigned extended = boot->extended;
    unsigned offset = (unsigned)(address - QUSB_SMMU_BASE);
    unsigned slots = HANDSET_ID0 & 255;
    switch (offset) {
    case 0: *value = boot->cr0 | (extended << 3); return 1;
    case 0x20: *value = HANDSET_ID0 | (extended << 8); return 1;
    case 0x24: *value = boot->id1; return 1;
    case 0x28: *value = HANDSET_ID2; return 1;
    case 0x3c: *value = 0; return 1;
    }
    if (offset >= 0x800 && offset < 0x800 + 4 * slots) {
        *value = offset == 0x800 ? (extended ? 0u : 1u << 31) | boot->sid : 0;
        return 1;
    }
    if (offset >= 0xc00 && offset < 0xc00 + 4 * slots) {
        *value = offset == 0xc00 && extended ? 1u << 10 : 0;
        return 1;
    }
    return 0;
}

int main(void)
{
    struct capture boots[] = {
        {0x60000047, 0x240406, 0, 0x41},  /* Revision 5 */
        {0x00000047, 0x200406, 0, 0x41},  /* Revision 6 */
        {0x60000047, 0x200406, 0, 0x41},  /* Revision 8 */
        {0x60000047, 0x240406, 1, 0x41},  /* Synthetic extended stream IDs */
    };
    for (unsigned i = 0; i < sizeof(boots) / sizeof(boots[0]); ++i) {
        QUSB_SMMU_STATE state;
        assert(QcomUsbQualifyIdentityDma(read_register, &boots[i], &state) == QusbNoExplicitStream);
        assert(state.id1 == boots[i].id1 && state.scr0 == (boots[i].cr0 | (boots[i].extended << 3)));
        assert(state.match_count == 0 && state.valid_count == 1 && state.stream_count == 107);
    }
    /* An exact translated entry must never qualify the physical-address path. */
    struct capture attached = {0x60000047, 0x200406, 0, QUSB_STREAM_ID};
    QUSB_SMMU_STATE translated;
    assert(QcomUsbQualifyIdentityDma(read_register, &attached, &translated) == QusbStreamTranslated);
    assert(translated.match_count == 1 && translated.valid_count == 1 && translated.stream_mask == 0);
    /* The IOVA comes from the firmware DT. Both physical addresses are fixtures. */
    const ArmSmmu4KConfig config = {32, 36, 0x18000000, DWC3_DMA_BYTES / 4096};
    const ArmSmmu4KRange arena = {0x90000000, 0x20000000, DWC3_DMA_BYTES,
                                   ArmSmmu4KRead | ArmSmmu4KWrite, 1, 3};
    static uint64_t tables[3][512];
    ArmSmmu4KResult result;
    assert(ArmSmmu4KBuild(&config, &arena, 1, tables[0], 3, &result) == ArmSmmu4KSuccess);
    assert(result.start_level == 1 && result.table_pages == 3 && result.leaf_pages == 8);
    for (unsigned i = 0; i < 512; ++i) {
        assert(tables[0][i] == (i == (arena.iova >> 30) ? (config.table_physical + 4096) | 3 : 0));
        assert(tables[1][i] == (i == ((arena.iova >> 21) & 511) ? (config.table_physical + 8192) | 3 : 0));
        if (i < result.leaf_pages) {
            assert((tables[2][i] & 3) == 3);
            assert((tables[2][i] & UINT64_C(0xfffffffff000)) == arena.physical + i * 4096u);
            assert((tables[2][i] >> 53 & 3) == 3);
        } else {
            assert(tables[2][i] == 0);
        }
    }
    /* ASID 1 is an input to an offline encode. The test never grants a bank. */
    const ArmSmmu4KContextConfig ctx = {.lower = &config, .lower_tables = &result,
        .id0 = HANDSET_ID0, .id2 = HANDSET_ID2, .asid = 1};
    ArmSmmu4KContextImage image;
    assert(ArmSmmu4KEncodeContext(&ctx, &image) == ArmSmmu4KSuccess);
    puts("PASS: revisions 5, 6 and 8 at 0x409, translated stream refused by identity path, eight non-executable pages");
    return 0;
}
