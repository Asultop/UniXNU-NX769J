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

/// Decoded libraries, keyed by their bytes, so a second rotation does not decode again.
///
/// The library type is a parameter because it belongs to the driver: this module knows keys and
/// counts, and nothing about what a library is.
pub struct LoadCache<L> {
    decoded: HashMap<u64, L>,
    builds: usize,
    hits: usize,
}

impl<L> Default for LoadCache<L> {
    fn default() -> Self {
        LoadCache::new()
    }
}

impl<L> LoadCache<L> {
    pub fn new() -> LoadCache<L> {
        LoadCache { decoded: HashMap::new(), builds: 0, hits: 0 }
    }

    /// The library for these bytes, building it once. A failed build is not remembered.
    pub fn open<E, F>(&mut self, bytes: &[u8], build: F) -> Result<&L, E>
    where
        F: FnOnce(&[u8]) -> Result<L, E>,
    {
        let key = cache_key(bytes);
        if self.decoded.contains_key(&key) {
            self.hits += 1;
        } else {
            let library = build(bytes)?;
            self.decoded.insert(key, library);
            self.builds += 1;
        }
        Ok(self.decoded.get(&key).expect("inserted above"))
    }

    /// How many times a library was actually built.
    pub fn builds(&self) -> usize {
        self.builds
    }

    /// How many times a request was answered from the cache.
    pub fn hits(&self) -> usize {
        self.hits
    }
}

#[cfg(test)]
mod tests {
    use super::{cache_key, classify, Container, LoadCache};

    fn build_counter() {
    }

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
        assert_eq!(classify(b"; SPDX\n"), Container::LlvmText);
        assert_eq!(classify(b"target datalayout\n"), Container::LlvmText);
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
    fn the_same_bytes_are_decoded_once() {
        let mut cache: LoadCache<&'static str> = LoadCache::new();
        let first = cache.open(b"MTLB\x00", |_| Ok::<_, ()>("library"));
        assert_eq!(*first.unwrap(), "library");
        let second = cache.open(b"MTLB\x00", |_| Ok::<_, ()>("rebuilt"));
        assert_eq!(*second.unwrap(), "library", "the cache answered, not the closure");
        assert_eq!(cache.builds(), 1);
        assert_eq!(cache.hits(), 1);
    }

    #[test]
    fn different_bytes_are_built_separately() {
        let mut cache: LoadCache<u32> = LoadCache::new();
        cache.open(b"MTLB a", |_| Ok::<_, ()>(1)).unwrap();
        cache.open(b"MTLB b", |_| Ok::<_, ()>(2)).unwrap();
        assert_eq!(cache.builds(), 2);
        assert_eq!(cache.hits(), 0);
    }

    #[test]
    fn a_failed_build_is_not_remembered() {
        let mut cache: LoadCache<u32> = LoadCache::new();
        let failed: Result<&u32, &str> = cache.open(b"MTLB bad", |_| Err("no driver"));
        assert!(failed.is_err());
        assert_eq!(cache.builds(), 0, "a failed build must not count as built");
        cache.open(b"MTLB bad", |_| Ok::<_, &str>(7)).unwrap();
        assert_eq!(cache.builds(), 1);
    }
}
