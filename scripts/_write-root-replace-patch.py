from pathlib import Path

p = Path(r"C:\AsulTop\UniXNU-NX769J-DPSK\patches\xnu-12377\nx769j-resident-root-replace.patch")
lines = [
    "--- a/iokit/Kernel/IOService.cpp",
    "+++ b/iokit/Kernel/IOService.cpp",
    "@@ -5508,7 +5508,14 @@",
    " {",
    " \tIOService * parent;",
    " ",
    "+#if defined(NX769J_RESIDENT_IO) && NX769J_RESIDENT_IO",
    "+\t// Resident BSD root can reach IOKit daemon rematch before setRootMedia.",
    "+\t// An unset parent means this client is not the hidden root-media driver.",
    "+\tif (kIOServiceRootMediaParentInvalid == gIOServiceRootMediaParent) {",
    "+\t\treturn false;",
    "+\t}",
    "+#else",
    " \tassert(kIOServiceRootMediaParentInvalid != gIOServiceRootMediaParent);",
    "+#endif",
    " ",
    " \tif (!gIOServiceHideIOMedia) {",
    " \t\treturn false;",
    "",
]
p.write_bytes(("\n".join(lines)).encode("ascii"))
print("wrote", p, "bytes", p.stat().st_size)
