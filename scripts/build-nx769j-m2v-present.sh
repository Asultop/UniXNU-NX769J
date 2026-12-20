#!/bin/bash
# Relink the R47 Metal2Vulkan frontend with the NX769J staging handoff.
# Provide the GopFramebuffer directory matching the kernel wire ABI. Output is
# an unsigned bundle executable. The input build is never modified.
# R52 rebuilds the Metal frontend for the compositor scheduler. R51 and R52 use
# the kernel's timing input on 0x7001. Select NX769J_PRESENT_VERSION=51 for
# the earlier scheduler, 49 for no timing or 50 for microsecond fields.
set -euo pipefail
version=${NX769J_PRESENT_VERSION:-52}
case "$version" in 49|50|51|52) ;; *) echo "unsupported presenter $version" >&2; exit 2 ;; esac
if [[ $# != 3 ]]; then
    echo "usage: bash build-nx769j-m2v-present.sh R47_BUILD GOP_FRAMEBUFFER_DIR OUT" >&2
    exit 2
fi
src=$(cd "$1" && pwd)
gop=$(cd "$2" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
archive=target/arm64e-apple-ios-pauth/release/libnative_metal_bridge.a
mkdir "$3"
cd "$3"
mkdir build GopFramebuffer
cp "$src/build/g1-RedwoodMetalPlugin.mm" build/
cp "$src/$archive" build/
cp "$root/patches/m2v-frontend/nx769j-present.inc" "$root/patches/m2v-frontend/nx769j-present-probe.inc" build/
cp "$gop/NativeGOPWire.h" "$gop/NativeHalfCodes.h" GopFramebuffer/
cp -R "$src/AdrenoMetal-a4f768f6" .
if [[ $version == 52 ]]; then
    cp "$root/patches/m2v-frontend/nx769j-present-scheduler.patch" build/
    git -C AdrenoMetal-a4f768f6 apply "$PWD/build/nx769j-present-scheduler.patch"
else
    cp "$src/build/NativeBridgeMetalFrontend.o" build/
fi
shasum -a 256 build/* GopFramebuffer/* AdrenoMetal-a4f768f6/GpuScanoutPresenter.h >inputs.sha256
python3 - "$version" <<'PY'
from pathlib import Path
import hashlib
import sys
version = int(sys.argv[1])
p = Path("build/g1-RedwoodMetalPlugin.mm")
text = p.read_text()
if hashlib.sha256(text.encode()).hexdigest() != "f0879bce057cae0925659acb852fea2061e171ded36d5b52ce5c2ad99aa0e582":
    raise SystemExit("expected the R47 plugin source")
text = text.replace("namespace redwood {", '#include "nx769j-present.inc"\n\nnamespace redwood {', 1)
text = text.replace("    gDeviceObj = device;", "    gDeviceObj = device;\n    nxpresent::start((id<MTLDevice>)device, execPath, port);")
p.write_bytes(text.encode())
p = Path("AdrenoMetal-a4f768f6/GpuScanoutPresenter.h")
text = p.read_text()
if text.count("\nprivate:\n") != 1:
    raise SystemExit("unexpected AdrenoMetal presenter")
# Measure the two endpoints inside the real conversion and both BGRA paths.
# The separate warm-up kernel never contributes a timestamp.
commit = "[commands commit];"
wait = "[commands waitUntilCompleted];"
if text.count(commit) != 3 or text.count(wait) != 3:
    raise SystemExit("unexpected presenter submission sites")
if version >= 50:
    text = text.replace(commit, "beforeCommitUs = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) / 1000; " + commit)
    after = " afterWaitUs = clock_gettime_nsec_np(CLOCK_UPTIME_RAW) / 1000;"
    if version >= 51:
        after += " captureGpuTime(commands);"
    text = text.replace(wait, wait + after)
p.write_bytes(text.replace("\nprivate:\n", '\n#include "nx769j-present-probe.inc"\nprivate:\n').encode())
PY
compiler=(xcrun --sdk iphoneos clang++ -target arm64e-apple-ios26.0 -isysroot "$(xcrun --sdk iphoneos --show-sdk-path)")
if [[ $version == 52 ]]; then
    "${compiler[@]}" -O2 -std=c++17 -fobjc-arc -Wno-deprecated-declarations -IAdrenoMetal-a4f768f6 \
        -c AdrenoMetal-a4f768f6/NativeBridgeMetalFrontend.mm -o build/NativeBridgeMetalFrontend.o
fi
"${compiler[@]}" -O2 -std=c++17 -fobjc-arc -Wno-deprecated-declarations -DNX769J_PRESENT_VERSION="$version" -IAdrenoMetal-a4f768f6 -Ibuild \
    -c build/g1-RedwoodMetalPlugin.mm -o build/NativeAdrenoMetalPlugin.o
"${compiler[@]}" -bundle build/NativeAdrenoMetalPlugin.o build/NativeBridgeMetalFrontend.o \
    build/libnative_metal_bridge.a -Wl,-dead_strip \
    -Wl,-u,_nmb_scanout_convert_air -Wl,-u,_native_bridge_metal_library_with_air \
    '-Wl,-exported_symbol,_OBJC_CLASS_$_NativeAdrenoMetalDevice' \
    '-Wl,-exported_symbol,_OBJC_METACLASS_$_NativeAdrenoMetalDevice' \
    -lobjc -lz -framework Foundation -framework Metal -framework IOSurface \
    -framework CoreFoundation -o NativeAdrenoMetal
xcrun nm NativeAdrenoMetal > symbols.txt
grep -E ' [Tt] _nmb_scanout_convert_air$' symbols.txt
grep -E ' [Tt] _native_bridge_metal_library_with_air$' symbols.txt
xcrun strip -x NativeAdrenoMetal
xcrun otool -hv NativeAdrenoMetal | grep -E 'ARM64 +E +USR00 +BUNDLE.*NOUNDEFS'
xcrun nm -gU NativeAdrenoMetal | grep -F '_OBJC_CLASS_$_NativeAdrenoMetalDevice'
strings NativeAdrenoMetal | grep -F 'NX769J M2VPRESENT ready'
if [[ $version == 52 ]]; then
    strings NativeAdrenoMetal | grep -F 'NX769J M2V scheduler inline='
fi
if [[ $version == 51 || $version == 52 ]]; then
    strings NativeAdrenoMetal | grep -F 'pre_10us=%u commit_wait_10us=%u'
elif [[ $version == 50 ]]; then
    strings NativeAdrenoMetal | grep -F 'pre_us=%u commit_wait_us=%u'
fi
shasum -a 256 NativeAdrenoMetal
