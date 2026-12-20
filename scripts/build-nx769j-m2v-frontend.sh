#!/bin/bash
# Build the NX789J GPU35 frontend port on the NX769J NativeAdreno ABI. Outputs stay unsigned
# until the board packer adds Turnip, Info.plist, the client list and the trust cache.
#
# On a Linux host with llvm-as-18, use an empty output tree and the two codeload
# tarballs AdrenoMetal.tgz (a4f768f6) and metal2vulkan.tgz (87a869f7) from
# https://codeload.github.com/UniXNU/{repo}/tar.gz/{revision}.
#   bash scripts/build-nx769j-m2v-frontend.sh prepare OUT ARCHIVE_DIR [NX789J_DIR]
# Set NX769J_M2V_FRONTEND=g1 or gpu35-r46 to rebuild an earlier baseline.
# GPU35 uses the public G9 through G35 deltas with the board's argument encoder.
# The original private GPU28 Rust archive and the NX789J shader cache are not inputs.
# Transfer OUT/frontend.tgz and this script to the Mac with Xcode and Rust nightly
# (tested with 2026-12-20, rust-src installed). Use a new directory per build.
#   bash build-nx769j-m2v-frontend.sh build MAC_OUT OUT/frontend.tgz
#   bash build-nx769j-m2v-frontend.sh test MAC_OUT
set -euo pipefail

bridge_environment() {
    local variant
    variant=g1
    if [[ -f build/variant ]]; then variant=$(cat build/variant); fi
    case "$variant" in
        g1) export NMB_RUNTIME_ID=9044f2f340eea12fc03e60f600afb644 ;;
        gpu35-r46) export NMB_RUNTIME_ID=55f6a9528fb946b883d8f3e5f4a3d7bb ;;
        gpu35) export NMB_RUNTIME_ID=965a3b9438baa374d3ec06c3469ac2fa ;;
        *) echo "unknown frontend $variant" >&2; exit 2 ;;
    esac
    variant=${variant%-r46}
    export NMB_COMPONENT_ID=adrenometal-a4f768f6-pr79-pr84-nx769j-m2v-${variant/gpu/g}
    export NMB_FIXTURE_AIR="$PWD/build/runtime_examples.air"
    export NMB_FC_AIR="$PWD/build/kernel_function_constant_gate_fold.air"
    export NMB_SCANOUT_AIR="$PWD/build/scanout_convert.air"
    export NMB_YCBCR_AIR="$PWD/build/ycbcr_convert.air"
    export NMB_ROTATE_AIR="$PWD/build/rotate_surface.air"
}

case "${1-}" in
prepare)
    variant=${NX769J_M2V_FRONTEND:-gpu35}
    case "$variant" in
        g1|gpu35|gpu35-r46) ;;
        *) echo "unknown frontend $variant" >&2; exit 2 ;;
    esac
    root=$(cd "$(dirname "$0")/.." && pwd)
    ref=${4:-"$root/3rds/nx789j-hakios-ios26"}
    ref=$(cd "$ref/patches/gpu2" && pwd)
    board=$root/patches/m2v-frontend
    inputs=$(cd "$3" && pwd)
    mkdir "$2"
    cd "$2"
    mkdir build
    python3 - "$inputs" "$ref" <<'PY'
from pathlib import Path
from hashlib import sha256
import sys

inputs, ref = map(Path, sys.argv[1:])
for name, expected in {
    "AdrenoMetal.tgz": "dd5b40b96f31b63f677faaecb120283fd09d7265428840111be6f8b5d2a0ef82",
    "metal2vulkan.tgz": "58573b01a551c9e3e0da4f099a745b0c1549c221707efa33c177cf6531e3fcd0",
    "g1-RedwoodMetalPlugin.mm": "719a9a16d7daee6bfe7e2a9d020b2888076607f8f1216b80be94f06745ce0917",
    "arm64e-apple-ios-pauth.json": "48b434c0b2d3acb6cb2a557dbb03ab12f42d016993d7cdc4473791bd5a8b740e",
    "g1-adrenometal-nx789j.patch": "fc0651a9ec210de51280da79e772c712d1c8778a507cdc14d96a3c6b2ed0d3f9",
    "g1-metal2vulkan-nx789j.patch": "ee0c73ab62a672b7e3dd32743a576fd3ed1ae64106358b12e2dea4417c34e798",
}.items():
    archive = name.endswith(".tgz")
    data = (inputs / name).read_bytes() if archive else (ref / name).read_bytes().replace(b"\r\n", b"\n")
    if sha256(data).hexdigest() != expected:
        raise SystemExit(f"unexpected input hash for {name}")
    if not archive:
        (Path("build") / name).write_bytes(data)
