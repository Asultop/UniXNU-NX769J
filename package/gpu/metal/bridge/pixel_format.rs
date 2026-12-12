//! Pixel formats the rotation worker names, and what each becomes on Vulkan.
//!
//! Four of the twelve are extended range: Metal has 10-bit XR, Vulkan has no such format, so the
//! nearest pack is UNORM and the range has to be undone in the shader. Keeping that as a method
//! rather than a comment means a caller that forgets it fails a test instead of shipping a tint.

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum PixelFormat {
    Rgba8Unorm,
    Rgba8UnormSrgb,
    Bgra8Unorm,
    Bgra8UnormSrgb,
    Rgb10a2Unorm,
    Bgr10a2Unorm,
    Bgr10Xr,
    Bgr10XrSrgb,
    Bgra10Xr,
    Bgra10XrSrgb,
    Rgba16Unorm,
    Rgba16Float,
}

impl PixelFormat {
    pub const ALL: [PixelFormat; 12] = [
        PixelFormat::Rgba8Unorm,
        PixelFormat::Rgba8UnormSrgb,
        PixelFormat::Bgra8Unorm,
        PixelFormat::Bgra8UnormSrgb,
        PixelFormat::Rgb10a2Unorm,
        PixelFormat::Bgr10a2Unorm,
        PixelFormat::Bgr10Xr,
        PixelFormat::Bgr10XrSrgb,
        PixelFormat::Bgra10Xr,
        PixelFormat::Bgra10XrSrgb,
        PixelFormat::Rgba16Unorm,
        PixelFormat::Rgba16Float,
    ];

    /// Bytes per pixel, which decides row pitch and therefore the blit extent.
    pub fn bytes_per_pixel(self) -> u32 {
        match self {
            PixelFormat::Rgba16Unorm | PixelFormat::Rgba16Float => 8,
            _ => 4,
        }
    }

    /// The Metal name, so a diagnostic can be read next to the worker source.
    pub fn metal_name(self) -> &'static str {
        match self {
            PixelFormat::Rgba8Unorm => "RGBA8Unorm",
            PixelFormat::Rgba8UnormSrgb => "RGBA8UnormSRGB",
            PixelFormat::Bgra8Unorm => "BGRA8Unorm",
            PixelFormat::Bgra8UnormSrgb => "BGRA8UnormSRGB",
            PixelFormat::Rgb10a2Unorm => "RGB10A2Unorm",
            PixelFormat::Bgr10a2Unorm => "BGR10A2Unorm",
            PixelFormat::Bgr10Xr => "BGR10XR",
            PixelFormat::Bgr10XrSrgb => "BGR10XRSRGB",
            PixelFormat::Bgra10Xr => "BGRA10XR",
            PixelFormat::Bgra10XrSrgb => "BGRA10XRSRGB",
            PixelFormat::Rgba16Unorm => "RGBA16Unorm",
            PixelFormat::Rgba16Float => "RGBA16Float",
        }
    }

    /// The Vulkan format name. No dependency on ash here: the caller does the mapping.
    pub fn vk_format(self) -> &'static str {
        match self {
            PixelFormat::Rgba8Unorm => "VK_FORMAT_R8G8B8A8_UNORM",
            PixelFormat::Rgba8UnormSrgb => "VK_FORMAT_R8G8B8A8_SRGB",
            PixelFormat::Bgra8Unorm => "VK_FORMAT_B8G8R8A8_UNORM",
            PixelFormat::Bgra8UnormSrgb => "VK_FORMAT_B8G8R8A8_SRGB",
            PixelFormat::Rgb10a2Unorm | PixelFormat::Bgra10Xr | PixelFormat::Bgra10XrSrgb => {
                "VK_FORMAT_A2B10G10R10_UNORM_PACK32"
            }
            PixelFormat::Bgr10a2Unorm | PixelFormat::Bgr10Xr | PixelFormat::Bgr10XrSrgb => {
                "VK_FORMAT_A2R10G10B10_UNORM_PACK32"
            }
            PixelFormat::Rgba16Unorm => "VK_FORMAT_R16G16B16A16_UNORM",
            PixelFormat::Rgba16Float => "VK_FORMAT_R16G16B16A16_SFLOAT",
        }
    }

    /// True when the Vulkan format is not the Metal format and the shader must correct it.
    pub fn needs_shader_range(self) -> bool {
        matches!(
            self,
            PixelFormat::Bgr10Xr
                | PixelFormat::Bgr10XrSrgb
                | PixelFormat::Bgra10Xr
                | PixelFormat::Bgra10XrSrgb
        )
    }

    /// True when the format applies the sRGB transfer function itself.
    pub fn is_srgb(self) -> bool {
        matches!(
            self,
            PixelFormat::Rgba8UnormSrgb
                | PixelFormat::Bgra8UnormSrgb
                | PixelFormat::Bgr10XrSrgb
                | PixelFormat::Bgra10XrSrgb
        )
    }
}

#[cfg(test)]
mod tests {
    use super::PixelFormat;

    #[test]
    fn every_format_has_a_vulkan_name_and_a_width() {
        for format in PixelFormat::ALL {
            assert!(format.vk_format().starts_with("VK_FORMAT_"), "{:?}", format);
            assert!(matches!(format.bytes_per_pixel(), 4 | 8), "{:?}", format);
        }
    }

    #[test]
    fn the_extended_range_four_ask_for_a_shader_correction() {
        let flagged: Vec<&str> = PixelFormat::ALL
            .iter()
            .filter(|format| format.needs_shader_range())
            .map(|format| format.metal_name())
            .collect();
        assert_eq!(flagged, ["BGR10XR", "BGR10XRSRGB", "BGRA10XR", "BGRA10XRSRGB"]);
    }

    #[test]
    fn sixteen_bit_formats_are_eight_bytes() {
        for format in [PixelFormat::Rgba16Unorm, PixelFormat::Rgba16Float] {
            assert_eq!(format.bytes_per_pixel(), 8, "{:?}", format);
        }
    }

    #[test]
    fn srgb_is_reported_for_the_four_formats_that_carry_it() {
        assert!(PixelFormat::Rgba8UnormSrgb.is_srgb());
        assert!(PixelFormat::Bgra8UnormSrgb.is_srgb());
        assert!(PixelFormat::Bgr10XrSrgb.is_srgb());
        assert!(PixelFormat::Bgra10XrSrgb.is_srgb());
        assert!(!PixelFormat::Rgba8Unorm.is_srgb());
        assert!(!PixelFormat::Bgr10Xr.is_srgb());
    }

    #[test]
    fn names_are_unique() {
        let mut names: Vec<&str> = PixelFormat::ALL.iter().map(|f| f.metal_name()).collect();
        names.sort_unstable();
        let count = names.len();
        names.dedup();
        assert_eq!(names.len(), count);
    }
}
