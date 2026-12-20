#!/usr/bin/env python3
"""NX769J release pipeline and state machine.

The orchestrator keeps the expensive, repeatable work in files instead of chat:
source snapshots, stage commands, logs, device state, manifests and reports.
"""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import datetime as dt
import hashlib
import json
import os
import re
import shlex
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import tomllib
from pathlib import Path
from typing import Any, Iterator, Sequence

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_CONFIG = ROOT / "configs" / "pipeline.toml"
PATTERNS = {
    "boot": ("launchd PID 1 observed", "SpringBoard PID", "backboardd PID",
             "load_init_program:", "launchd[1]", "SpringBoard[", "backboardd[",
             "library validation", "initproc failed"),
    "failure": ("panic(", "Boot failed", "PAC failure", "Kernel data abort", "kext ... duplicate",
                "WD trip=", "GOP transfer failure=", "request refused"),
    "display": ("GOP totals", "GOP time=gap", "GOP time=half", "GOP first_us", "panel handoff",
                "GOP sample=", "GOP source format=", "GOP cpu-copy=", "GOP half pairs="),
    "ufs": ("UFS sample_us=", "UFS direct=", "UFS integrity=", "SourceStorage"),
    "gpu": ("GPU cold start", "GPU clients", "GPU exec:", "GPU accelerator:", "[NM-V2]"),
    "battery": ("AppleSmartBattery", "SCPQ n=", "QBG n=", "BATT PIL"),
    "camera": ("NX769J camera:", "camera probe", "camera stream", "camera capture"),
    "wifi": ("NX769J WIFI", "WIFI provider", "WIFI cmd-db", "WIFI worker"),
    "storage": ("OwnerData", "storage Data blocks=", "storage addon", "[nx769j-settings]", "Data mount=", "same_data="),
}
SENSITIVE_NAMES = {"NUL"}
SENSITIVE_PREFIXES = ("II,d,cd)",)
HANDOFF_REQUIRED = (
    "module", "status", "files", "tests", "builds", "risks",
    "suggested_finding", "suggested_evidence", "next_device_check",
)
EVIDENCE_ALIASES = {
    "boot": "boot",
    "failure": "failure",
    "panic": "failure",
    "display": "display",
    "gop": "display",
    "ufs": "ufs",
    "gpu": "gpu",
    "battery": "battery",
    "camera": "camera",
    "wifi": "wifi",
    "storage": "storage",
}


class PipelineError(RuntimeError):
    pass


