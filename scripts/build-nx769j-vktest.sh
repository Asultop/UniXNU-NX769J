#!/bin/bash
# Build the board Vulkan client independently of the Metal plugin.
set -euo pipefail
direct=0
if [ "${1:-}" = --direct ]; then
    direct=1
    shift
fi
if [ "$#" -ne 2 ]; then
    echo "usage: $0 [--direct] MESA_INCLUDE OUTPUT_DIR" >&2
    exit 2
fi
INCLUDE=$(cd "$1" && pwd)
OUT=$2
B=$OUT/build
TP=$(cd "$(dirname "$0")/../third_party/data-a-live" && pwd)
SDK=$(xcrun --sdk iphoneos --show-sdk-path)
mkdir -p "$B"
glslangValidator -V --target-env vulkan1.1 --vn fill_spv -o "$B/fill_spv.h" "$TP/vktest/fill.comp" > /dev/null
glslangValidator -V --target-env vulkan1.1 --vn tri_vert_spv -o "$B/tri_vert_spv.h" "$TP/vktest/tri.vert" > /dev/null
glslangValidator -V --target-env vulkan1.1 --vn tri_frag_spv -o "$B/tri_frag_spv.h" "$TP/vktest/tri.frag" > /dev/null
# The direct client loads from RAM Data. The Metal client loads the copy in its plugin bundle.
python3 - "$TP/vktest/vktest.c" "$B/vktest.c" "$direct" <<'PY'
import sys
s = open(sys.argv[1]).read()
direct = sys.argv[3] == '1'
location = ('/private/var/ngpu/lib/libvulkan_freedreno.dylib' if direct else
            '/System/Library/Extensions/NativeAdrenoMetal.bundle/libvulkan_freedreno.dylib')
s = s.replace('#define DRIVER "/usr/lib/libvulkan_freedreno.dylib"', f'#define DRIVER "{location}"')
if direct:
    start = s.index('\tint metal = strstr(args,')
    end = s.index('\tsetenv("TU_DEBUG"', start)
    s = s[:start] + ('\tsetenv("TU_DARWIN_SERVICE", "NativeAdrenoGpuPublished", 1);\n'
                     '\tsetenv("TU_DARWIN_OPEN_TYPE", "0", 1);\n') + s[end:]
    s = s.replace('metal ? "IOAcceleratorES, Turnip\'s default" : "PandoraAdrenoGpu"',
                  '"NativeAdrenoGpuPublished"')
    s = s.replace('(void)write(con, buf, (size_t)n);', '(void)write(con >= 0 ? con : STDERR_FILENO, buf, (size_t)n);')
s = s.replace('#define MTLTEST "/usr/libexec/mtltest"', '#define MTLTEST "/private/var/ngpu/bin/mtltest"')
old = '\tsetenv("TU_DEBUG", "sysmem,nocb", 1);     /* no GMEM binning, no concurrent binning yet */'
new = ('\t{\n'
       '\t\tchar td[256] = "sysmem,nocb";   /* no GMEM binning, no concurrent binning yet */\n'
       '\t\tconst char *extra = strstr(args, "nx769j-tudebug=");\n'
       '\t\tif (extra) {\n'
       '\t\t\textra += sizeof("nx769j-tudebug=") - 1;\n'
       '\t\t\tsize_t k = strlen(td); td[k++] = \',\';\n'
       '\t\t\twhile (*extra && *extra != \' \' && k < sizeof(td) - 1) td[k++] = *extra++;\n'
       '\t\t\ttd[k] = 0;\n'
       '\t\t}\n'
       '\t\tsetenv("TU_DEBUG", td, 1);\n'
       '\t\tsay("VKTEST: TU_DEBUG=%s", td);\n'
       '\t}')
if f'#define DRIVER "{location}"' not in s or '#define MTLTEST "/private/var/ngpu/bin/mtltest"' not in s:
    sys.exit('vktest source no longer matches the board paths')
assert s.count(old) == 1, 'TU_DEBUG anchor not found'
open(sys.argv[2], 'w').write(s.replace(old, new))
PY
xcrun clang -target arm64-apple-ios16.0 -isysroot "$SDK" -O2 -Wall -I "$INCLUDE" -I "$B" \
	"$B/vktest.c" -o "$OUT/vktest"
# The test programs open the accelerator's user client: the grant UniXNU's probe daemon carries (adrenoprobed-entitlements).
cat > "$B/test-entitlements.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>com.apple.private.security.no-container</key><true/>
<key>com.apple.security.iokit-user-client-class</key><array><string>AGXDeviceUserClient</string></array>
</dict></plist>
PLIST
codesign -s - -f --pagesize 4096 --entitlements "$B/test-entitlements.plist" "$OUT/vktest"
