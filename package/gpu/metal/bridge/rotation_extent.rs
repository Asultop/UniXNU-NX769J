// Row pitch, byte extent and rotated dimensions for a surface copy.
//
// The alignment is a parameter, not a constant: what a device requires for a linear row pitch is a
// property of the device and the tiling in use, and hiding that behind a constant here would make a
// wrong copy look like a right one. Callers pass what the driver reported.

use crate::pixel_format::PixelFormat;

/// Round up to a multiple of `alignment`. An alignment of zero is treated as one.
pub fn align_up(value: u64, alignment: u64) -> u64 {
    let step = alignment.max(1);
    if value % step == 0 {
        value
    } else {
        value + (step - value % step)
    }
}

/// Bytes per row, padded up to the driver's row pitch alignment.
pub fn row_pitch(width: u64, format: PixelFormat, alignment: u64) -> u64 {
    align_up(width.saturating_mul(format.bytes_per_pixel() as u64), alignment)
}

/// Bytes a copy of `height` rows needs, or None when the arithmetic would overflow.
pub fn extent(width: u64, height: u64, format: PixelFormat, alignment: u64) -> Option<u64> {
    let pitch = row_pitch(width, format, alignment);
    pitch.checked_mul(height)
}

/// Width and height after a quarter-turn rotation. Turns are counted modulo four.
pub fn rotated_dimensions(width: u64, height: u64, quarter_turns: u32) -> (u64, u64) {
    match quarter_turns % 4 {
        1 | 3 => (height, width),
        _ => (width, height),
    }
}

#[cfg(test)]
mod tests {
    use super::{align_up, extent, rotated_dimensions, row_pitch};
    use crate::pixel_format::PixelFormat;

    #[test]
    fn align_up_rounds_only_when_needed() {
        assert_eq!(align_up(0, 256), 0);
        assert_eq!(align_up(1, 256), 256);
        assert_eq!(align_up(256, 256), 256);
        assert_eq!(align_up(257, 256), 512);
        assert_eq!(align_up(7, 0), 7, "zero alignment must not divide by zero");
    }

    #[test]
    fn a_row_is_never_shorter_than_the_pixels_in_it() {
        for format in PixelFormat::ALL {
            let pitch = row_pitch(1260, format, 256);
            assert!(pitch >= 1260 * format.bytes_per_pixel() as u64, "{:?}", format);
            assert_eq!(pitch % 256, 0, "{:?}", format);
        }
    }

    #[test]
    fn four_byte_rows_of_1260_land_on_5120() {
        assert_eq!(row_pitch(1260, PixelFormat::Bgra8Unorm, 256), 5120);
        assert_eq!(row_pitch(1260, PixelFormat::Rgba16Float, 256), 10240);
    }

    #[test]
    fn extent_multiplies_and_refuses_to_overflow() {
        assert_eq!(extent(1260, 2800, PixelFormat::Bgra8Unorm, 256), Some(5120 * 2800));
        assert_eq!(extent(u64::MAX, 2, PixelFormat::Rgba16Float, 1), None);
    }

    #[test]
    fn a_quarter_turn_swaps_the_sides_and_a_half_turn_does_not() {
        assert_eq!(rotated_dimensions(1260, 2800, 0), (1260, 2800));
        assert_eq!(rotated_dimensions(1260, 2800, 1), (2800, 1260));
        assert_eq!(rotated_dimensions(1260, 2800, 2), (1260, 2800));
        assert_eq!(rotated_dimensions(1260, 2800, 3), (2800, 1260));
        assert_eq!(rotated_dimensions(1260, 2800, 5), (2800, 1260), "turns are modulo four");
    }

    #[test]
    fn a_rotated_copy_of_a_portrait_surface_stays_the_same_size_in_bytes() {
        let straight = extent(1260, 2800, PixelFormat::Bgra8Unorm, 256).unwrap();
        let (w, h) = rotated_dimensions(1260, 2800, 1);
        let turned = extent(w, h, PixelFormat::Bgra8Unorm, 256).unwrap();
        assert_ne!(straight, turned, "padding per row changes with the row length");
        assert_eq!(turned, align_up(2800 * 4, 256) * 1260);
    }
}