def utc_now() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def atomic_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def atomic_json(path: Path, value: Any) -> None:
    text = json.dumps(value, indent=2, sort_keys=True) + "\n"
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp = tempfile.mkstemp(prefix=path.name + ".", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp, path)
    finally:
        try:
            os.unlink(temp)
        except FileNotFoundError:
            pass


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def run(command: Sequence[str], *, cwd: Path = ROOT, env: dict[str, str] | None = None,
        timeout: int | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(list(command), cwd=cwd, env=env, text=True, encoding="utf-8",
                          errors="replace", capture_output=True, timeout=timeout)


def git(*arguments: str) -> str:
    completed = run(["git", *arguments], timeout=30)
    if completed.returncode:
        raise PipelineError(completed.stderr.strip() or completed.stdout.strip())
    return completed.stdout.strip()


def load_config(path: Path = DEFAULT_CONFIG) -> dict[str, Any]:
    with path.open("rb") as stream:
        return tomllib.load(stream)


def _safe_component(value: str, label: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", value):
        raise PipelineError(f"{label} must be a single safe path component")
    return value


def validate_release(release: str) -> str:
    return _safe_component(release, "release")


def validate_candidate(candidate: str) -> str:
    return _safe_component(candidate, "candidate")


def _safe_child(root: Path, component: str, label: str) -> Path:
    _safe_component(component, label)
    resolved_root = root.expanduser().resolve()
    child = (resolved_root / component).resolve()
    if child.parent != resolved_root:
        raise PipelineError(f"{label} escaped its configured root")
    return child


def release_paths(config: dict[str, Any], release: str) -> tuple[Path, Path]:
    root = Path(config["paths"]["release_root"])
    directory = _safe_child(root, validate_release(release), "release")
    return directory, directory / "state.json"


def candidate_paths(config: dict[str, Any], candidate: str) -> Path:
    root = Path(config["paths"]["candidate_root"])
    return _safe_child(root, validate_candidate(candidate), "candidate")


def candidate_installer(root: Path) -> Path:
    standard = root / "install.py"
    if standard.is_file():
        return standard
    matches = sorted(path for path in root.glob("install-*.py") if path.is_file())
    if len(matches) == 1:
        return matches[0]
    if len(matches) > 1:
        names = ", ".join(path.name for path in matches)
        raise PipelineError(f"multiple install-*.py scripts in candidate: {names}")
    raise PipelineError(f"candidate lacks install.py or one install-*.py: {root}")


@contextmanager
def release_lock(config: dict[str, Any], release: str) -> Iterator[None]:
    directory, _ = release_paths(config, release)
    directory.mkdir(parents=True, exist_ok=True)
    lock_path = directory / ".pipeline.lock"
    with lock_path.open("a+b") as stream:
        if os.name == "nt":
            import msvcrt
            stream.seek(0)
            if stream.read(1) == b"":
                stream.write(b"\0")
                stream.flush()
            while True:
                try:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    time.sleep(0.05)
            try:
                yield
            finally:
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(stream.fileno(), fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


@contextmanager
def device_operation_lock(config: dict[str, Any], operation: str) -> Iterator[None]:
    _safe_component(operation, "device operation")
    path_value = config.get("device", {}).get("lease_path")
    if not path_value:
        path_value = str(Path(config["paths"]["build_root"]) / ".device.lock")
    path = Path(path_value).expanduser().resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch(exist_ok=True)
    timeout = max(0, int(config.get("device", {}).get("lease_timeout_ms", 30000))) / 1000
    deadline = time.monotonic() + timeout
    with path.open("r+b") as stream:
        if os.name == "nt":
            import msvcrt
            if path.stat().st_size == 0:
                stream.write(b"\0")
                stream.flush()
            while True:
                try:
                    stream.seek(0)
                    msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if time.monotonic() >= deadline:
                        raise PipelineError(f"device lease busy: {path}")
                    time.sleep(0.05)
        else:
            import fcntl
            while True:
                try:
                    fcntl.flock(stream.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError:
                    if time.monotonic() >= deadline:
                        raise PipelineError(f"device lease busy: {path}")
                    time.sleep(0.05)
        metadata = {
            "owner": operation,
            "pid": os.getpid(),
            "started_utc": utc_now(),
            "status": "held",
        }
        try:
            stream.seek(0)
            stream.truncate()
            stream.write((json.dumps(metadata, sort_keys=True) + "\n").encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
            yield
        finally:
            metadata.update(status="released", ended_utc=utc_now())
            stream.seek(0)
            stream.truncate()
            stream.write((json.dumps(metadata, sort_keys=True) + "\n").encode("utf-8"))
            stream.flush()
            os.fsync(stream.fileno())
            if os.name == "nt":
                stream.seek(0)
                msvcrt.locking(stream.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(stream.fileno(), fcntl.LOCK_UN)


def initial_state(release: str) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "release": release,
        "revision": 0,
        "created_utc": utc_now(),
        "updated_utc": utc_now(),
        "stage": "created",
        "status": "pending",
        "source_head": None,
        "dirty": None,
        "candidate_image": None,
        "candidate_sha256": None,
        "failed_gate": None,
        "next_action": None,
        "device_state": "unknown",
        "last_good_release": None,
        "stages": [],
    }


def _manifest_from_state(state: dict[str, Any]) -> dict[str, Any]:
    manifest = {key: value for key, value in state.items() if key != "stages"}
    manifest["stages"] = [
        {key: stage.get(key) for key in ("name", "kind", "runner", "status", "started_utc",
                                         "ended_utc", "returncode", "log", "summary")}
        for stage in state.get("stages", [])
    ]
    return manifest


def _write_state_unlocked(config: dict[str, Any], state: dict[str, Any]) -> None:
    _, path = release_paths(config, state["release"])
    expected_revision = int(state.get("revision", 0))
    if path.is_file():
        current = json.loads(path.read_text(encoding="utf-8"))
        current_revision = int(current.get("revision", 0)) if isinstance(current, dict) else -1
        if current_revision != expected_revision:
            raise PipelineError(
                f"state revision conflict for {state['release']}: "
                f"expected {expected_revision}, found {current_revision}"
            )
    state["revision"] = expected_revision + 1
    state["updated_utc"] = utc_now()
    manifest = _manifest_from_state(state)
    manifest_path = path.with_name("manifest.json")

    # Never let a stale success survive the first write of a new transaction.
    provisional = dict(manifest)
    provisional["status"] = "committing" if state["status"] == "passed" else state["status"]
    provisional["committed"] = False
    provisional["target_status"] = state["status"]
    atomic_json(manifest_path, provisional)
    atomic_json(path, state)
    manifest["committed"] = True
    atomic_json(manifest_path, manifest)
    write_summary(config, state)


def read_state(config: dict[str, Any], release: str) -> dict[str, Any]:
    _, path = release_paths(config, release)
    with release_lock(config, release):
        if not path.is_file():
            state = initial_state(release)
            _write_state_unlocked(config, state)
        else:
            state = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(state, dict) or state.get("release") != release:
        raise PipelineError(f"invalid state document for release {release}")
    return state


def write_state(config: dict[str, Any], state: dict[str, Any]) -> None:
    with release_lock(config, state["release"]):
        _write_state_unlocked(config, state)


def update_state(config: dict[str, Any], state: dict[str, Any], **values: Any) -> None:
    state.update(values)
    write_state(config, state)


def record_stage(config: dict[str, Any], state: dict[str, Any], *, name: str, kind: str,
                 runner: str, status: str, returncode: int | None, log: Path | None,
                 summary: str = "", started: str | None = None) -> None:
    name = _safe_component(name, "stage")
    stage = {
        "name": name,
        "kind": kind,
        "runner": runner,
        "status": status,
        "returncode": returncode,
        "log": str(log.resolve()) if log else None,
        "summary": summary[-2000:],
        "started_utc": started or utc_now(),
        "ended_utc": utc_now() if status != "running" else None,
    }
    state.setdefault("stages", []).append(stage)
    write_state(config, state)


def windows_path_to_wsl(value: str) -> str:
    normalized = value.replace("\\", "/")
    match = re.match(r"^([A-Za-z]):/(.*)$", normalized)
    if match:
        return f"/mnt/{match.group(1).lower()}/{match.group(2)}"
    return normalized


def context(config: dict[str, Any], release: str) -> dict[str, str]:
    validate_release(release)
    values = {key: str(value).replace("\\", "/") for key, value in config.get("paths", {}).items()}
    release_build = values["build_root"].rstrip("/") + "/" + release
    release_candidate = values["candidate_root"].rstrip("/") + "/" + release
    values.update({
        "repo": str(ROOT.resolve()).replace("\\", "/"),
        "release": release,
        "release_build": release_build,
        "release_build_wsl": windows_path_to_wsl(release_build),
        "release_candidate": release_candidate,
        "release_candidate_wsl": windows_path_to_wsl(release_candidate),
        "kernel_out_wsl": values["kernel_out_root_wsl"].rstrip("/") + "/" + release,
    })
    return values


def expand(value: str, values: dict[str, str]) -> str:
    try:
        return value.format_map(values)
    except KeyError as error:
        raise PipelineError(f"unknown pipeline placeholder: {error.args[0]}") from error


def tail_lines(path: Path, *, max_bytes: int = 32768, max_lines: int = 30) -> str:
    size = path.stat().st_size
    with path.open("rb") as stream:
        stream.seek(max(0, size - max(1, max_bytes)))
        raw = stream.read()
    return "\n".join(raw.decode("utf-8", "replace").splitlines()[-max(1, max_lines):])


def execute_logged(config: dict[str, Any], state: dict[str, Any], *, name: str, kind: str,
                   runner: str, command: str | Sequence[str], cwd: str | Path | None = None,
                   timeout: int | None = None, extra_env: dict[str, Any] | None = None) -> subprocess.CompletedProcess[str]:
    name = _safe_component(name, "stage")
    directory, _ = release_paths(config, state["release"])
    logs = directory / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    log = logs / f"{len(state.get('stages', [])) + 1:02d}-{name}.log"
    values = context(config, state["release"])
    env = os.environ.copy()
    proxy = str(config.get("tools", {}).get("http_proxy", ""))
    if proxy:
        env.setdefault("HTTP_PROXY", proxy)
        env.setdefault("HTTPS_PROXY", proxy)
    if extra_env:
        env.update({str(key): str(value) for key, value in extra_env.items()})
    selected_cwd = str(cwd) if cwd else str(ROOT)
    selected_cwd = expand(selected_cwd, values)

    if isinstance(command, str):
        raise PipelineError("pipeline commands must use an argv array, not a shell string")
    command_text = [expand(part, values) for part in command]

    if runner == "windows":
        argv = command_text
    elif runner == "wsl":
        distro = config.get("tools", {}).get("wsl_distro", "Ubuntu-24.04")
        script = " ".join(shlex.quote(part) for part in command_text)
        proxy = str(config.get("tools", {}).get("http_proxy", ""))
        if proxy:
            script = (f"export HTTP_PROXY={shlex.quote(proxy)} HTTPS_PROXY={shlex.quote(proxy)}; "
                      + script)
        if selected_cwd.startswith("/"):
            script = f"cd {shlex.quote(selected_cwd)} && {script}"
            selected_cwd = str(ROOT)
        argv = ["wsl.exe", "-d", distro, "--", "bash", "-lc", script]
    elif runner == "mac":
        host = config["tools"]["mac_host"]
        port = str(config["tools"]["mac_port"])
        user = config["tools"]["mac_user"]
        script = " ".join(shlex.quote(part) for part in command_text)
        identity = str(config.get("tools", {}).get("mac_identity_file", "")).strip()
        identity_args = ["-i", identity] if identity else []
        argv = ["ssh", *identity_args, "-p", port, "-o", "BatchMode=yes",
                "-o", "StrictHostKeyChecking=accept-new", f"{user}@{host}",
                "export PATH=/usr/local/opt/llvm-19.1.7/bin:/Users/asultop/.rustup/toolchains/1.98.0-x86_64-apple-darwin/bin:/usr/bin:/bin:/usr/sbin:/sbin; cd "
                + shlex.quote(selected_cwd) + " && " + script]
        selected_cwd = str(ROOT)
    else:
        raise PipelineError(f"unknown runner: {runner}")

    started = utc_now()
    record_stage(config, state, name=name, kind=kind, runner=runner, status="running",
                 returncode=None, log=log, started=started)
    timed_out = False
    with log.open("w", encoding="utf-8", newline="\n") as output:
        output.write(f"# command: {argv!r}\n")
        output.write(f"# started: {started}\n")
        output.flush()
        creationflags = 0
        process_options: dict[str, Any] = {}
        if os.name == "nt":
            creationflags = subprocess.CREATE_NEW_PROCESS_GROUP
        else:
            process_options["start_new_session"] = True
        process = subprocess.Popen(argv, cwd=selected_cwd, env=env, stdout=output,
                                   stderr=subprocess.STDOUT, text=True,
                                   creationflags=creationflags, **process_options)
        try:
            returncode = process.wait(timeout=timeout)
            completed = subprocess.CompletedProcess(argv, returncode)
        except subprocess.TimeoutExpired:
            timed_out = True
            completed = None
            if os.name == "nt":
                subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"],
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)
            else:
                try:
                    os.killpg(process.pid, 15)
                except ProcessLookupError:
                    pass
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        os.killpg(process.pid, 9)
                    except ProcessLookupError:
                        pass
            output.write(f"\n# TIMEOUT after {timeout}s; process tree terminated\n")
            output.flush()
    tail = tail_lines(
        log,
        max_bytes=int(config.get("device", {}).get("command_log_tail_bytes", 32768)),
        max_lines=int(config.get("device", {}).get("command_log_tail_lines", 30)),
    )
    state["stages"][-1].update({
        "status": "failed" if timed_out else ("passed" if completed.returncode == 0 else "failed"),
        "returncode": None if timed_out else completed.returncode,
        "ended_utc": utc_now(),
        "summary": tail,
    })
    if timed_out:
        update_state(config, state, stage=kind, status="failed", failed_gate=f"{name}-timeout",
                     next_action=f"inspect timed-out {name} log")
        raise PipelineError(f"{name} timed out after {timeout}s; see {log}")
    write_state(config, state)
    return completed

def profile(config: dict[str, Any], name: str) -> dict[str, Any]:
    try:
        return config["profiles"][name]
    except KeyError as error:
        raise PipelineError(f"unknown profile: {name}") from error


def run_tests(config: dict[str, Any], state: dict[str, Any], name: str) -> int:
    selected = profile(config, name)
    tests = selected.get("tests", [])
    if not tests:
        update_state(config, state, stage="test", status="failed",
                     failed_gate=f"profile:{name}:no-tests",
                     next_action=f"add executable tests to profile {name}")
        print(json.dumps({"release": state["release"], "passed": False,
                          "failed": [f"profile:{name}:no-tests"]}, indent=2))
        return 1
    failures = []
    for index, test in enumerate(tests, 1):
        if not test.get("command"):
            gate = f"profile:{name}:test-{index}-missing-command"
            update_state(config, state, stage="test", status="failed", failed_gate=gate,
                         next_action=f"add an executable command for {test.get('name', index)}")
            print(json.dumps({"release": state["release"], "passed": False, "failed": [gate]}, indent=2))
            return 1
        result = execute_logged(config, state, name=f"test-{index}-{test['name']}", kind="test",
                                runner=test.get("runner", "windows"), command=test["command"],
                                cwd=test.get("cwd"), timeout=test.get("timeout", 600),
                                extra_env=test.get("env"))
        if result.returncode:
            failures.append(test["name"])
    update_state(config, state, stage="test", status="passed" if not failures else "failed",
                 failed_gate=None if not failures else "tests:" + ",".join(failures),
                 next_action=None if not failures else "fix failing host tests")
    print(json.dumps({"release": state["release"], "passed": not failures, "failed": failures}, indent=2))
    return 1 if failures else 0


def validate_artifacts(config: dict[str, Any], state: dict[str, Any], name: str,
                       kind: str) -> int | None:
    selected = profile(config, name)
    values = context(config, state["release"])
    artifacts = [item for item in selected.get("artifacts", [])
                 if item.get("kind", kind) == kind]
    if not artifacts:
        return None
    records: list[dict[str, Any]] = []
    errors: list[str] = []
    for index, item in enumerate(artifacts, 1):
        artifact_name = str(item.get("name", f"artifact-{index}"))
        if not item.get("path"):
            errors.append(f"{artifact_name}: missing path")
            continue
        path = Path(expand(str(item["path"]), values)).expanduser().resolve()
        record: dict[str, Any] = {
            "name": artifact_name,
            "role": str(item.get("role", "")),
            "path": str(path),
            "depends_on": list(item.get("depends_on", [])),
            "status": "missing",
            "bytes": None,
            "sha256": None,
            "expected_bytes": item.get("bytes"),
            "expected_sha256": item.get("sha256"),
        }
        if not path.is_file():
            errors.append(f"{artifact_name}: missing {path}")
            records.append(record)
            continue
        actual_bytes = path.stat().st_size
        actual_hash = sha256(path)
        record.update(status="present", bytes=actual_bytes, sha256=actual_hash)
        if item.get("bytes") is not None and actual_bytes != int(item["bytes"]):
            errors.append(f"{artifact_name}: size mismatch {actual_bytes} != {item['bytes']}")
            record["status"] = "mismatch"
        if item.get("sha256") and actual_hash.lower() != str(item["sha256"]).lower():
            errors.append(f"{artifact_name}: SHA-256 mismatch")
            record["status"] = "mismatch"
        records.append(record)

    names = [str(record["name"]) for record in records]
    duplicates = sorted({artifact_name for artifact_name in names if names.count(artifact_name) > 1})
    for artifact_name in duplicates:
        errors.append(f"{artifact_name}: duplicate artifact name")
    graph = {str(record["name"]): [str(dep) for dep in record.get("depends_on", [])]
             for record in records}
    known_names = set(graph)
    for artifact_name, dependencies in graph.items():
        for dependency in dependencies:
            if dependency not in known_names:
                errors.append(f"{artifact_name}: unknown dependency {dependency}")
    visiting: set[str] = set()
    visited: set[str] = set()

    def visit(artifact_name: str, trail: tuple[str, ...]) -> None:
        if artifact_name in visiting:
            cycle = " -> ".join((*trail, artifact_name))
            errors.append(f"artifact dependency cycle: {cycle}")
            return
        if artifact_name in visited:
            return
        visiting.add(artifact_name)
        for dependency in graph.get(artifact_name, []):
            if dependency in graph:
                visit(dependency, (*trail, artifact_name))
        visiting.remove(artifact_name)
        visited.add(artifact_name)

    for artifact_name in graph:
        visit(artifact_name, ())
    if errors:
        for record in records:
            if record.get("status") == "present":
                record["status"] = "invalid"
    ok = not errors
    updates: dict[str, Any] = {
        "stage": kind,
        "status": "passed" if ok else "failed",
        "artifacts": records,
        "artifact_errors": errors,
        "failed_gate": None if ok else f"artifact:{errors[0].split(':', 1)[0]}",
        "next_action": None if ok else "repair missing, changed or disconnected release artifacts",
    }
    candidate_name = selected.get("candidate_artifact")
    if ok and candidate_name:
        candidate_record = next((record for record in records if record["name"] == candidate_name), None)
        if candidate_record is None:
            errors.append(f"candidate artifact is not declared: {candidate_name}")
            updates.update(status="failed", artifact_errors=errors,
                           failed_gate=f"artifact:{candidate_name}",
                           next_action="declare the configured candidate artifact")
            ok = False
        else:
            updates.update(candidate_image=candidate_record["path"],
                           candidate_sha256=candidate_record["sha256"])
    update_state(config, state, **updates)
    print(json.dumps({"release": state["release"], "kind": kind, "passed": ok,
                      "artifacts": len(records), "errors": errors}, indent=2))
    return 0 if ok else 1


def run_stages(config: dict[str, Any], state: dict[str, Any], name: str, kind: str) -> int:
    selected = profile(config, name)
    stages = [stage for stage in selected.get("stages", []) if stage.get("kind") == kind]
    if not stages:
        artifact_result = validate_artifacts(config, state, name, kind)
        if artifact_result is not None:
            return artifact_result
        gate = f"profile:{name}:no-{kind}-stages"
        update_state(config, state, stage=kind, status="failed", failed_gate=gate,
                     next_action=f"add executable {kind} stages or checked artifacts to profile {name}")
        print(json.dumps({"release": state["release"], "kind": kind, "passed": False,
                          "failed": [gate]}, indent=2))
        return 1

    failures = []
    for stage in stages:
        if not stage.get("command"):
            gate = f"profile:{name}:stage-{stage.get('name', kind)}-missing-command"
            update_state(config, state, stage=kind, status="failed", failed_gate=gate,
                         next_action=f"add an executable command for {stage.get('name', kind)}")
            print(json.dumps({"release": state["release"], "kind": kind, "passed": False,
                              "failed": [gate]}, indent=2))
            return 1
        result = execute_logged(config, state, name=stage["name"], kind=kind,
                                runner=stage.get("runner", "windows"), command=stage["command"],
                                cwd=stage.get("cwd"), timeout=stage.get("timeout", 7200),
                                extra_env=stage.get("env"))
        if result.returncode:
            failures.append(stage["name"])
            break
    if failures:
        update_state(config, state, stage=kind, status="failed", failed_gate=failures[0],
                     next_action=f"inspect failed {kind} stage")
        print(json.dumps({"release": state["release"], "kind": kind, "passed": False,
                          "failed": failures}, indent=2))
        return 1
    artifact_result = validate_artifacts(config, state, name, kind)
    if artifact_result is None:
        update_state(config, state, stage=kind, status="passed", failed_gate=None,
                     next_action=None)
    print(json.dumps({"release": state["release"], "kind": kind, "passed": True,
                      "failed": []}, indent=2))
    return 0

def _json_object_without_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    value: dict[str, Any] = {}
    for key, item in pairs:
        if key in value:
            raise ValueError(f"duplicate JSON key: {key}")
        value[key] = item
    return value


def _bounded_item_errors(field: str, values: Any, *, max_items: int,
                         item_bytes: int = 4096) -> list[str]:
    if not isinstance(values, list):
        return [f"{field} must be a list"]
    errors: list[str] = []
    if len(values) > max_items:
        errors.append(f"{field} exceeds {max_items} items")
    for index, value in enumerate(values):
        if not isinstance(value, (str, dict)):
            errors.append(f"{field}[{index}] must be a string or object")
            continue
        encoded = json.dumps(value, ensure_ascii=False, sort_keys=True).encode("utf-8")
        if len(encoded) > item_bytes:
            errors.append(f"{field}[{index}] exceeds {item_bytes} bytes")
        if isinstance(value, dict):
            if "name" not in value and "path" not in value and "command" not in value:
                errors.append(f"{field}[{index}] object lacks name, path or command")
    return errors


def validate_handoff(path: Path, *, max_bytes: int = 262144,
                     max_items: int = 256,
                     statuses: Sequence[str] | None = None) -> dict[str, Any]:
    resolved = path.expanduser().resolve()
    result: dict[str, Any] = {
        "path": str(resolved), "valid": False, "errors": [], "module": None,
        "status": None, "bytes": None, "sha256": None,
    }
    try:
        size = resolved.stat().st_size
    except OSError as error:
        result["errors"].append(f"cannot stat handoff: {error}")
        return result
    result["bytes"] = size
    if size > max_bytes:
        result["errors"].append(f"handoff exceeds {max_bytes} bytes")
        return result
    try:
        raw = resolved.read_bytes()
        result["sha256"] = hashlib.sha256(raw).hexdigest()
        document = json.loads(raw.decode("utf-8"), object_pairs_hook=_json_object_without_duplicates)
    except (OSError, UnicodeDecodeError, ValueError, json.JSONDecodeError) as error:
        result["errors"].append(f"invalid handoff JSON: {error}")
        return result
    if not isinstance(document, dict):
        result["errors"].append("handoff must be a JSON object")
        return result

    missing = [field for field in HANDOFF_REQUIRED if field not in document]
    result["errors"].extend(f"missing required field: {field}" for field in missing)
    module = document.get("module")
    status = document.get("status")
    if isinstance(module, str):
        result["module"] = module
        if not re.fullmatch(r"[a-z][a-z0-9._-]{0,63}", module):
            result["errors"].append("module must be a lowercase safe path component")
    elif "module" in document:
        result["errors"].append("module must be a string")
    if isinstance(status, str):
        result["status"] = status
        accepted = set(statuses or ("planned", "in_progress", "implemented", "blocked",
                                   "failed", "reviewed", "host_verified", "device_verified",
                                   "superseded", "not_applicable"))
        if status not in accepted:
            result["errors"].append(f"status must be one of: {', '.join(sorted(accepted))}")
    elif "status" in document:
        result["errors"].append("status must be a string")
    if "schema_version" in document and document.get("schema_version") != 1:
        result["errors"].append("schema_version must be 1 when present")

    for field in ("files", "tests", "builds", "risks", "next_device_check"):
        if field in document:
            result["errors"].extend(_bounded_item_errors(field, document[field], max_items=max_items))
    finding = document.get("suggested_finding")
    if "suggested_finding" in document:
        if not isinstance(finding, str):
            result["errors"].append("suggested_finding must be a string")
        elif len(finding.encode("utf-8")) > 8192:
            result["errors"].append("suggested_finding exceeds 8192 bytes")
    evidence = document.get("suggested_evidence")
    if "suggested_evidence" in document:
        if isinstance(evidence, str):
            if len(evidence.encode("utf-8")) > 8192:
                result["errors"].append("suggested_evidence exceeds 8192 bytes")
        elif isinstance(evidence, list):
            result["errors"].extend(_bounded_item_errors("suggested_evidence", evidence,
                                                          max_items=max_items, item_bytes=2048))
        else:
            result["errors"].append("suggested_evidence must be a string or list")
    result["valid"] = not result["errors"]
    return result


def collect_handoffs(config: dict[str, Any], state: dict[str, Any],
                     paths: Sequence[Path] | None = None,
                     directory: Path | None = None) -> dict[str, Any]:
    root = Path(config.get("handoff", {}).get("root", Path(config["paths"]["build_root"]) / "handoffs")).resolve()
    max_bytes = int(config.get("handoff", {}).get("max_bytes", 262144))
    max_items = int(config.get("handoff", {}).get("max_items", 256))
    statuses = config.get("handoff", {}).get("statuses")
    selected = list(paths or [])
    root_errors: list[str] = []
    if directory is not None:
        selected.extend(sorted(directory.resolve().glob("*.json")))
    elif not selected:
        root_errors.append("handoff inputs must be explicit; provide --path or --dir")
    if len(selected) > 64:
        root_errors.append("handoff selection exceeds 64 files")
        selected = selected[:64]
    records = []
    for path in selected:
        unresolved = path.expanduser()
        resolved = unresolved.resolve()
        try:
            resolved.relative_to(root)
        except ValueError:
            root_errors.append(f"handoff is outside configured root: {resolved}")
            continue
        if unresolved.is_symlink():
            root_errors.append(f"handoff symlink is not accepted: {resolved}")
            continue
        records.append(validate_handoff(resolved, max_bytes=max_bytes,
                                        max_items=max_items, statuses=statuses))
    invalid = [record for record in records if not record["valid"]]
    ok = not root_errors and not invalid
    summary = {
        "status": "passed" if ok else "failed",
        "root": str(root),
        "selected": len(selected),
        "valid": len(records) - len(invalid),
        "invalid": len(invalid),
        "root_errors": root_errors,
        "records": records,
    }
    update_state(config, state, stage="handoff", status="passed" if ok else "failed",
                 handoffs=summary,
                 failed_gate=None if ok else "handoff-contract",
                 next_action=None if ok else "repair invalid or oversized handoff files")
    return summary


def source_snapshot(config: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    status = git("status", "--porcelain=v1", "-z")
    fields = status.split("\0")
    files: list[str] = []
    index = 0
    while index < len(fields):
        entry = fields[index]
        index += 1
        if len(entry) < 4:
            continue
        code = entry[:2]
        files.append(entry[3:])
        if ("R" in code or "C" in code) and index < len(fields):
            target = fields[index]
            index += 1
            if target:
                files.append(target)
    tracked = {}
    for relative in config.get("source", {}).get("files", []):
        path = ROOT / relative
        tracked[relative] = {"exists": path.is_file(), "sha256": sha256(path) if path.is_file() else None}
    accidental = [name for name in files if name in SENSITIVE_NAMES or name.startswith(SENSITIVE_PREFIXES)]
    snapshot = {
        "branch": git("branch", "--show-current"),
        "head": git("rev-parse", "HEAD"),
        "dirty": bool(files),
        "changed_files": len(files),
        "dirty_files": files[:512],
        "dirty_files_truncated": max(0, len(files) - 512),
        "submodules": git("submodule", "status").splitlines(),
        "tracked_inputs": tracked,
        "accidental_files": accidental,
        "captured_utc": utc_now(),
    }
    update_state(config, state, source_head=snapshot["head"], dirty=snapshot["dirty"],
                 source=snapshot, stage="source", status="passed" if not accidental else "failed",
                 failed_gate=None if not accidental else "source-accidental-files",
                 next_action=None if not accidental else "remove accidental untracked files")
    return snapshot


def serial_ports() -> list[Any]:
    try:
        from serial.tools import list_ports
    except ImportError:
        return []
    return list(list_ports.comports())


def classify_ports(ports: list[Any]) -> dict[str, Any]:
    cdc = [port for port in ports if (port.vid, port.pid) == (0x1209, 0x316d)]
    if any((p.vid, p.pid) == (0x1209, 0x316e) for p in ports):
        import runpy
        roles = runpy.run_path(str(ROOT / "scripts/nx769j_console_port.py"))
        cdc.extend(p for p in roles["paired_ports"](ports) if roles["dual_interface"](p) == 0)
    edl = [port for port in ports if (port.vid, port.pid) == (0x05c6, 0x9008)]
    if edl:
        state = "9008"
    elif cdc:
        state = "cdc"
    else:
        state = "none"
    return {
        "state": state,
        "cdc": [{"device": port.device, "location": port.location, "description": port.description} for port in cdc],
        "edl": [{"device": port.device, "location": port.location, "description": port.description} for port in edl],
    }


def normalize_usb_location(value: Any) -> str:
    return str(value or "").split(":", 1)[0]


def expected_device_location(config: dict[str, Any]) -> str:
    value = normalize_usb_location(config.get("device", {}).get("expected_location"))
    if not value:
        raise PipelineError("device.expected_location must be configured")
    return value


def ports_at_expected_location(config: dict[str, Any], status: dict[str, Any],
                               kind: str) -> list[dict[str, Any]]:
    expected = expected_device_location(config)
    return [port for port in status.get("serial", {}).get(kind, [])
            if normalize_usb_location(port.get("location")) == expected]


def command_output(name: str, command: Sequence[str], timeout: int = 10) -> dict[str, Any]:
    executable = shutil.which(name)
    if not executable:
        return {"available": False, "output": ""}
    try:
        result = run([executable, *command], timeout=timeout)
        return {"available": True, "returncode": result.returncode,
                "output": (result.stdout + result.stderr).strip()}
    except Exception as error:
        return {"available": True, "error": str(error)}


def parse_adb_devices(output: str) -> list[dict[str, str]]:
    devices = []
    for line in output.splitlines()[1:]:
        fields = line.split()
        if len(fields) >= 2 and fields[1] in {"device", "offline", "unauthorized", "recovery", "sideload"}:
            devices.append({"serial": fields[0], "state": fields[1], "raw": line})
    return devices


def device_status(config: dict[str, Any]) -> dict[str, Any]:
    serial = classify_ports(serial_ports())
    adb = command_output("adb", ["devices", "-l"])
    fastboot = command_output("fastboot", ["devices"])
    state = serial["state"]
    adb_devices = parse_adb_devices(adb.get("output", "")) if adb.get("returncode") == 0 else []
    online_adb = [device for device in adb_devices if device["state"] == "device"]
    if state == "none" and len(online_adb) == 1:
        state = "adb"
    elif state == "none" and len(online_adb) > 1:
        state = "adb-ambiguous"
    if state == "none" and fastboot.get("returncode") == 0 and fastboot.get("output"):
        if any(line.strip() for line in fastboot["output"].splitlines()):
            state = "fastboot"
    return {"serial": serial, "adb": adb, "adb_devices": adb_devices, "fastboot": fastboot,
            "state": state, "captured_utc": utc_now()}


def doctor(config: dict[str, Any], state: dict[str, Any]) -> dict[str, Any]:
    report: dict[str, Any] = {"captured_utc": utc_now()}
    try:
        report["git"] = {"head": git("rev-parse", "HEAD"), "branch": git("branch", "--show-current"),
                         "dirty": bool(git("status", "--porcelain"))}
    except Exception as error:
        report["git"] = {"error": str(error)}
    usage = shutil.disk_usage(config["paths"]["build_root"])
    report["disk"] = {"root": config["paths"]["build_root"], "free_bytes": usage.free,
                      "total_bytes": usage.total}
    wsl_distro = config.get("tools", {}).get("wsl_distro", "Ubuntu-24.04")
    wsl = run(["wsl.exe", "-d", wsl_distro, "--", "bash", "-lc", "uname -srm"], timeout=20)
    report["wsl"] = {"ok": wsl.returncode == 0, "output": (wsl.stdout + wsl.stderr).strip()}
    host = config["tools"]["mac_host"]
    port = str(config["tools"]["mac_port"])
    user = config["tools"]["mac_user"]
    identity = str(config.get("tools", {}).get("mac_identity_file", "")).strip()
    identity_args = ["-i", identity] if identity else []
    mac = run(["ssh", *identity_args, "-p", port, "-o", "BatchMode=yes",
               "-o", "StrictHostKeyChecking=accept-new", f"{user}@{host}",
               "export PATH=/usr/bin:/bin:/usr/sbin:/sbin; sw_vers -productVersion; "
               "xcrun --sdk iphoneos --show-sdk-path"], timeout=20)
    report["mac"] = {"ok": mac.returncode == 0, "output": (mac.stdout + mac.stderr).strip()}
    report["device"] = device_status(config)
    passed = bool(report.get("git", {}).get("head")) and report["wsl"]["ok"] and report["mac"]["ok"]
    update_state(config, state, stage="doctor", status="passed" if passed else "failed",
                 device_state=report["device"]["state"], doctor=report,
                 failed_gate=None if passed else "doctor",
                 next_action=None if passed else "repair host tool or device channel")
    return report


def _request_edl(config: dict[str, Any], state: dict[str, Any]) -> int:
    expected = expected_device_location(config)
    status = device_status(config)
    if status["state"] == "9008":
        ports = ports_at_expected_location(config, status, "edl")
        if len(ports) != 1:
            update_state(config, state, stage="edl", status="failed", device_state="9008",
                         failed_gate="edl-unexpected-location",
                         next_action=f"move EDL to USB {expected}")
            print(json.dumps(status, indent=2))
            return 1
        update_state(config, state, device_state="9008", stage="edl", status="passed",
                     failed_gate=None, next_action="ready to flash or wait")
        print(f"device already in 9008 at USB {expected}")
        return 0
    if status["state"] == "cdc":
        ports = ports_at_expected_location(config, status, "cdc")
        if len(ports) != 1:
            update_state(config, state, stage="edl", status="failed", device_state="cdc",
                         failed_gate="edl-cdc-unexpected-location",
                         next_action=f"connect CDC to USB {expected}")
            print(json.dumps(status, indent=2))
            return 1
        port = ports[0]["device"]
        result = execute_logged(config, state, name="request-edl", kind="device", runner="windows",
                                command=[sys.executable, "-B", str(ROOT / "scripts/request-nx769j-edl.py"),
                                         "--port", port], timeout=90)
        final = device_status(config)
        final_ports = ports_at_expected_location(config, final, "edl")
        ok = result.returncode == 0 and final["state"] == "9008" and len(final_ports) == 1
        failed_gate = None
        if not ok:
            failed_gate = "request-edl" if result.returncode else "edl-unexpected-location"
        update_state(config, state, stage="edl", status="passed" if ok else "failed",
                     device_state=final["state"], failed_gate=failed_gate,
                     next_action=None if ok else f"inspect request-edl log and require EDL at USB {expected}")
        return 0 if ok else 1
    if status["state"] == "adb" and config.get("device", {}).get("adb_reboot_edl", False):
        online = [device for device in status.get("adb_devices", []) if device.get("state") == "device"]
        if len(online) != 1:
            update_state(config, state, stage="edl", status="failed", device_state=status["state"],
                         failed_gate="edl-adb-not-unique", next_action="leave exactly one ADB device online")
            return 1
        result = execute_logged(config, state, name="adb-reboot-edl", kind="device", runner="windows",
                                command=["adb", "-s", online[0]["serial"], "reboot", "edl"], timeout=30)
        final = status
        deadline = time.monotonic() + 60
        while result.returncode == 0 and time.monotonic() < deadline:
            final = device_status(config)
            if final["state"] == "9008" and len(ports_at_expected_location(config, final, "edl")) == 1:
                break
            time.sleep(0.5)
        ok = (result.returncode == 0 and final["state"] == "9008"
              and len(ports_at_expected_location(config, final, "edl")) == 1)
        update_state(config, state, stage="edl", status="passed" if ok else "failed",
                     device_state=final["state"],
                     failed_gate=None if ok else "adb-reboot-edl",
                     next_action=None if ok else f"require 05c6:9008 at USB {expected}")
        return 0 if ok else 1
    update_state(config, state, stage="edl", status="failed", device_state=status["state"],
                 failed_gate="edl-device-unavailable",
                 next_action=f"connect CDC or EDL at USB {expected}")
    print(json.dumps(status, indent=2))
    return 1

def request_edl(config: dict[str, Any], state: dict[str, Any]) -> int:
    with device_operation_lock(config, f"edl-{state['release']}"):
        return _request_edl(config, state)


def _archive_existing_capture(raw: Path) -> Path | None:
    if not raw.is_file():
        return None
    archive = raw.parent / "archive"
    archive.mkdir(parents=True, exist_ok=True)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = archive / f"cdc-{stamp}.raw"
    sequence = 1
    while target.exists():
        target = archive / f"cdc-{stamp}-{sequence}.raw"
        sequence += 1
    os.replace(raw, target)
    return target


def _failed_capture_path(staged: Path) -> Path | None:
    if not staged.is_file():
        return None
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    target = staged.with_name(f"cdc-failed-{stamp}.raw")
    os.replace(staged, target)
    return target


def _capture(config: dict[str, Any], state: dict[str, Any], seconds: int) -> int:
    max_seconds = int(config.get("device", {}).get("capture_max_seconds", 86400))
    max_bytes = int(config.get("device", {}).get("capture_max_bytes", 536870912))
    if seconds <= 0 or seconds > max_seconds:
        update_state(config, state, stage="capture", status="failed",
                     failed_gate="capture-duration-limit",
                     next_action=f"choose 1 to {max_seconds} capture seconds")
        print(json.dumps({"capture": None, "status": "failed", "error": "duration limit"},
                         indent=2))
        return 1
    previous_signatures = state.get("capture", {}).get("signatures", {})
    directory, _ = release_paths(config, state["release"])
    raw = directory / "logs" / "cdc.raw"
    raw.parent.mkdir(parents=True, exist_ok=True)
    try:
        archived = _archive_existing_capture(raw)
    except OSError as error:
        update_state(config, state, stage="capture", status="failed",
                     failed_gate="capture-archive",
                     next_action="preserve or move logs/cdc.raw before retrying")
        raise PipelineError(f"cannot archive prior CDC capture: {error}") from error

    status = device_status(config)
    if status["state"] != "cdc":
        update_state(config, state, stage="capture", status="failed", device_state=status["state"],
                     capture={"status": "failed", "current": False, "raw": None,
                              "bytes": 0, "archived_previous": str(archived) if archived else None},
                     failed_gate="capture-device-unavailable",
                     next_action="boot XNU and obtain 1209:316d CDC")
        print(json.dumps(status, indent=2))
        return 1
    ports = ports_at_expected_location(config, status, "cdc")
    if len(ports) != 1:
        expected = expected_device_location(config)
        update_state(config, state, stage="capture", status="failed", device_state="cdc",
                     capture={"status": "failed", "current": False, "raw": None,
                              "bytes": 0, "archived_previous": str(archived) if archived else None},
                     failed_gate="capture-unexpected-location",
                     next_action=f"move CDC to USB {expected}")
        print(json.dumps(status, indent=2))
        return 1

    port = ports[0]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    staged = raw.with_name(f".cdc-{stamp}-{os.getpid()}.raw")
    command = [sys.executable, "-B", "-X", "utf8", "-u", str(ROOT / "scripts/probe-usb-console.py"),
               "--usb-id", "1209:316d", "--build", "24A446", "--early", "--seconds", str(seconds),
               "--max-bytes", str(max_bytes), "--out", str(staged),
               "--location", normalize_usb_location(port.get("location"))]
    try:
        result = execute_logged(config, state, name="capture", kind="device", runner="windows",
                                command=command, timeout=seconds + 120)
    except PipelineError:
        failed_raw = _failed_capture_path(staged)
        update_state(config, state, stage="capture", status="failed", device_state=status["state"],
                     capture={"status": "failed", "current": False,
                              "raw": str(failed_raw) if failed_raw else None,
                              "bytes": failed_raw.stat().st_size if failed_raw else 0,
                              "archived_previous": str(archived) if archived else None},
                     failed_gate="capture-command",
                     next_action="inspect capture log and partial evidence")
        raise

    ok = result.returncode == 0 and staged.is_file() and staged.stat().st_size > 0
    unexpected_current = None
    if ok:
        os.replace(staged, raw)
        captured = raw
    else:
        captured = _failed_capture_path(staged)
        if raw.is_file():
            unexpected_current = _archive_existing_capture(raw)
    summary = summarize_capture(captured) if captured else {"missing": str(staged)}
    delta = signature_delta(previous_signatures.get("signature_counts", {}),
                            summary.get("signature_counts", {}))
    boot_evidence = bool(summary.get("groups", {}).get("boot"))
    capture_state = {
        "status": "passed" if ok else "failed",
        "current": ok,
        "raw": str(raw) if ok else (str(captured) if captured else None),
        "bytes": captured.stat().st_size if captured else 0,
        "sha256": summary.get("sha256"),
        "signatures": summary,
        "delta": delta,
        "boot_evidence": boot_evidence,
        "archived_previous": str(archived) if archived else None,
        "unexpected_current_archived": str(unexpected_current) if unexpected_current else None,
    }
    good = bool(ok and boot_evidence and state.get("candidate_sha256"))
    update_state(config, state, stage="capture", status="passed" if ok else "failed",
                 capture=capture_state, device_state=status["state"],
                 last_good_release=state["release"] if good else state.get("last_good_release"),
                 last_good={"release": state["release"], "candidate_sha256": state.get("candidate_sha256"),
                            "capture_sha256": capture_state.get("sha256"),
                            "captured_utc": utc_now()} if good else state.get("last_good"),
                 failed_gate=None if ok else "capture-output",
                 next_action="run report or request EDL" if ok else "inspect capture log and retain partial evidence")
    write_summary(config, state)
    print(json.dumps({"capture": capture_state["raw"], "status": state["status"],
                      "bytes": capture_state["bytes"]}, indent=2))
    return 0 if ok else 1


def capture(config: dict[str, Any], state: dict[str, Any], seconds: int) -> int:
    with device_operation_lock(config, f"capture-{state['release']}"):
        return _capture(config, state, seconds)


def adopt_capture(config: dict[str, Any], state: dict[str, Any], source: Path) -> int:
    previous_signatures = state.get("capture", {}).get("signatures", {})
    source = source.expanduser().resolve()
    configured_roots = config.get("device", {}).get("capture_import_roots")
    if configured_roots:
        roots = [Path(value).expanduser().resolve() for value in configured_roots]
    else:
        roots = [Path(config["paths"][key]).expanduser().resolve()
                 for key in ("build_root", "candidate_root", "release_root")]
    if not any(source.is_relative_to(root) for root in roots):
        raise PipelineError(f"capture import is outside configured roots: {source}")
    if not source.is_file():
        raise PipelineError(f"capture import is missing: {source}")
    source_size = source.stat().st_size
    max_bytes = int(config.get("device", {}).get("capture_import_max_bytes", 512 * 1024 * 1024))
    if source_size <= 0:
        raise PipelineError("capture import is empty")
    if source_size > max_bytes:
        raise PipelineError(f"capture import exceeds {max_bytes} bytes")
    directory, _ = release_paths(config, state["release"])
    raw = (directory / "logs" / "cdc.raw").resolve()
    if source == raw:
        raise PipelineError("capture import source is already the release-owned cdc.raw")
    raw.parent.mkdir(parents=True, exist_ok=True)
    archived = _archive_existing_capture(raw)
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    staged = raw.with_name(f".cdc-import-{stamp}-{os.getpid()}.raw")
    try:
        with source.open("rb") as incoming, staged.open("xb") as outgoing:
            remaining = source_size
            while remaining:
                block = incoming.read(min(1024 * 1024, remaining))
                if not block:
                    break
                outgoing.write(block)
                remaining -= len(block)
        if staged.stat().st_size != source_size:
            raise PipelineError("capture changed or became incomplete during import")
        os.replace(staged, raw)
    except Exception:
        staged.unlink(missing_ok=True)
        raise
    digest = sha256(raw)
    summary = summarize_capture(raw)
    delta = signature_delta(previous_signatures.get("signature_counts", {}),
                            summary.get("signature_counts", {}))
    boot_evidence = bool(summary.get("groups", {}).get("boot"))
    capture_state = {
        "status": "passed",
        "current": True,
        "raw": str(raw),
        "bytes": raw.stat().st_size,
        "sha256": digest,
        "signatures": summary,
        "delta": delta,
        "boot_evidence": boot_evidence,
        "archived_previous": str(archived) if archived else None,
        "origin": {
            "kind": "imported",
            "source": str(source),
            "source_bytes_at_start": source_size,
            "imported_utc": utc_now(),
        },
    }
    good = bool(boot_evidence and state.get("candidate_sha256"))
    update_state(config, state, stage="capture", status="passed", capture=capture_state,
                 last_good_release=state["release"] if good else state.get("last_good_release"),
                 last_good={"release": state["release"], "candidate_sha256": state.get("candidate_sha256"),
                            "capture_sha256": digest, "captured_utc": utc_now()} if good else state.get("last_good"),
                 failed_gate=None, next_action="run report or inspect fixed evidence groups")
    print(json.dumps({"capture": str(raw), "status": "passed", "bytes": capture_state["bytes"],
                      "sha256": digest}, indent=2))
    return 0


def split_log_fragments(raw_line: str) -> list[str]:
    line = raw_line.rstrip("\r\n")
    fragments = re.split(
        r"(?=\[\s*\d+(?:\.\d+)?\]\s*:\s*|/usr/|/System/|Sandbox:|NX769J\s+)",
        line,
    )
    return [fragment for fragment in fragments if fragment]


def normalize_log_signature(line: str) -> str:
    value = re.sub(r"^\s*\[\s*\d+(?:\.\d+)?\]\s*:\s*", "", line)
    value = re.sub(r"0x[0-9A-Fa-f]+", "0x#", value)
    value = re.sub(r"\b[0-9A-Fa-f]{12,}\b", "<hex>", value)
    value = re.sub(r"(?<![A-Za-z])[-+]?\d+(?:\.\d+)?", "#", value)
    return re.sub(r"\s+", " ", value).strip()[:1000]


def signature_delta(previous: dict[str, Any],
                    current: dict[str, Any]) -> dict[str, Any]:
    previous_groups = previous if isinstance(previous, dict) else {}
    current_groups = current if isinstance(current, dict) else {}
    result: dict[str, Any] = {"available": bool(previous_groups), "groups": {}}
    for group in sorted(set(previous_groups) | set(current_groups)):
        old_rows = previous_groups.get(group, [])
        new_rows = current_groups.get(group, [])
        old = {str(row.get("signature")): row for row in old_rows if isinstance(row, dict)}
        new = {str(row.get("signature")): row for row in new_rows if isinstance(row, dict)}
        changes = []
        for signature in sorted(set(old) | set(new)):
            old_count = int(old.get(signature, {}).get("count", 0))
            new_count = int(new.get(signature, {}).get("count", 0))
            if old_count == new_count:
                continue
            changes.append({
                "signature": signature,
                "previous_count": old_count,
                "current_count": new_count,
                "count_delta": new_count - old_count,
                "added": signature not in old,
                "removed": signature not in new,
                "line": (new.get(signature) or old.get(signature) or {}).get("line", ""),
            })
        changes.sort(key=lambda row: (abs(row["count_delta"]), row["signature"]), reverse=True)
        if changes:
            result["groups"][group] = changes[:20]
    return result


def line_matches_group(group: str, line: str) -> bool:
    if group == "failure":
        if re.search(r"(?<![A-Za-z0-9_])panic\(", line, re.IGNORECASE):
            return True
        if re.search(r"\b(?:errors|failures|integrity|timeouts)\s*=\s*[1-9]\d*", line,
                     re.IGNORECASE):
            return True
        if re.search(r"\b(?:err|error)\s*=\s*-?[1-9]\d*", line, re.IGNORECASE):
            return True
        if re.search(r"\bfail\s*=", line, re.IGNORECASE):
            return True
        patterns = tuple(pattern for pattern in PATTERNS[group] if pattern.lower() != "panic(")
    else:
        patterns = PATTERNS[group]
    lowered = line.lower()
    return any(pattern.lower() in lowered for pattern in patterns)


def summarize_capture(path: Path, limit: int = 10) -> dict[str, Any]:
    if not path.is_file():
        return {"missing": str(path)}
    history: dict[str, dict[str, dict[str, Any]]] = {group: {} for group in PATTERNS}
    max_unique = max(64, max(1, limit) * 32)
    counts = {
        "panic": 0,
        "gop_swaps": 0,
        "gop_errors": 0,
        "ufs_failures": 0,
        "ufs_integrity": 0,
    }
    with path.open("r", encoding="utf-8", errors="replace") as stream:
        for raw_line in stream:
            for line in split_log_fragments(raw_line):
                for group in PATTERNS:
                    if line_matches_group(group, line):
                        signature = normalize_log_signature(line)
                        entries = history[group]
                        previous = entries.pop(signature, None)
                        entries[signature] = {
                            "count": (previous["count"] if previous else 0) + 1,
                            "line": line[-2000:],
                        }
                        if len(entries) > max_unique:
                            entries.pop(next(iter(entries)))
                counts["panic"] += len(re.findall(r"(?<![A-Za-z0-9_])panic\(", line,
                                                   re.IGNORECASE))
                for match in re.finditer(r"GOP totals swaps=(\d+)", line, re.IGNORECASE):
                    counts["gop_swaps"] = max(counts["gop_swaps"], int(match.group(1)))
                for match in re.finditer(r"GOP totals .*?errors=(\d+)", line, re.IGNORECASE):
                    counts["gop_errors"] = max(counts["gop_errors"], int(match.group(1)))
                for match in re.finditer(r"failures=(\d+)", line, re.IGNORECASE):
                    counts["ufs_failures"] = max(counts["ufs_failures"], int(match.group(1)))
                for match in re.finditer(r"integrity=(\d+)", line, re.IGNORECASE):
                    counts["ufs_integrity"] = max(counts["ufs_integrity"], int(match.group(1)))
    groups: dict[str, list[str]] = {}
    signature_counts: dict[str, list[dict[str, Any]]] = {}
    for group, entries in history.items():
        selected = list(entries.items())[-max(1, limit):]
        groups[group] = [entry["line"] for _, entry in selected]
        signature_counts[group] = [
            {"signature": signature, "count": entry["count"], "line": entry["line"]}
            for signature, entry in selected
        ]
    return {
        "bytes": path.stat().st_size,
        "sha256": sha256(path),
        "groups": groups,
        "signature_counts": signature_counts,
        "counts": counts,
    }


def query_evidence(config: dict[str, Any], state: dict[str, Any], group: str,
                   lines: int = 20) -> dict[str, Any]:
    canonical = EVIDENCE_ALIASES.get(group.lower())
    if canonical is None:
        raise PipelineError(f"unknown evidence group: {group}")
    if lines < 1 or lines > 200:
        raise PipelineError("evidence --lines must be between 1 and 200")
    capture_state = state.get("capture", {})
    if capture_state.get("current") is not True:
        raise PipelineError("release has no current successful CDC capture")
    directory, _ = release_paths(config, state["release"])
    expected = (directory / "logs" / "cdc.raw").resolve()
    recorded_text = capture_state.get("raw")
    if not recorded_text:
        raise PipelineError("current capture has no recorded raw path")
    recorded = Path(recorded_text).resolve()
    if recorded != expected:
        raise PipelineError("current capture path does not match the release-owned cdc.raw")
    if not expected.is_file():
        raise PipelineError(f"capture file is missing: {expected}")
    stored_counts = capture_state.get("signatures", {}).get("signature_counts", {})
    stored_rows = stored_counts.get(canonical, []) if isinstance(stored_counts, dict) else []
    if stored_rows:
        selected_rows = stored_rows[-lines:]
        return {
            "release": state["release"],
            "group": canonical,
            "requested_alias": group,
            "path": str(expected),
            "bytes": capture_state.get("bytes", expected.stat().st_size),
            "sha256": capture_state.get("sha256") or sha256(expected),
            "lines": [str(row.get("line", "")) for row in selected_rows],
            "occurrences": selected_rows,
            "source": "state-cache",
        }
    entries: dict[str, dict[str, Any]] = {}
    max_unique = max(64, lines * 32)
    with expected.open("r", encoding="utf-8", errors="replace") as stream:
        for raw_line in stream:
            for line in split_log_fragments(raw_line):
                if line_matches_group(canonical, line):
                    signature = normalize_log_signature(line)
                    previous = entries.pop(signature, None)
                    entries[signature] = {
                        "count": (previous["count"] if previous else 0) + 1,
                        "line": line[-2000:],
                    }
                    if len(entries) > max_unique:
                        entries.pop(next(iter(entries)))
    selected = list(entries.items())[-lines:]
    return {
        "release": state["release"],
        "group": canonical,
        "requested_alias": group,
        "path": str(expected),
        "bytes": expected.stat().st_size,
        "sha256": sha256(expected),
        "lines": [entry["line"] for _, entry in selected],
        "occurrences": [
            {"signature": signature, "count": entry["count"], "line": entry["line"]}
            for signature, entry in selected
        ],
        "source": "scan",
    }


def write_summary(config: dict[str, Any], state: dict[str, Any]) -> Path:
    directory, _ = release_paths(config, state["release"])
    path = directory / "summary.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    signatures = state.get("capture", {}).get("signatures", {})
    groups = signatures.get("groups", {}) if isinstance(signatures, dict) else {}
    lines = [
        f"# {state['release']}",
        "",
        f"- stage: `{state.get('stage')}`",
        f"- status: `{state.get('status')}`",
        f"- source: `{state.get('source_head')}` dirty={state.get('dirty')}",
        f"- candidate: `{state.get('candidate_sha256')}`",
        f"- device: `{state.get('device_state')}`",
        f"- artifacts: measured={len(state.get('artifacts', []))} failed={len(state.get('artifact_errors', []))}",
        f"- last good: `{state.get('last_good_release')}`",
        f"- failed gate: `{state.get('failed_gate')}`",
        f"- next action: {state.get('next_action') or 'none'}",
    ]
    symptom = state.get("current_symptom")
    if isinstance(symptom, dict) and symptom.get("name"):
        lines.append(f"- symptom: `{symptom['name']}` {symptom.get('note', '')}".rstrip())
    for group in ("boot", "failure", "display", "ufs", "gpu", "battery", "camera", "wifi", "storage"):
        items = groups.get(group, [])
        if items:
            lines += ["", f"## {group}", "```text", *items[-3:], "```"]
    delta_rows = state.get("capture", {}).get("delta", {}).get("groups", {}).get("failure", [])
    if delta_rows:
        lines += ["", "## failure changes", "```text"]
        for row in delta_rows[:10]:
            lines.append(f"{row['signature']}: {row['previous_count']} -> {row['current_count']}")
        lines.append("```")
    artifact_errors = state.get("artifact_errors", [])
    if artifact_errors:
        lines += ["", "## artifact failures", "```text",
                  *[str(item)[-1000:] for item in artifact_errors[:20]], "```"]
    atomic_text(path, "\n".join(lines) + "\n")
    return path


def _file_identity(path: Path) -> tuple[int, int, str] | None:
    if not path.is_file():
        return None
    stat = path.stat()
    return stat.st_mtime_ns, stat.st_size, sha256(path)


def _install_report_path(config: dict[str, Any], root: Path) -> Path:
    relative = Path(str(config.get("device", {}).get("install_report", "handset-1/record.json")))
    if relative.is_absolute():
        raise PipelineError("device.install_report must be relative to the candidate")
    resolved_root = root.resolve()
    report = (resolved_root / relative).resolve()
    try:
        report.relative_to(resolved_root)
    except ValueError as error:
        raise PipelineError("installer report escaped the candidate directory") from error
    return report


def installer_proof_errors(report: dict[str, Any], *, image_sha256: str,
                           expected_location: str) -> list[str]:
    errors = []
    if report.get("verified") is not True:
        errors.append("verified is not true")
    if report.get("failed"):
        errors.append("report marks the install failed")
    if normalize_usb_location(report.get("location")) != expected_location:
        errors.append("installer USB location mismatch")
    if report.get("candidate_expected") != image_sha256:
        errors.append("candidate hash mismatch")
    if report.get("install_readback") != image_sha256:
        errors.append("boot_a readback hash mismatch")
    for actual, expected, label in (
        ("backup_actual", "backup_expected", "backup"),
        ("recovery_actual", "recovery_expected", "recovery"),
        ("gpt_after", "geometry_expected", "GPT"),
    ):
        if not report.get(actual) or not report.get(expected):
            errors.append(f"missing {label} proof")
        elif report[actual] != report[expected]:
            errors.append(f"{label} proof mismatch")
    if report.get("recovery_after") and report.get("recovery_after") != report.get("recovery_expected"):
        errors.append("recovery after proof mismatch")
    return errors


def preflight_candidate(config: dict[str, Any], root: Path) -> dict[str, Any]:
    image = root / "boot.img"
    if not image.is_file():
        raise PipelineError(f"candidate lacks boot.img: {root}")
    installer = candidate_installer(root)
    image_bytes = image.stat().st_size
    settings = config.get("device", {})
    require_android = bool(settings.get("require_android_v4", True))
    expected_bytes = int(settings.get("boot_image_bytes", 100663296))
    expected_header_version = int(settings.get("boot_header_version", 4))
    expected_header_size = int(settings.get("boot_header_size", 1584))
    if require_android:
        if image_bytes != expected_bytes:
            raise PipelineError(f"candidate size {image_bytes} != {expected_bytes}")
        header = image.read_bytes()[:64]
        if len(header) < 44 or header[:8] != b"ANDROID!":
            raise PipelineError("candidate lacks an Android boot header")
        header_size = struct.unpack_from("<I", header, 20)[0]
        header_version = struct.unpack_from("<I", header, 40)[0]
        if header_size != expected_header_size:
            raise PipelineError(f"candidate header size {header_size} != {expected_header_size}")
        if header_version != expected_header_version:
            raise PipelineError(
                f"candidate header version {header_version} != {expected_header_version}"
            )
    avbtool = str(config.get("tools", {}).get("avbtool", "")).strip()
    if avbtool:
        completed = run([sys.executable, "-B", avbtool, "verify_image", "--image", str(image)],
                        timeout=180)
        if completed.returncode:
            detail = (completed.stderr or completed.stdout).strip()
            raise PipelineError(f"candidate AVB verification failed: {detail}")
    return {
        "image": image,
        "installer": installer,
        "image_bytes": image_bytes,
        "image_sha256": sha256(image),
        "installer_bytes": installer.stat().st_size,
        "installer_sha256": sha256(installer),
        "require_android_v4": require_android,
    }


def run_preflight(config: dict[str, Any], state: dict[str, Any], candidate: str) -> int:
    root = candidate_paths(config, candidate)
    try:
        result = preflight_candidate(config, root)
    except PipelineError as error:
        update_state(config, state, stage="preflight", status="failed",
                     failed_gate="candidate-preflight",
                     candidate_preflight={"status": "failed", "candidate": candidate,
                                          "error": str(error)},
                     next_action="fix the candidate before entering EDL")
        print(json.dumps({"candidate": candidate, "passed": False, "errors": [str(error)]},
                         indent=2))
        return 1
    update_state(config, state, stage="preflight", status="passed",
                 candidate_image=str(result["image"]), candidate_sha256=result["image_sha256"],
                 candidate_preflight={"status": "passed", "candidate": candidate,
                                      **{key: value for key, value in result.items()
                                         if key not in ("image", "installer")},
                                      "image": str(result["image"]),
                                      "installer": str(result["installer"])},
                 failed_gate=None, next_action="enter EDL at the fixed USB location")
    print(json.dumps({"candidate": candidate, "passed": True,
                      "image_sha256": result["image_sha256"],
                      "installer": str(result["installer"])}, indent=2))
    return 0


def profile_candidate(config: dict[str, Any], profile_name: str) -> str:
    selected = profile(config, profile_name)
    return validate_candidate(str(selected.get("candidate", profile_name)))


INSTALL_PROOF_FILES = {
    "backup_actual": Path("backup/boot-before.img"),
    "recovery_actual": Path("recovery-readback/recovery.img"),
    "install_readback": Path("install-readback/boot-after.img"),
    "geometry_expected": Path("geometry/gpt4.bin"),
    "gpt_after": Path("gpt-after/gpt4-after.bin"),
    "recovery_after": Path("recovery-after/recovery-after.img"),
}


def installer_artifact_proof_errors(root: Path, report: dict[str, Any]) -> list[str]:
    errors = []
    for field, relative in INSTALL_PROOF_FILES.items():
        expected = report.get(field)
        path = root / relative
        if not expected:
            errors.append(f"missing {field} report hash")
            continue
        if not path.is_file():
            errors.append(f"missing {field} proof file")
            continue
        if sha256(path) != expected:
            errors.append(f"{field} proof file hash mismatch")
    return errors


def _iterate_preflight(config: dict[str, Any], state: dict[str, Any], profile_name: str) -> int:
    return run_preflight(config, state, profile_candidate(config, profile_name))


def _flash(config: dict[str, Any], state: dict[str, Any], candidate: str, slot: str) -> int:
    if slot != "boot_a":
        raise PipelineError("only slot boot_a is supported")
    root = candidate_paths(config, candidate)
    try:
        preflight = preflight_candidate(config, root)
    except PipelineError as error:
        update_state(config, state, stage="flash", status="failed",
                     failed_gate="candidate-preflight",
                     candidate_preflight={"status": "failed", "error": str(error),
                                          "candidate": str(root)},
                     next_action="fix the candidate image or installer before touching EDL")
        print(json.dumps({"release": state["release"], "candidate": candidate,
                          "passed": False, "errors": [str(error)]}, indent=2))
        return 1
    install = preflight["installer"]
    image = preflight["image"]
    image_hash = preflight["image_sha256"]
    installer_hash = preflight["installer_sha256"]
    report_path = _install_report_path(config, root)
    report_before = _file_identity(report_path)
    expected = expected_device_location(config)
    update_state(config, state, stage="preflight", status="passed",
                 candidate_image=str(image), candidate_sha256=image_hash,
                 candidate_preflight={"status": "passed", **{key: value for key, value in preflight.items()
                                                              if key not in ("image", "installer")},
                                      "image": str(image), "installer": str(install)},
                 failed_gate=None, next_action="enter EDL at the fixed USB location")

    status = device_status(config)
    if status["state"] != "9008":
        update_state(config, state, stage="flash", status="failed", device_state=status["state"],
                     failed_gate="flash-device-not-edl", next_action=f"run edl and require USB {expected}")
        print(json.dumps(status, indent=2))
        return 1
    if len(ports_at_expected_location(config, status, "edl")) != 1:
        update_state(config, state, stage="flash", status="failed", device_state="9008",
                     failed_gate="flash-unexpected-location",
                     next_action=f"move 05c6:9008 to fixed USB {expected}")
        print(json.dumps(status, indent=2))
        return 1

    result = execute_logged(config, state, name=f"flash-{candidate}", kind="device", runner="windows",
                            command=[sys.executable, "-B", "-X", "utf8", "-u", str(install)],
                            timeout=1800)
    errors = []
    report: dict[str, Any] | None = None
    report_after = _file_identity(report_path)
    if report_after is None:
        errors.append("installer report missing")
    elif report_after == report_before:
        errors.append("installer report was not refreshed")
    else:
        try:
            loaded = json.loads(report_path.read_text(encoding="utf-8"))
            if not isinstance(loaded, dict):
                raise ValueError("report is not an object")
            report = loaded
            errors.extend(installer_proof_errors(report, image_sha256=image_hash,
                                                 expected_location=expected))
            if config.get("device", {}).get("require_installer_artifacts", True):
                errors.extend(installer_artifact_proof_errors(report_path.parent, report))
        except (OSError, ValueError, json.JSONDecodeError) as error:
            errors.append(f"installer report unreadable: {error}")
    if result.returncode:
        errors.insert(0, f"installer exited {result.returncode}")

    ok = not errors
    final = device_status(config)
    cdc_ready = final["state"] == "cdc" and len(ports_at_expected_location(config, final, "cdc")) == 1
    flash_state = {
        "report": str(report_path),
        "fresh_report": report_after is not None and report_after != report_before,
        "returncode": result.returncode,
        "installer": str(install),
        "installer_sha256": installer_hash,
        "proof_errors": errors,
        "verified": bool(report.get("verified")) if report else False,
        "install_readback": report.get("install_readback") if report else None,
    }
    update_state(config, state, candidate_image=str(image), candidate_sha256=image_hash,
                 last_flashed=candidate, last_good_release=state.get("last_good_release"),
                 flash=flash_state, stage="flash", status="passed" if ok else "failed",
                 device_state=final["state"],
                 failed_gate=None if ok else "flash-proof",
                 next_action=("capture" if cdc_ready else "wait for the expected CDC attachment") if ok
                             else "inspect installer report; recover in EDL if the write failed")
    print(json.dumps({"release": state["release"], "candidate": candidate, "passed": ok,
                      "report": str(report_path), "errors": errors}, indent=2))
    return 0 if ok else 1


def flash(config: dict[str, Any], state: dict[str, Any], candidate: str, slot: str) -> int:
    with device_operation_lock(config, f"flash-{state['release']}"):
        return _flash(config, state, candidate, slot)


def report(config: dict[str, Any], state: dict[str, Any]) -> int:
    directory, _ = release_paths(config, state["release"])
    raw = directory / "logs" / "cdc.raw"
    capture_state = state.get("capture", {})
    if capture_state.get("current") is True and capture_state.get("raw"):
        recorded = Path(capture_state["raw"]).resolve()
        if recorded == raw.resolve() and raw.is_file():
            before = json.dumps(capture_state, sort_keys=True)
            signatures = capture_state.get("signatures")
            size_matches = capture_state.get("bytes") == raw.stat().st_size
            if not isinstance(signatures, dict) or "signature_counts" not in signatures or not size_matches:
                signatures = summarize_capture(raw)
                capture_state.update({"bytes": raw.stat().st_size, "sha256": signatures.get("sha256")})
            capture_state.update({"status": "passed", "signatures": signatures})
            if json.dumps(capture_state, sort_keys=True) != before:
                write_state(config, state)
    summary = write_summary(config, state)
    print(summary.read_text(encoding="utf-8"))
    return 0


def should_recover_to_edl(failed_step: str, plan: Sequence[str]) -> bool:
    return bool(plan and plan[-1] == "edl" and failed_step in {"flash", "capture"})


def iterate_plan(*, flash: bool, to_edl: bool) -> list[str]:
    steps = ["source", "test", "build", "package"]
    if flash:
        steps.extend(["preflight", "edl", "flash", "capture"])
    if to_edl:
        steps.append("edl")
    return steps


def resolve_last_release(config: dict[str, Any]) -> str:
    release_root = Path(config["paths"]["release_root"])
    states: list[tuple[Path, dict[str, Any]]] = []
    for path in release_root.glob("*/state.json"):
        try:
            value = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, json.JSONDecodeError):
            continue
        if isinstance(value, dict):
            states.append((path, value))
    if not states:
        raise PipelineError("no releases found")
    hardware = [(path, value) for path, value in states
                if value.get("last_good_release")
                or (value.get("capture", {}).get("current") is True
                    and value.get("capture", {}).get("boot_evidence") is True
                    and bool(value.get("candidate_sha256")))]
    selected = max(hardware or states, key=lambda item: item[0].stat().st_mtime)
    return selected[1].get("release") or selected[0].parent.name


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG)
    sub = parser.add_subparsers(dest="command", required=True)
    item = sub.add_parser("doctor")
    item.add_argument("--release", required=True)
    item = sub.add_parser("source")
    item.add_argument("--release", required=True)
    sub.add_parser("device-status")
    for name in ("test", "build", "package"):
        item = sub.add_parser(name)
        item.add_argument("--profile", required=True)
        item.add_argument("--release")
    item = sub.add_parser("preflight")
    item.add_argument("--candidate", required=True)
    item.add_argument("--release")
    item = sub.add_parser("flash")
    item.add_argument("--candidate", required=True)
    item.add_argument("--slot", default="boot_a")
    item.add_argument("--release")
    item = sub.add_parser("capture")
    item.add_argument("--release", required=True)
    item.add_argument("--seconds", type=int, default=180)
    item.add_argument("--import", dest="capture_import", type=Path,
                      help="copy a stable snapshot from an existing CDC log without reopening USB")
    item = sub.add_parser("edl")
    item.add_argument("--release", required=True)
    item = sub.add_parser("report")
    item.add_argument("--release")
    item.add_argument("--last", action="store_true")
    item = sub.add_parser("evidence")
    item.add_argument("--release", required=True)
    item.add_argument("--group", required=True, choices=sorted(EVIDENCE_ALIASES))
    item.add_argument("--lines", type=int, default=20)
    item = sub.add_parser("handoff")
    item.add_argument("--release", required=True)
    item.add_argument("--path", action="append", type=Path)
    item.add_argument("--dir", type=Path)
    item = sub.add_parser("iterate")
    item.add_argument("--profile", required=True)
    item.add_argument("--flash", action="store_true")
    item.add_argument("--capture-seconds", type=int, default=180)
    item.add_argument("--to-edl", action="store_true")
    args = parser.parse_args(argv)
    config = load_config(args.config)

    if args.command == "device-status":
        print(json.dumps(device_status(config), indent=2))
        return 0

    if args.command == "report" and args.last:
        release = resolve_last_release(config)
    else:
        profile_release = None
        profile_name = getattr(args, "profile", None)
        if profile_name and profile_name in config.get("profiles", {}):
            profile_release = config["profiles"][profile_name].get("release")
        release = (getattr(args, "release", None) or profile_release or profile_name or
                   getattr(args, "candidate", None))
        if not release:
            raise PipelineError(f"{args.command} requires a release or --last")
    state = read_state(config, release)

    if args.command == "doctor":
        print(json.dumps(doctor(config, state), indent=2))
        return 0 if state["status"] == "passed" else 1
    if args.command == "source":
        print(json.dumps(source_snapshot(config, state), indent=2))
        return 0 if state["status"] == "passed" else 1
    if args.command == "test":
        return run_tests(config, state, args.profile)
    if args.command in ("build", "package"):
        return run_stages(config, state, args.profile, args.command)
    if args.command == "edl":
        return request_edl(config, state)
    if args.command == "capture":
        if args.capture_import is not None:
            return adopt_capture(config, state, args.capture_import)
        return capture(config, state, args.seconds)
    if args.command == "preflight":
        return run_preflight(config, state, args.candidate)
    if args.command == "flash":
        return flash(config, state, args.candidate, args.slot)
    if args.command == "evidence":
        print(json.dumps(query_evidence(config, state, args.group, args.lines), indent=2))
        return 0
    if args.command == "handoff":
        summary = collect_handoffs(config, state, args.path, args.dir)
        print(json.dumps(summary, indent=2))
        return 0 if summary["status"] == "passed" else 1
    if args.command == "report":
        return report(config, state)
    if args.command == "iterate":
        candidate = profile_candidate(config, args.profile)
        actions = {
            "source": lambda: source_snapshot(config, state),
            "test": lambda: run_tests(config, state, args.profile),
            "build": lambda: run_stages(config, state, args.profile, "build"),
            "package": lambda: run_stages(config, state, args.profile, "package"),
            "preflight": lambda: _iterate_preflight(config, state, args.profile),
            "edl": lambda: request_edl(config, state),
            "flash": lambda: flash(config, state, candidate, "boot_a"),
            "capture": lambda: capture(config, state, args.capture_seconds),
        }
        plan = iterate_plan(flash=args.flash, to_edl=args.to_edl)
        for index, name in enumerate(plan):
            value = actions[name]()
            if isinstance(value, int) and value:
                if should_recover_to_edl(name, plan) and index != len(plan) - 1:
                    request_edl(config, state)
                return value
        return report(config, state)
    raise PipelineError(f"unsupported command: {args.command}")


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (PipelineError, subprocess.TimeoutExpired) as error:
        print(f"nx769j-pipeline: {error}", file=sys.stderr)
        raise SystemExit(2)
