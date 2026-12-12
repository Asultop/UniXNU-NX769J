// Reader for the container a shader arrives in, and a key so the same bytes are parsed once.
//
// from_air takes bytes, and bytes that are not a container fail the same way a driver error does:
// an opaque message after a long stall. Naming the container first turns that into one line, and
// the digest means the second rotation of a surface reuses the library instead of decoding it again.

use std::collections::HashMap;

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub enum Container {
    MetalLib,
    Bitcode,
    LlvmText,
    Empty,
    Unknown,
}

/// What the bytes look like. A text module is accepted because a build may ship the source.
pub fn classify(bytes: &[u8]) -> Container {
    if bytes.is_empty() {
        return Container::Empty;
    }
    if bytes.starts_with(b"MTLB") {
        return Container::MetalLib;
    }
    if bytes.starts_with(&[0x42, 0x43, 0xC0, 0xDE]) {
        return Container::Bitcode;
    }
    let head = &bytes[..bytes.len().min(64)];
    if head.starts_with(b";") || head.starts_with(b"target datalayout") || head.starts_with(b"target triple") {
        return Container::LlvmText;
    }
    Container::Unknown
}

/// A stable key for the bytes: FNV-1a, because a digest library is not worth a dependency here.
pub fn cache_key(bytes: &[u8]) -> u64 {
    let mut hash: u64 = 0xcbf2_9ce4_8422_2325;
    for byte in bytes {
        hash ^= *byte as u64;
        hash = hash.wrapping_mul(0x0000_0100_0000_01b3);
    }
    hash
}

/// Remembers which keys have been decoded, so the caller knows whether to parse.
#[derive(Default)]
pub struct LoadCache {
    decoded: HashMap<u64, u32>,
}

impl LoadCache {
    pub fn new() -> LoadCache {
        LoadCache { decoded: HashMap::new() }
    }

    /// Returns the key and whether this is the first time it was seen.
    pub fn observe(&mut self, bytes: &[u8]) -> (u64, bool) {
        let key = cache_key(bytes);
        let seen = self.decoded.entry(key).or_insert(0);
        *seen += 1;
        (key, *seen == 1)
    }

    pub fn hits(&self) -> usize {
        self.decoded.values().filter(|count| **count > 1).count()
    }
}

#[cfg(test)]
mod tests {
    use super::{cache_key, classify, Container, LoadCache};

    #[test]
    fn a_metallib_is_recognised() {
        assert_eq!(classify(b"MTLB\x01\x02"), Container::MetalLib);
    }

    #[test]
    fn bitcode_is_recognised_by_its_magic() {
        assert_eq!(classify(&[0x42, 0x43, 0xC0, 0xDE, 0x35, 0x14]), Container::Bitcode);
    }

    #[test]
    fn text_and_empty_are_told_apart() {
        assert_eq!(classify(b"; SPDX-License-Identifier: MIT\ntarget triple = \"x\""), Container::LlvmText);
        assert_eq!(classify(b"target datalayout = \"e\""), Container::LlvmText);
        assert_eq!(classify(b""), Container::Empty);
        assert_eq!(classify(b"\x7fELF"), Container::Unknown);
    }

    #[test]
    fn the_key_is_stable_and_separates_inputs() {
        let one = cache_key(b"MTLB one");
        assert_eq!(one, cache_key(b"MTLB one"));
        assert_ne!(one, cache_key(b"MTLB two"));
        assert_ne!(cache_key(b""), 0, "the empty input still has a key");
    }

    #[test]
    fn the_first_look_is_fresh_and_the_second_is_not() {
        let mut cache = LoadCache::new();
        let (first_key, first) = cache.observe(b"MTLB\x00");
        let (second_key, second) = cache.observe(b"MTLB\x00");
        assert_eq!(first_key, second_key);
        assert!(first);
        assert!(!second);
        assert_eq!(cache.hits(), 1);
    }

    #[test]
    fn two_shaders_are_two_entries() {
        let mut cache = LoadCache::new();
        cache.observe(b"MTLB a");
        cache.observe(b"MTLB b");
        assert_eq!(cache.hits(), 0, "neither key repeats");
    }
}
