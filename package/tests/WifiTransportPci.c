// SPDX-License-Identifier: BSD-2-Clause-Patent
// Optional integration fixture linked with the Ath12kWifi PCI shim.
#include "lx_pci.h"
#include "nw_board.h"

int nx_wifi_test_vectors(const struct nw_board *board, uint32_t target, uint32_t first) {
    struct pci_dev dev = {0};
    nw_board = board;
    u32 control;
    if (board->cfg_read(board->msi_cap, 4, &control)) return 0;
    if (pci_alloc_irq_vectors(&dev, 32, 32, PCI_IRQ_MSI) != 32)
        return dev.msi_enabled || dev.nvec ? -1 : 0;
    if (!dev.msi_enabled) return 0;
    for (unsigned i = 0; i < 32; ++i) {
        int irq = pci_irq_vector(&dev, i);
        struct msi_desc *entry = irq_get_msi_desc(irq);
        if (irq != board->irq_base + (int)i || !entry || entry->msg.address_lo != target ||
            entry->msg.address_hi || entry->msg.data != first + i ||
            entry->pci.msi_attrib.is_64 != ((control >> 23) & 1)) return 0;
    }
    pci_free_irq_vectors(&dev);
    nw_board = NULL;
    return !dev.msi_enabled && !dev.nvec;
}
