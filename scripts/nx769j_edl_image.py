"""Validate ARM64 instructions needed by the NX769J panic recovery payload."""
import struct


def check_edl_text(image):
    if image[:4] != bytes.fromhex('cffaedfe'):
        raise ValueError('Expected a little-endian 64-bit Mach-O')
    # LC_SEGMENT_64 section offsets are file-relative for objects and kernels.
    at = 32
    for _ in range(struct.unpack_from('<I', image, 16)[0]):
        cmd, size = struct.unpack_from('<II', image, at)
        if size < 8 or at + size > len(image):
            raise ValueError('Invalid Mach-O load command')
        if cmd == 0x19:
            count, = struct.unpack_from('<I', image, at + 64)
            if 72 + 80 * count > size:
                raise ValueError('Invalid Mach-O section table')
            for sec in range(at + 72, at + 72 + 80 * count, 80):
                name, segment, _, length, offset = struct.unpack_from('<16s16sQQI', image, sec)
                if name.rstrip(b'\0') != b'__text' or segment.rstrip(b'\0') not in (b'__TEXT', b'__TEXT_EXEC'):
                    continue
                if offset + length > len(image) or length % 4:
                    raise ValueError('Invalid ARM64 text section')
                text = image[offset:offset + length]
                # DSB SY, SMC #0, ISB, and ISB followed by MRS Xt,CNTVCT_EL0.
                smc = struct.pack('<III', 0xd5033f9f, 0xd4000003, 0xd5033fdf)
                smc_at = text.find(smc)
                if smc_at < 0 or smc_at % 4:
                    continue
                isb = smc[-4:]
                cursor = text.find(isb)
                while cursor >= 0:
                    if cursor % 4 == 0 and cursor + 8 <= length:
                        insn, = struct.unpack_from('<I', text, cursor + 4)
                        if insn & ~31 == 0xd53be040:
                            return
                    cursor = text.find(isb, cursor + 4)
        at += size
    raise ValueError('Missing NX769J SMC or CNTVCT instruction sequence in executable text')
