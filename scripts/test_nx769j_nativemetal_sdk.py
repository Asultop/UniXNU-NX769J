"""Check the R54 render patch and inventory iPhoneOS SDK protocol selectors.

On the Mac, run this file with --audit SOURCE BOARD_INCLUDE GENERATED_INCLUDE.
SOURCE is the patched NativeMetal tree. GENERATED_INCLUDE is the object
directory holding the compiled scanout header. Redirect JSON to a host report.
"""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import unittest


def declarations(lines):
    """Inspect direct method declarations. A selector alone is not proof of behavior."""
    table = {}
    scope = None
    for line in lines:
        if line[:2] in ("|-", chr(96) + "-"):
            scope = None
            decl = re.match(r"..(ObjCProtocolDecl|ObjCImplementationDecl) .*? (\w+)\s*$", line)
            if decl and decl[2].startswith(("MTL", "NMV2", "NativeAdrenoMetal")):
                scope = table.setdefault(decl[2], set())
        if scope is not None and line[2:4] in ("|-", chr(96) + "-") and "ObjCMethodDecl " in line:
            method = re.search(r" ([-+]) ([a-zA-Z0-9_:]+) ", line)
            if method:
                scope.add(method[1] + method[2])
    return table


def inventory(decls):
    pairs = {"MTLDevice": "NMV2DeviceMethods"}
    for name in decls:
        if name.startswith("MTL") and "NMV2" + name[3:] in decls:
            pairs[name] = "NMV2" + name[3:]
    rows = {}
    for protocol, impl in sorted(pairs.items()):
        if not decls.get(protocol):
            continue
        methods = decls[protocol]
        missing = sorted(methods - decls.get(impl, set()) - decls.get("NMV2Object", set()))
        rows[protocol] = {"implementation": impl, "sdk_selectors": len(methods),
                          "matched": len(methods) - len(missing), "unmatched": missing}
    return rows


def audit(root, board, generated):
    frontend = root / "objc/NativeAdrenoMetalV2/NativeAdrenoMetalV2.mm"
    args = ["xcrun", "--sdk", "iphoneos", "clang++", "-target", "arm64e-apple-ios26.5",
            "-std=c++20", "-fobjc-arc", "-O2", "-DNDEBUG", "-w", "-fsyntax-only",
            "-Xclang", "-ast-dump"]
    for directory in (generated, board, frontend.parent, root / "schema/include",
                      root / "cpp/air-to-nir/include", root / "cpp/pm4-a740/include"):
        args.extend(["-I", str(directory)])
    with subprocess.Popen(args + [str(frontend)], stdout=subprocess.PIPE,
                          text=True, errors="replace") as compiler:
        decls = declarations(compiler.stdout)
        if compiler.wait():
            raise SystemExit("Clang rejected the SDK or frontend source")
    rows = inventory(decls)
    signature = "-functionHandleWithName:stage:"
    if (len(rows) < 20 or signature not in decls.get("MTLRenderPipelineState", set()) or
            signature not in decls.get("NMV2RenderPipelineState", set())):
        raise SystemExit("Incomplete protocol inventory or missing R54 stage lookup")
    return {
        "sdk": subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"],
                                       text=True).strip(),
        "frontend_sha256": hashlib.sha256(frontend.read_bytes()).hexdigest(),
        "scope": ("Direct SDK protocol selectors including optional, implicit and availability-limited "
                  "declarations. Matches include NMV2Object methods. Inherited Apple implementations, "
                  "forwarding, SPI, runtime availability and functional compatibility are not assessed."),
        "protocols": rows,
        "sdk_protocols_without_direct_pair": sorted(
            n for n, items in decls.items() if n.startswith("MTL") and items and n not in rows),
        "deferred_vs_direct_missing": sorted(
            decls["MTLRenderCommandEncoder"] & decls["NMV2RenderCommandEncoder"]
            - decls["NMV2DeferredRenderCommandEncoder"]),
    }


class MetalSDK(unittest.TestCase):
    def test_exclude_nested_and_unrelated_methods(self):
        decls = declarations([
            "|-ObjCProtocolDecl 0xabc <line:1> MTLTexture",
            "| |-ObjCMethodDecl 0xabc - foo: 'void'",
            "| | |-ObjCMethodDecl 0xabc - nested 'int'",
            "| |-ObjCMethodDecl 0xabc - bar 'int'",
            "|-ObjCImplementationDecl 0xabc NMV2Texture",
            "| |-ObjCMethodDecl 0xabc - foo: 'void'",
            "|-FunctionDecl 0xabc unrelated",
            "| |-ObjCMethodDecl 0xabc - bar 'int'",
        ])
        row = inventory(decls)["MTLTexture"]
        self.assertEqual((row["matched"], row["sdk_selectors"], row["unmatched"]), (1, 2, ["-bar"]))

    def test_render_patch(self):
        patch = (Path(__file__).resolve().parents[1] /
                 "patches/nativemetal/ios27/0017-ios27-render-abi.patch").read_text(encoding="utf-8")
        added = "\n".join(line[1:] for line in patch.splitlines() if line.startswith("+"))
        self.assertIn("functionHandleWithName:(NSString *)name stage:(MTLRenderStages)stage", added)
        self.assertIn("stage != MTLRenderStageVertex && stage != MTLRenderStageFragment", added)
        self.assertIn("functionHandleWithFunction:primary stage:stage", added)
        self.assertIn("functionHandleWithFunction:fn stage:stage", added)
        for stage in ("Vertex", "Fragment"):
            self.assertEqual(added.count("[e set" + stage + "SamplerState:sampler lodMinClamp:"), 2)
            self.assertIn("[self set" + stage + "SamplerState:(samplers ? samplers[i] : nil)", added)
        self.assertEqual(added.count("lodMaxClamp:lodMaxClamps[i] atIndex:range.location + i"), 2)
        self.assertEqual(added.count("lodBias:lodBias atIndex:index"), 2)
        self.assertEqual(added.count("nm_v2_resource_barrier_scope(resources, count)"), 3)
        self.assertIn("MTLBarrierScopeBuffers | MTLBarrierScopeTextures", added)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--audit"]:
        print(json.dumps(audit(*map(Path, sys.argv[2:])), indent=2))
    else:
        unittest.main()
