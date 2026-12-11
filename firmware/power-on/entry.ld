ENTRY(_start)
SECTIONS {
  . = 0xaa801000;
  .text : { *(.text.entry) *(.text*) }
  .rodata : { *(.rodata*) }
  .data : { *(.data*) }
  ASSERT(SIZEOF(.data) == 0, "entry must be immutable")
  .bss : { *(.bss*) }
  ASSERT(SIZEOF(.bss) == 0, "entry must be stateless")
  ASSERT(. <= 0xaa810000, "entry overlaps its stack")
  /DISCARD/ : { *(.eh_frame*) *(.note*) *(.comment*) *(.llvm_addrsig*) }
}
