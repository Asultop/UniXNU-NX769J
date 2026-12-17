"""Patch GopFramebuffer direct scanout for the NX769J SM8650 single VIG path.

The pinned upstream driver targets DPU 9.2. NX769J uses the SM8650 DPU 10
layout documented by drivers/Unixnu-sm8650-common/kits/Sm8650Platform/Sm8650Mdss.h.
Keep this transformation pure so host tests can prove the exact source edit.

It also selects encoded RGhA for iPadOS 27. Reference hardware records show
WindowServer writes encoded values; the old linear default creates a grey/white
cast. The boot-arg remains an explicit override.
"""
from __future__ import annotations

OLD_CONSTANTS = (
    "static constexpr uint32_t kVig[2]={0x4000,0x6000},kCtlFlush=0x15018,"
    "kBootIova=0xb8000000U,kBootStride=0x2fa0;"
)
NEW_CONSTANTS = (
    "static constexpr uint32_t kVig[2]={0x5000,0x7000},kCtlFlush=0x16018,"
    "kBootIova=0xe3940000U,kBootStride=0x1170;"
)
OLD_FLIP = """    void flip(uint32_t iova,uint32_t stride) {
        shownStride=stride;
        for(uint32_t vig:kVig){mdp[(vig+0x14)/4]=iova;mdp[(vig+0x24)/4]=stride&0xffff;}
        __asm__ volatile("dsb sy" ::: "memory");
        mdp[kCtlFlush/4]=0x3;
        __asm__ volatile("dsb sy" ::: "memory");
    }"""
NEW_FLIP = """    void flip(uint32_t iova,uint32_t stride) {
        shownStride=stride;
        // NX769J is one full-width VIG. Never program the unused second pipe.
        mdp[(kVig[0]+0x14)/4]=iova;
        mdp[(kVig[0]+0x24)/4]=stride&0xffff;
        __asm__ volatile("dsb sy" ::: "memory");
        mdp[kCtlFlush/4]=1u;
        __asm__ volatile("dsb sy" ::: "memory");
    }"""
OLD_START = 'unsigned mode=0;PE_parse_boot_argn("dpu-scanout",&mode,sizeof(mode));'
NEW_START = 'unsigned mode=2;PE_parse_boot_argn("dpu-scanout",&mode,sizeof(mode));'
OLD_HALF_MODE = 'unsigned mode=1;PE_parse_boot_argn("fb-half",&mode,sizeof(mode));'
NEW_HALF_MODE = 'unsigned mode=2;PE_parse_boot_argn("fb-half",&mode,sizeof(mode));'


def _replace_once(text: str, old: str, new: str, label: str) -> str:
    count = text.count(old)
    if count != 1:
        raise ValueError(f"NX769J direct scanout {label}: expected one anchor, found {count}")
    return text.replace(old, new)


def patch(text: str) -> str:
    text = _replace_once(text, OLD_CONSTANTS, NEW_CONSTANTS, "constants")
    text = _replace_once(text, OLD_FLIP, NEW_FLIP, "flip")
    text = _replace_once(text, OLD_START, NEW_START, "default mode")
    if text.count(OLD_HALF_MODE) != 2:
        raise ValueError("NX769J display color: expected two RGhA mode anchors")
    text = text.replace(OLD_HALF_MODE, NEW_HALF_MODE)
    if "for(uint32_t vig:kVig){mdp[(vig+0x14)/4]=iova" in text:
        raise ValueError("NX769J direct scanout still programs two pipes")
    return text