PY
    tar -xzf "$inputs/AdrenoMetal.tgz"
    tar -xzf "$inputs/metal2vulkan.tgz"
    am=AdrenoMetal-a4f768f6
    mvk=metal2vulkan-87a869f7
    # G1 already folds 0096 into the runtime diff. Apply only 0001..0014 first.
    for patch in "$PWD/$am"/bridge/patches/00*.patch; do
        git -C "$mvk" apply --whitespace=nowarn "$patch"
    done
    git -C "$mvk" apply --whitespace=nowarn "$PWD/build/g1-metal2vulkan-nx789j.patch"
    git -C "$am" apply --whitespace=nowarn "$PWD/build/g1-adrenometal-nx789j.patch"
    git -C build apply "$board/nx769j-plugin.patch"
    if [[ $variant != g1 ]]; then
        python3 "$board/gpu35.py" "$ref"
        git apply "$board/nx769j-gpu35.patch"
        if [[ $variant == gpu35 ]]; then
            git apply "$board/nx769j-layouts.patch"
        fi
    fi
    echo "$variant" >build/variant
    cp "$board/Cargo.toml" "$board/Cargo.lock" build/
    fixtures=$mvk/crates/metal2vulkan-validation/fixtures/public
    for ir in "$am"/shaders/*.ll "$fixtures/examples/runtime_examples.ll" "$fixtures/kernel_function_constant_gate_fold.ll"; do
        sed 's/captures(none)/nocapture/g' "$ir" | llvm-as-18 -o "build/$(basename "$ir" .ll).air"
    done
    tar -czf frontend.tgz build "$am" "$mvk/Cargo.toml" "$mvk/crates"
    sha256sum frontend.tgz
    ;;
build)
    input=$(cd "$(dirname "$3")" && pwd)/$(basename "$3")
    mkdir "$2"
    cd "$2"
    tar -xzf "$input"
    export PATH="$HOME/.cargo/bin:$PATH" IPHONEOS_DEPLOYMENT_TARGET=26.0
    export SDKROOT="$(xcrun --sdk iphoneos --show-sdk-path)"
    export CC_arm64e_apple_ios_pauth="$(xcrun --sdk iphoneos -f clang)"
    export AR_arm64e_apple_ios_pauth="$(xcrun --sdk iphoneos -f ar)"
    export CFLAGS_arm64e_apple_ios_pauth="-target arm64e-apple-ios26.0 -isysroot $SDKROOT"
    export RUSTFLAGS="-Zpointer-authentication=+calls,+return-addresses,+auth-traps,+intrinsics -C codegen-units=16 -C debuginfo=0"
    export CARGO_PROFILE_RELEASE_OPT_LEVEL=s
    # Distinct shader cache namespaces. Original G1 archives predate build/variant.
    bridge_environment
    # New rustc requires consistent std support metadata. Drop the old descriptive
    # block and keep every target ABI field from the reference.
    python3 - <<'PY'
from pathlib import Path
import json
p = Path("build/arm64e-apple-ios-pauth.json")
target = json.loads(p.read_text())
target.pop("metadata", None)
p.write_text(json.dumps(target))
PY
    cargo build --locked --release -j "${JOBS:-5}" --manifest-path build/Cargo.toml \
        --target "$PWD/build/arm64e-apple-ios-pauth.json" -Zjson-target-spec \
        -Zbuild-std=std,panic_unwind --target-dir "$PWD/target" --lib
    compiler=(xcrun --sdk iphoneos clang++ -target arm64e-apple-ios26.0 -isysroot "$SDKROOT")
    for source in AdrenoMetal-a4f768f6/NativeBridgeMetalFrontend.mm build/g1-RedwoodMetalPlugin.mm; do
        "${compiler[@]}" -O2 -std=c++17 -fobjc-arc -Wno-deprecated-declarations \
            -IAdrenoMetal-a4f768f6 -c "$source" -o "build/$(basename "$source" .mm).o"
    done
    "${compiler[@]}" -bundle build/g1-RedwoodMetalPlugin.o build/NativeBridgeMetalFrontend.o \
        target/arm64e-apple-ios-pauth/release/libnative_metal_bridge.a -Wl,-dead_strip \
        '-Wl,-exported_symbol,_OBJC_CLASS_$_NativeAdrenoMetalDevice' \
        '-Wl,-exported_symbol,_OBJC_METACLASS_$_NativeAdrenoMetalDevice' \
        -lobjc -lz -framework Foundation -framework Metal -framework IOSurface \
        -framework CoreFoundation -o NativeAdrenoMetal
    xcrun strip -x NativeAdrenoMetal
    xcrun otool -hv NativeAdrenoMetal | grep -E 'ARM64 +E +USR00 +BUNDLE.*NOUNDEFS'
    xcrun nm -gU NativeAdrenoMetal | grep -F '_OBJC_CLASS_$_NativeAdrenoMetalDevice'
    shasum -a 256 NativeAdrenoMetal
    ;;
test)
    cd "$2"
    export PATH="$HOME/.cargo/bin:$PATH"
    bridge_environment
    if [[ $NMB_RUNTIME_ID == 965a3b9438baa374d3ec06c3469ac2fa ]]; then
        cargo test --manifest-path build/Cargo.toml --locked --target-dir target-host \
            -j "${JOBS:-4}" --lib -- nx_cap_tests nx_layout_tests
    fi
    cargo test --manifest-path metal2vulkan-87a869f7/Cargo.toml --target-dir target-host \
        -j "${JOBS:-4}" -p metal2vulkan-runtime --lib -- nx789j_cache_cap_tests \
        nx789j_floor_memory_fallback_tests obs3::tests lazy_staging trim_reserves worker_start_tests \
        nx789j_f1a_fetch_unit_tests nx789j_lenient_attachment_usage_tests nx_barrier_tests
    ;;
*)
    echo "expected prepare OUT ARCHIVE_DIR [NX789J_DIR], build MAC_OUT FRONTEND_TGZ or test MAC_OUT" >&2
    exit 2
    ;;
esac
