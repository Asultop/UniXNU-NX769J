/* SPDX-License-Identifier: MIT */
ENTRY(_start)
SECTIONS {
    . = 0;
    .text : { KEEP(*(.text.entry)) *(.text .text.*) }
    .rodata : { *(.rodata .rodata.*) }
    .data : { *(.data .data.*) }
    .bss (NOLOAD) : { *(.bss .bss.* COMMON) }
    . = ALIGN(4096);
    . += 0x6000;
    stack_top = .;
    ASSERT(stack_top <= 47 * 4096, "observer and stack exceed allocation")
    ASSERT(SIZEOF(.rela.dyn) == 0, "observer requires dynamic relocation")
    /DISCARD/ : { *(.comment .note.* .eh_frame* .gnu.hash .dynstr .dynsym .hash .dynamic) }
}
