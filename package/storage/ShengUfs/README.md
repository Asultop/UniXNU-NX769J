# ShengUfs table cache

`VerifiedTableCache.h`, its test and the license come from
[ShengUfs c0da442](https://github.com/UniXNU/ShengUfs/tree/c0da442d4ff7fe8c10075dc9b9f802ec8eaf99f9).
Only the independent table cache is backported. The selected controller, DMA
layout, SMMU takeover and command policy still use the locked transport.
