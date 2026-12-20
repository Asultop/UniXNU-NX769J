#!/bin/bash
# R48 only. Reuse the R47 arm64e bridge and frontend and build a separate unsigned
# plugin. Supply a fresh OUT directory. The input build is never overwritten.
set -euo pipefail
if [[ $# != 2 ]]; then
    echo "usage: bash build-nx769j-m2v-bench.sh R47_BUILD OUT" >&2
    exit 2
fi
src=$(cd "$1" && pwd)
root=$(cd "$(dirname "$0")/.." && pwd)
archive=target/arm64e-apple-ios-pauth/release/libnative_metal_bridge.a
mkdir "$2"
cd "$2"
mkdir build
cp "$src/build/g1-RedwoodMetalPlugin.mm" "$src/build/NativeBridgeMetalFrontend.o" build/
cp "$src/$archive" build/
cp "$root/patches/m2v-frontend/nx769j-fps.inc" build/
cp -R "$src/AdrenoMetal-a4f768f6" .
shasum -a 256 build/* >inputs.sha256
python3 - <<'PY'
from pathlib import Path
import hashlib
p = Path("build/g1-RedwoodMetalPlugin.mm")
text = p.read_text()
if hashlib.sha256(text.encode()).hexdigest() != "f0879bce057cae0925659acb852fea2061e171ded36d5b52ce5c2ad99aa0e582":
    raise SystemExit("expected the R47 plugin source")
text = text.replace("#include <unistd.h>", "#include <unistd.h>\n#include <time.h>")
text = text.replace("static const char *bootArgsString()", '#include "nx769j-fps.inc"\n\nstatic const char *bootArgsString()')
text = text.replace("    gDeviceObj = device;", "    gDeviceObj = device;\n    nxbench::schedule((id<MTLDevice>)device, execPath);")
p.write_bytes(text.encode())
PY
compiler=(xcrun --sdk iphoneos clang++ -target arm64e-apple-ios26.0 -isysroot "$(xcrun --sdk iphoneos --show-sdk-path)")
"${compiler[@]}" -O2 -std=c++17 -fobjc-arc -Wno-deprecated-declarations -IAdrenoMetal-a4f768f6 \
    -c build/g1-RedwoodMetalPlugin.mm -o build/NativeAdrenoMetalPlugin.o
"${compiler[@]}" -bundle build/NativeAdrenoMetalPlugin.o build/NativeBridgeMetalFrontend.o \
    build/libnative_metal_bridge.a -Wl,-dead_strip \
    '-Wl,-exported_symbol,_OBJC_CLASS_$_NativeAdrenoMetalDevice' \
    '-Wl,-exported_symbol,_OBJC_METACLASS_$_NativeAdrenoMetalDevice' \
    -lobjc -lz -framework Foundation -framework Metal -framework IOSurface \
    -framework CoreFoundation -o NativeAdrenoMetal
xcrun strip -x NativeAdrenoMetal
xcrun otool -hv NativeAdrenoMetal | grep -E 'ARM64 +E +USR00 +BUNDLE.*NOUNDEFS'
xcrun nm -gU NativeAdrenoMetal | grep -F '_OBJC_CLASS_$_NativeAdrenoMetalDevice'
strings NativeAdrenoMetal | grep -F 'NX769J M2VBENCH event=result'
shasum -a 256 NativeAdrenoMetal
