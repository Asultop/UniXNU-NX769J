#!/usr/bin/env python3
"""Compile and run the host-side NX769J key-state and report regression tests."""
import os
import posixpath
from pathlib import Path
import shutil
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]


def compiler():
	if os.name == "nt":
		wsl = shutil.which("wsl")
		if wsl:
			for candidate in ("clang++", "g++"):
				probe = subprocess.run([wsl, "--exec", "sh", "-lc", f"command -v {candidate}"],
				                      capture_output=True, text=True)
				if probe.returncode == 0:
					return [wsl, "--exec", candidate], "wsl"
	for candidate in ("clang++", "g++", "c++"):
		path = shutil.which(candidate)
		if path:
			return [path], "native"
	raise SystemExit("no clang++ or g++ compiler found")


def main():
	command, host = compiler()
	with tempfile.TemporaryDirectory(prefix="nx769j-keys-") as temporary:
		output = Path(temporary)
		if host == "wsl":
			wsl = command[0]
			def wsl_path(path):
				return subprocess.check_output([wsl, "--exec", "wslpath", "-a", str(path)], text=True).strip()
			binary_dir = wsl_path(output)
			include_dir = wsl_path(ROOT / "package/keys")
		else:
			binary_dir = output
			include_dir = str(ROOT / "package/keys")
		for name, source in (("key-report", ROOT / "package/keys/tests/KeyReport.cpp"),
		                     ("key-debounce", ROOT / "package/keys/tests/SideKeyDebounce.cpp")):
			binary = posixpath.join(binary_dir, name) if host == "wsl" else binary_dir / name
			binary_arg = binary
			compile_args = command + ["-std=c++17", "-Wall", "-Wextra", "-Werror", "-UNDEBUG",
			                         "-I", include_dir, wsl_path(source) if host == "wsl" else str(source),
			                         "-o", binary_arg]
			subprocess.run(compile_args, check=True)
			run_command = [wsl, "--exec", binary_arg] if host == "wsl" else [binary_arg]
			subprocess.run(run_command, check=True)
			print(f"{name}: compiled and passed ({host})")
	print("NX769J key host tests passed")


if __name__ == "__main__":
	main()
