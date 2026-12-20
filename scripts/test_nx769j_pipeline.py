#!/usr/bin/env python3
"""Host checks for the NX769J release pipeline state machine."""
from __future__ import annotations

import copy
import importlib.util
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

DEVICE = Path(__file__).resolve().parents[1]


def load():
    spec = importlib.util.spec_from_file_location("nx769j_pipeline", DEVICE / "tools/nx769j_pipeline.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class PipelineTests(unittest.TestCase):
    def setUp(self):
        self.pipeline = load()
        self.config = self.pipeline.load_config()

    def temp_config(self, directory: str):
        config = copy.deepcopy(self.config)
        config["paths"]["release_root"] = str(Path(directory) / "releases")
        config["paths"]["candidate_root"] = str(Path(directory) / "candidates")
        config["device"]["capture_import_roots"] = [directory]
        config["device"]["lease_path"] = str(Path(directory) / ".device.lock")
        config["device"]["require_android_v4"] = False
        config["device"]["require_installer_artifacts"] = False
        config["tools"]["avbtool"] = ""
        return config

    def cdc_status(self, location="1-2.2"):
        return {
            "state": "cdc",
            "serial": {"state": "cdc", "cdc": [{"device": "COM20", "location": location,
                                                 "description": "CDC"}], "edl": []},
        }

    def edl_status(self, location="1-2.2"):
        return {
            "state": "9008",
            "serial": {"state": "9008", "cdc": [], "edl": [{"device": "COM10", "location": location,
                                                              "description": "EDL"}]},
        }

    def test_profiles_and_paths_are_declared(self):
        self.assertIn("host", self.config["profiles"])
        self.assertIn("r38", self.config["profiles"])
        self.assertEqual(self.config["tools"]["mac_host"], "127.0.0.1")
        self.assertEqual(self.config["tools"]["mac_port"], 5555)
        self.assertEqual(self.config["device"]["expected_location"], "1-2.2")
        self.assertEqual(self.config["device"]["install_report"], "handset-1/record.json")
        self.assertEqual(Path(self.config["paths"]["release_root"]),
                         Path(self.config["paths"]["build_root"]) / "releases")
        self.assertGreaterEqual(len(self.config["profiles"]["host"]["tests"]), 8)

    def test_r38_has_only_executable_build_stages(self):
        values = self.pipeline.context(self.config, "r38")
        stages = self.config["profiles"]["r38"]["stages"]
        self.assertEqual(values["kernel_out_wsl"], "/home/alivn/unixnu-out/r38")
        self.assertEqual(values["release_build"], "D:/Unixnu-build/out/r38")
        self.assertEqual(values["release_build_wsl"], "/mnt/d/Unixnu-build/out/r38")
        self.assertEqual(values["release_candidate"], "D:/Unixnu-build/candidates/r38")
        self.assertEqual(values["release_candidate_wsl"], "/mnt/d/Unixnu-build/candidates/r38")
        self.assertEqual([stage["kind"] for stage in stages], ["build", "build"])
        self.assertEqual([stage["name"] for stage in stages], ["configure", "kernel"])
        self.assertFalse(any(stage["kind"] == "package" for stage in stages))
        self.assertGreaterEqual(len(self.config["profiles"]["r38"].get("artifacts", [])), 8)
        self.assertEqual(self.config["profiles"]["r38"]["release"], "r38-artifacts")
        self.assertEqual(self.config["profiles"]["r38"]["candidate"], "r38-gpu")
        self.assertIn("nx769j_ios27_ram_defconfig", stages[0]["command"])

    def test_safe_release_and_candidate_paths(self):
        with self.assertRaisesRegex(self.pipeline.PipelineError, "single safe path component"):
            self.pipeline.release_paths(self.config, "../../escape")
        with self.assertRaisesRegex(self.pipeline.PipelineError, "single safe path component"):
            self.pipeline.candidate_paths(self.config, "../escape")
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            release, _ = self.pipeline.release_paths(config, "unit")
            candidate = self.pipeline.candidate_paths(config, "r38")
        self.assertEqual(release.name, "unit")
        self.assertEqual(candidate.name, "r38")

    def test_adb_offline_and_unauthorized_are_not_running_devices(self):
        def output(name, command, timeout=10):
            if name == "adb":
                return {"available": True, "returncode": 0,
                        "output": "List of devices attached\nSERIAL\toffline\nOTHER\tunauthorized"}
            return {"available": True, "returncode": 0, "output": ""}

        with patch.object(self.pipeline, "serial_ports", return_value=[]),             patch.object(self.pipeline, "command_output", side_effect=output):
            status = self.pipeline.device_status(self.config)
        self.assertEqual(status["state"], "none")
        self.assertFalse(any(device["state"] == "device" for device in status["adb_devices"]))

    def test_port_classification_prefers_edl_and_keeps_cdc(self):
        cdc = SimpleNamespace(vid=0x1209, pid=0x316D, device="COM20", location="1-2.2:1.0", description="CDC")
        edl = SimpleNamespace(vid=0x05C6, pid=0x9008, device="COM10", location="1-2.2", description="EDL")
        self.assertEqual(self.pipeline.classify_ports([cdc])["state"], "cdc")
        self.assertEqual(self.pipeline.classify_ports([edl])["state"], "9008")
        both = self.pipeline.classify_ports([cdc, edl])
        self.assertEqual(both["state"], "9008")
        self.assertEqual(both["cdc"][0]["device"], "COM20")
        status = {"serial": both}
        self.assertEqual(len(self.pipeline.ports_at_expected_location(self.config, status, "edl")), 1)

    def test_adb_edl_uses_the_unique_online_serial(self):
        adb = {"state": "adb", "serial": {"state": "none", "cdc": [], "edl": []},
               "adb_devices": [{"serial": "NX769J-SERIAL", "state": "device", "raw": "x"}],
               "adb": {"returncode": 0, "output": "List of devices attached\nNX769J-SERIAL\tdevice"}}
        edl = self.edl_status()
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            config["device"]["adb_reboot_edl"] = True
            state = self.pipeline.initial_state("adb")
            with patch.object(self.pipeline, "device_status", side_effect=[adb, edl]),                 patch.object(self.pipeline, "execute_logged",
                              return_value=subprocess.CompletedProcess([], 0)) as execute:
                result = self.pipeline.request_edl(config, state)
        self.assertEqual(result, 0)
        command = execute.call_args.kwargs["command"]
        self.assertEqual(command[:4], ["adb", "-s", "NX769J-SERIAL", "reboot"])
        self.assertEqual(command[4], "edl")

    def test_device_status_detects_fastboot_without_a_serial_port(self):
        def output(name, command, timeout=10):
            if name == "fastboot" and command == ["devices"]:
                return {"available": True, "returncode": 0, "output": "NX769J fastboot"}
            return {"available": True, "returncode": 0, "output": ""}

        with patch.object(self.pipeline, "serial_ports", return_value=[]),             patch.object(self.pipeline, "command_output", side_effect=output):
            status = self.pipeline.device_status(self.config)
        self.assertEqual(status["state"], "fastboot")

    def test_state_manifest_share_transaction_revision(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("unit")
            state["branch"] = "codex/unit"
            self.pipeline.write_state(config, state)
            directory_path, state_path = self.pipeline.release_paths(config, "unit")
            self.assertTrue(state_path.is_file())
            saved = json.loads(state_path.read_text())
            manifest = json.loads((directory_path / "manifest.json").read_text())
        self.assertEqual(saved["release"], "unit")
        self.assertEqual(manifest["branch"], "codex/unit")
        self.assertEqual(saved["revision"], manifest["revision"])
        self.assertEqual(saved["status"], manifest["status"])
        self.assertTrue(manifest["committed"])

    def test_stale_state_writer_is_rejected_inside_release_lock(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            initial = self.pipeline.initial_state("conflict")
            self.pipeline.write_state(config, initial)
            stale = json.loads(json.dumps(initial))
            current = self.pipeline.read_state(config, "conflict")
            current["status"] = "failed"
            self.pipeline.write_state(config, current)
            stale["status"] = "passed"
            with self.assertRaisesRegex(self.pipeline.PipelineError, "state revision conflict"):
                self.pipeline.write_state(config, stale)
            saved = self.pipeline.read_state(config, "conflict")
        self.assertEqual(saved["status"], "failed")

    def test_failed_final_manifest_write_never_exposes_passed_manifest(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("manifest-failure")
            state["status"] = "passed"
            real_atomic = self.pipeline.atomic_json
            calls = []

            def fail_final(path, value):
                calls.append((Path(path).name, value.get("status"), value.get("committed")))
                if len(calls) == 3:
                    raise OSError("simulated final manifest failure")
                real_atomic(path, value)

            with patch.object(self.pipeline, "atomic_json", side_effect=fail_final):
                with self.assertRaisesRegex(OSError, "simulated"):
                    self.pipeline.write_state(config, state)
            release_dir, state_path = self.pipeline.release_paths(config, "manifest-failure")
            saved = json.loads(state_path.read_text())
            manifest = json.loads((release_dir / "manifest.json").read_text())
        self.assertEqual(saved["status"], "passed")
        self.assertEqual(manifest["status"], "committing")
        self.assertFalse(manifest["committed"])
        self.assertEqual(calls[0][1], "committing")

    def test_stage_name_cannot_escape_release_logs(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.read_state(config, "escape")
            with patch.object(self.pipeline.subprocess, "Popen") as execute:
                with self.assertRaisesRegex(self.pipeline.PipelineError, "single safe path component"):
                    self.pipeline.execute_logged(config, state, name="../../../../escaped-log",
                                                 kind="build", runner="windows", command=["echo"])
            execute.assert_not_called()
            release_dir, _ = self.pipeline.release_paths(config, "escape")
            escaped_exists = (Path(directory) / "escaped-log.log").exists()
            release_exists = release_dir.is_dir()
        self.assertFalse(escaped_exists)
        self.assertTrue(release_exists)

    def test_device_operation_lease_rejects_a_concurrent_owner(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            config["device"]["lease_timeout_ms"] = 100
            with self.pipeline.device_operation_lock(config, "test-owner"):
                with self.assertRaisesRegex(self.pipeline.PipelineError, "device lease busy"):
                    with self.pipeline.device_operation_lock(config, "second-owner"):
                        pass

    def test_shell_string_commands_are_rejected_before_launch(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("shell")
            with patch.object(self.pipeline.subprocess, "Popen") as execute:
                with self.assertRaisesRegex(self.pipeline.PipelineError, "argv array"):
                    self.pipeline.execute_logged(config, state, name="shell", kind="build",
                                                 runner="wsl", command="echo unsafe")
            execute.assert_not_called()

    def test_timeout_persists_failed_stage_with_end_time(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("timeout")
            process = SimpleNamespace(pid=12345, wait=unittest.mock.Mock(
                side_effect=subprocess.TimeoutExpired(["slow"], 1)))
            with patch.object(self.pipeline.subprocess, "Popen", return_value=process),                 patch.object(self.pipeline.subprocess, "run") as terminate:
                with self.assertRaisesRegex(self.pipeline.PipelineError, "timed out"):
                    self.pipeline.execute_logged(config, state, name="slow", kind="test",
                                                 runner="windows", command=["slow"], timeout=1)
            if self.pipeline.os.name == "nt":
                terminate.assert_called_once()
            saved = self.pipeline.read_state(config, "timeout")
        self.assertEqual(saved["status"], "failed")
        self.assertEqual(saved["failed_gate"], "slow-timeout")
        self.assertEqual(saved["stages"][0]["status"], "failed")
        self.assertIsNone(saved["stages"][0]["returncode"])
        self.assertTrue(saved["stages"][0]["ended_utc"])

    def test_package_profile_with_no_applicable_stage_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            config["profiles"]["empty"] = {"stages": []}
            state = self.pipeline.initial_state("empty")
            with patch.object(self.pipeline, "execute_logged") as execute:
                result = self.pipeline.run_stages(config, state, "empty", "package")
            saved = self.pipeline.read_state(config, "empty")
        self.assertEqual(result, 1)
        execute.assert_not_called()
        self.assertEqual(saved["status"], "failed")
        self.assertEqual(saved["failed_gate"], "profile:empty:no-package-stages")

    def test_failed_capture_archives_stale_raw_and_does_not_reuse_it(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("capture")
            release_dir, _ = self.pipeline.release_paths(config, "capture")
            raw = release_dir / "logs" / "cdc.raw"
            raw.parent.mkdir(parents=True)
            raw.write_text("stale capture\n", encoding="utf-8")
            failure = subprocess.CompletedProcess(["probe"], 1, "", "")
            with patch.object(self.pipeline, "device_status", return_value=self.cdc_status()),                     patch.object(self.pipeline, "execute_logged", return_value=failure):
                result = self.pipeline.capture(config, state, 5)
            saved = self.pipeline.read_state(config, "capture")
            archived = list((release_dir / "logs" / "archive").glob("cdc-*.raw"))
            self.assertFalse(raw.exists())
            self.assertEqual(len(archived), 1)
            archived_text = archived[0].read_text(encoding="utf-8")
        self.assertEqual(result, 1)
        self.assertEqual(archived_text, "stale capture\n")
        self.assertEqual(saved["status"], "failed")
        self.assertFalse(saved["capture"]["current"])
        self.assertIsNone(saved["capture"]["raw"])
        self.assertEqual(saved["capture"]["archived_previous"], str(archived[0]))
    def test_capture_duration_limit_is_rejected_before_device_access(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            config["device"]["capture_max_seconds"] = 10
            state = self.pipeline.initial_state("capture-limit")
            with patch.object(self.pipeline, "device_status") as status:
                result = self.pipeline.capture(config, state, 11)
            status.assert_not_called()
            saved = self.pipeline.read_state(config, "capture-limit")
        self.assertEqual(result, 1)
        self.assertEqual(saved["failed_gate"], "capture-duration-limit")

    def test_capture_rejects_unexpected_cdc_location(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("capture-location")
            with patch.object(self.pipeline, "device_status", return_value=self.cdc_status("9-9.9")),                     patch.object(self.pipeline, "execute_logged") as execute:
                result = self.pipeline.capture(config, state, 5)
            saved = self.pipeline.read_state(config, "capture-location")
        self.assertEqual(result, 1)
        execute.assert_not_called()
        self.assertEqual(saved["failed_gate"], "capture-unexpected-location")

    def test_edl_rejects_unexpected_existing_location(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("edl-location")
            with patch.object(self.pipeline, "device_status", return_value=self.edl_status("9-9.9")):
                result = self.pipeline.request_edl(config, state)
            saved = self.pipeline.read_state(config, "edl-location")
        self.assertEqual(result, 1)
        self.assertEqual(saved["failed_gate"], "edl-unexpected-location")

    def test_flash_refuses_non_boot_a_without_touching_device(self):
        state = self.pipeline.initial_state("r-test")
        with self.assertRaisesRegex(self.pipeline.PipelineError, "only slot boot_a"):
            self.pipeline.flash(self.config, state, "r-test", "boot_b")

    def test_flash_refuses_traversal_candidate_before_device_access(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("flash-path")
            with patch.object(self.pipeline, "device_status") as device:
                with self.assertRaisesRegex(self.pipeline.PipelineError, "single safe path component"):
                    self.pipeline.flash(config, state, "../escape", "boot_a")
        device.assert_not_called()

    def test_candidate_preflight_checks_android_v4_before_device_access(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            config["device"].update({
                "require_android_v4": True,
                "boot_image_bytes": 100663296,
                "boot_header_version": 4,
                "boot_header_size": 1584,
            })
            root = Path(directory) / "candidates" / "preflight"
            root.mkdir(parents=True)
            image = root / "boot.img"
            with image.open("wb") as stream:
                stream.truncate(100663296)
                stream.seek(0)
                stream.write(b"ANDROID!")
                stream.seek(20)
                stream.write((1584).to_bytes(4, "little"))
                stream.seek(40)
                stream.write((4).to_bytes(4, "little"))
            (root / "install-preflight.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
            result = self.pipeline.preflight_candidate(config, root)
            image_hash = self.pipeline.sha256(image)
        self.assertEqual(result["image_sha256"], image_hash)
        self.assertEqual(result["installer"].name, "install-preflight.py")
        self.assertEqual(result["image_bytes"], 100663296)

    def test_flash_rejects_bad_candidate_without_querying_device(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            config["device"]["require_android_v4"] = True
            root = Path(directory) / "candidates" / "bad"
            root.mkdir(parents=True)
            (root / "boot.img").write_bytes(b"not Android")
            (root / "install.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
            state = self.pipeline.initial_state("bad")
            with patch.object(self.pipeline, "device_status") as status:
                result = self.pipeline.flash(config, state, "bad", "boot_a")
            status.assert_not_called()
            saved = self.pipeline.read_state(config, "bad")
        self.assertEqual(result, 1)
        self.assertEqual(saved["failed_gate"], "candidate-preflight")

    def test_candidate_installer_accepts_one_instrumented_installer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "boot.img").write_bytes(b"boot")
            (root / "install-gpu.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
            installer = self.pipeline.candidate_installer(root)
            self.assertEqual(installer.name, "install-gpu.py")
            (root / "install-data.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
            with self.assertRaisesRegex(self.pipeline.PipelineError, "multiple install"):
                self.pipeline.candidate_installer(root)

    def test_flash_rc0_without_installer_proof_fails(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            candidate = Path(config["paths"]["candidate_root"]) / "r38"
            candidate.mkdir(parents=True)
            (candidate / "boot.img").write_bytes(b"boot")
            (candidate / "install.py").write_text("raise SystemExit(0)\n", encoding="utf-8")
            state = self.pipeline.initial_state("r38")
            result_zero = subprocess.CompletedProcess(["install"], 0, "", "")
            with patch.object(self.pipeline, "device_status", return_value=self.edl_status()),                     patch.object(self.pipeline, "execute_logged", return_value=result_zero):
                result = self.pipeline.flash(config, state, "r38", "boot_a")
            saved = self.pipeline.read_state(config, "r38")
        self.assertEqual(result, 1)
        self.assertEqual(saved["status"], "failed")
        self.assertIn("installer report missing", saved["flash"]["proof_errors"])

    def test_flash_rc0_with_valid_fresh_installer_proof_passes(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            candidate = Path(config["paths"]["candidate_root"]) / "r38"
            candidate.mkdir(parents=True)
            image = candidate / "boot.img"
            image.write_bytes(b"verified boot")
            install = candidate / "install.py"
            install.write_text("raise SystemExit(0)\n", encoding="utf-8")
            report_path = candidate / "handset-1" / "record.json"
            report_path.parent.mkdir()
            image_hash = self.pipeline.sha256(image)
            state = self.pipeline.initial_state("r38")

            def write_report(*args, **kwargs):
                report_path.write_text(json.dumps({
                    "verified": True,
                    "location": "1-2.2",
                    "candidate_expected": image_hash,
                    "install_readback": image_hash,
                    "backup_actual": "backup",
                    "backup_expected": "backup",
                    "recovery_actual": "recovery",
                    "recovery_expected": "recovery",
                    "gpt_after": "gpt",
                    "geometry_expected": "gpt",
                }), encoding="utf-8")
                return subprocess.CompletedProcess(kwargs["command"], 0, "", "")

            with patch.object(self.pipeline, "device_status", side_effect=[self.edl_status(), self.cdc_status()]),                     patch.object(self.pipeline, "execute_logged", side_effect=write_report):
                result = self.pipeline.flash(config, state, "r38", "boot_a")
            saved = self.pipeline.read_state(config, "r38")
        self.assertEqual(result, 0)
        self.assertEqual(saved["status"], "passed")
        self.assertEqual(saved["last_flashed"], "r38")
        self.assertIsNone(saved["last_good_release"])
        self.assertEqual(saved["flash"]["install_readback"], image_hash)
        self.assertFalse(saved["flash"]["proof_errors"])

    def test_installer_report_is_cross_checked_against_proof_files(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            files = {
                "backup_actual": Path("backup/boot-before.img"),
                "recovery_actual": Path("recovery-readback/recovery.img"),
                "install_readback": Path("install-readback/boot-after.img"),
                "geometry_expected": Path("geometry/gpt4.bin"),
                "gpt_after": Path("gpt-after/gpt4-after.bin"),
                "recovery_after": Path("recovery-after/recovery-after.img"),
            }
            report = {}
            for field, relative in files.items():
                path = root / relative
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_bytes(field.encode("ascii"))
                report[field] = self.pipeline.sha256(path)
            self.assertEqual(self.pipeline.installer_artifact_proof_errors(root, report), [])
            (root / files["gpt_after"]).write_bytes(b"changed")
            errors = self.pipeline.installer_artifact_proof_errors(root, report)
        self.assertIn("gpt_after proof file hash mismatch", errors)

    def test_installer_proof_rejects_bad_readback(self):
        errors = self.pipeline.installer_proof_errors({
            "verified": True,
            "location": "1-2.2",
            "candidate_expected": "a" * 64,
            "install_readback": "b" * 64,
            "backup_actual": "c",
            "backup_expected": "c",
            "recovery_actual": "d",
            "recovery_expected": "d",
            "gpt_after": "e",
            "geometry_expected": "e",
        }, image_sha256="a" * 64, expected_location="1-2.2")
        self.assertIn("boot_a readback hash mismatch", errors)

    def test_artifact_gate_records_exact_hash_and_rejects_drift(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            artifact = Path(directory) / "payload.img"
            artifact.write_bytes(b"payload")
            digest = self.pipeline.sha256(artifact)
            kernel = Path(directory) / "kernel"
            kernel.write_bytes(b"kernel")
            kernel_digest = self.pipeline.sha256(kernel)
            config["profiles"]["artifact-test"] = {
                "candidate_artifact": "payload",
                "artifacts": [
                    {
                        "name": "kernel",
                        "path": str(kernel),
                        "bytes": kernel.stat().st_size,
                        "sha256": kernel_digest,
                    },
                    {
                        "name": "payload",
                        "role": "release FAT",
                        "path": str(artifact),
                        "bytes": artifact.stat().st_size,
                        "sha256": digest,
                        "depends_on": ["kernel"],
                    },
                ]
            }
            state = self.pipeline.initial_state("artifact-test")
            result = self.pipeline.validate_artifacts(config, state, "artifact-test", "package")
            saved = self.pipeline.read_state(config, "artifact-test")
        self.assertEqual(result, 0)
        payload_record = next(item for item in saved["artifacts"] if item["name"] == "payload")
        self.assertEqual(payload_record["sha256"], digest)
        self.assertEqual(saved["candidate_sha256"], digest)
        self.assertEqual(saved["status"], "passed")

        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            artifact = Path(directory) / "payload.img"
            artifact.write_bytes(b"changed")
            config["profiles"]["artifact-test"] = {
                "artifacts": [{
                    "name": "payload",
                    "path": str(artifact),
                    "bytes": 7,
                    "sha256": "0" * 64,
                }]
            }
            state = self.pipeline.initial_state("artifact-test")
            result = self.pipeline.validate_artifacts(config, state, "artifact-test", "package")
            saved = self.pipeline.read_state(config, "artifact-test")
        self.assertEqual(result, 1)
        self.assertEqual(saved["status"], "failed")
        self.assertIn("payload", saved["failed_gate"])

    def test_artifact_gate_rejects_unknown_or_cyclic_dependencies(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            first = Path(directory) / "first"
            second = Path(directory) / "second"
            first.write_bytes(b"first")
            second.write_bytes(b"second")
            config["profiles"]["artifact-test"] = {"artifacts": [
                {"name": "first", "path": str(first), "sha256": self.pipeline.sha256(first),
                 "depends_on": ["second"]},
                {"name": "second", "path": str(second), "sha256": self.pipeline.sha256(second),
                 "depends_on": ["first"]},
                {"name": "orphan", "path": str(first), "sha256": self.pipeline.sha256(first),
                 "depends_on": ["missing"]},
            ]}
            state = self.pipeline.initial_state("artifact-test")
            result = self.pipeline.validate_artifacts(config, state, "artifact-test", "package")
            saved = self.pipeline.read_state(config, "artifact-test")
        self.assertEqual(result, 1)
        self.assertEqual(saved["status"], "failed")
        joined = " ".join(saved.get("artifact_errors", []))
        self.assertIn("unknown dependency", joined)
        self.assertIn("cycle", joined)

    def test_existing_capture_can_be_adopted_without_reopening_usb(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            config["paths"]["build_root"] = directory
            source = Path(directory) / "incoming" / "cdc.raw"
            source.parent.mkdir()
            source.write_text("SpringBoard PID 30\nNX769J UFS direct=1 failures=0 integrity=0\n",
                              encoding="utf-8")
            state = self.pipeline.initial_state("adopt")
            state["candidate_sha256"] = "a" * 64
            result = self.pipeline.adopt_capture(config, state, source)
            release_dir, _ = self.pipeline.release_paths(config, "adopt")
            raw = release_dir / "logs" / "cdc.raw"
            saved = self.pipeline.read_state(config, "adopt")
            raw_exists = raw.is_file()
            source_digest = self.pipeline.sha256(source)
        self.assertEqual(result, 0)
        self.assertTrue(raw_exists)
        self.assertEqual(saved["capture"]["sha256"], source_digest)
        self.assertTrue(saved["capture"]["current"])
        self.assertTrue(saved["capture"]["boot_evidence"])
        self.assertEqual(saved["last_good_release"], "adopt")
        self.assertEqual(saved["capture"]["origin"]["kind"], "imported")

    def test_capture_summary_extracts_only_structured_evidence(self):
        sample = "\n".join([
            "ordinary noise",
            "Sandbox: DumpPanic(51) denied syscall",
            "NX769J GOP totals swaps=17 refused=0 copies=16 retired=16 blanks=1 errors=0",
            "NX769J UFS direct=1 failures=0 integrity=0[ 12.345]: NX769J UFS sample_us=2",
            "NX769J GPU cold start: status 0 phase 7",
            "NX769J GOP transfer failure=0xe00002d8 bytes=0",
            "NX769J WIFI worker files=4 error=0 result=3",
            "NX769J QBG n=1 present2=0",
        ])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cdc.raw"
            path.write_text(sample)
            summary = self.pipeline.summarize_capture(path)
        self.assertEqual(summary["counts"]["gop_swaps"], 17)
        self.assertEqual(summary["counts"]["ufs_failures"], 0)
        self.assertFalse(any("DumpPanic" in line for line in summary["groups"]["failure"]))
        self.assertTrue(any("GOP transfer failure" in line for line in summary["groups"]["failure"]))
        self.assertGreaterEqual(len(summary["groups"]["ufs"]), 2)
        self.assertFalse(any("direct=1" in line and "sample_us=2" in line
                             for line in summary["groups"]["ufs"]))
        self.assertTrue(any("GPU cold start" in line for line in summary["groups"]["gpu"]))
        self.assertTrue(any("QBG" in line for line in summary["groups"]["battery"]))
        self.assertTrue(any("WIFI worker" in line for line in summary["groups"]["wifi"]))

    def test_evidence_query_returns_only_the_requested_group_tail(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            release = self.pipeline.initial_state("evidence")
            release_dir, _ = self.pipeline.release_paths(config, "evidence")
            raw = release_dir / "logs" / "cdc.raw"
            raw.parent.mkdir(parents=True)
            raw.write_text("\n".join([
                "NX769J GPU cold start: status 0 phase 7",
                "ordinary line",
                "NX769J GPU clients opened 6 closed 3",
                "NX769J UFS direct=515677 staged=535 failures=0",
            ]), encoding="utf-8")
            release["capture"] = {"current": True, "raw": str(raw)}
            result = self.pipeline.query_evidence(config, release, "gpu", 1)
        self.assertEqual(result["group"], "gpu")
        self.assertEqual(result["lines"], ["NX769J GPU clients opened 6 closed 3"])

    def test_handoff_contract_accepts_compact_agent_record(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "gpu.json"
            path.write_text(json.dumps({
                "schema_version": 1,
                "module": "gpu",
                "status": "implemented",
                "files": [{"path": "package/gpu/GpuKernelStubs.cpp", "role": "owner grant"}],
                "tests": [{"name": "gpu-tests", "status": "passed"}],
                "builds": [],
                "risks": ["device admission unproven"],
                "suggested_finding": "GPU presenter starts but has no frame consumer",
                "suggested_evidence": ["CDC GPU cold start status 0"],
                "next_device_check": ["open Settings twice"],
            }), encoding="utf-8")
            result = self.pipeline.validate_handoff(path, max_bytes=65536)
        self.assertTrue(result["valid"], result["errors"])
        self.assertEqual(result["module"], "gpu")

    def test_handoff_contract_rejects_oversized_or_malformed_record(self):
        with tempfile.TemporaryDirectory() as directory:
            oversized = Path(directory) / "oversized.json"
            oversized.write_text("{" + " " * 200 + "}", encoding="utf-8")
            result = self.pipeline.validate_handoff(oversized, max_bytes=64)
            self.assertFalse(result["valid"])
            self.assertIn("exceeds", " ".join(result["errors"]))

            malformed = Path(directory) / "malformed.json"
            malformed.write_text(json.dumps({"module": "../gpu", "status": "implemented"}),
                                 encoding="utf-8")
            result = self.pipeline.validate_handoff(malformed, max_bytes=4096)
            self.assertFalse(result["valid"])
            self.assertIn("missing", " ".join(result["errors"]).lower())

    def test_handoff_collection_requires_explicit_inputs(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            config["handoff"]["root"] = str(Path(directory) / "handoffs")
            root = Path(config["handoff"]["root"])
            root.mkdir()
            (root / "stale.json").write_text("{}", encoding="utf-8")
            state = self.pipeline.initial_state("handoff")
            summary = self.pipeline.collect_handoffs(config, state)
        self.assertEqual(summary["status"], "failed")
        self.assertEqual(summary["selected"], 0)
        self.assertIn("explicit", " ".join(summary["root_errors"]))

    def test_iterate_without_flash_never_plans_edl_or_capture(self):
        self.assertEqual(self.pipeline.iterate_plan(flash=False, to_edl=False),
                         ["source", "test", "build", "package"])
        self.assertEqual(self.pipeline.iterate_plan(flash=True, to_edl=False),
                         ["source", "test", "build", "package", "preflight", "edl", "flash", "capture"])
        self.assertEqual(self.pipeline.iterate_plan(flash=False, to_edl=True),
                         ["source", "test", "build", "package", "edl"])

    def test_log_evidence_collapses_repeated_numeric_noise(self):
        sample = "\n".join([
            "NX769J UFS sample_us=1 copies=1 timeouts=7 failures=0 integrity=0",
            "NX769J UFS sample_us=2 copies=2 timeouts=7 failures=0 integrity=0",
            "NX769J UFS sample_us=3 copies=3 timeouts=7 failures=0 integrity=0",
        ])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "cdc.raw"
            path.write_text(sample, encoding="utf-8")
            summary = self.pipeline.summarize_capture(path, limit=8)
        self.assertEqual(len(summary["groups"]["ufs"]), 1)
        self.assertEqual(summary["signature_counts"]["ufs"][0]["count"], 3)
        self.assertIn("UFS sample_us=3", summary["signature_counts"]["ufs"][0]["line"])

    def test_signature_delta_reports_changed_error_counts(self):
        previous = {"failure": [{"signature": "panic", "count": 2, "line": "old"}]}
        current = {"failure": [{"signature": "panic", "count": 3, "line": "new"},
                               {"signature": "ufs timeout", "count": 1, "line": "timeout"}]}
        delta = self.pipeline.signature_delta(previous, current)
        rows = {row["signature"]: row for row in delta["groups"]["failure"]}
        self.assertEqual(rows["panic"]["count_delta"], 1)
        self.assertEqual(rows["ufs timeout"]["count_delta"], 1)
        self.assertTrue(rows["ufs timeout"]["added"])

    def test_summary_is_short_and_actionable(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("r-test")
            state.update(stage="capture", status="passed", source_head="abc", dirty=True,
                         candidate_sha256="def", device_state="cdc", failed_gate=None,
                         next_action="inspect GPU",
                         current_symptom={"name": "rendering-corruption",
                                          "note": "abnormal rendering"},
                         capture={"signatures": {
                             "groups": {"display": ["GOP totals swaps=1"], "failure": ["panic(x)"]}}})
            path = self.pipeline.write_summary(config, state)
            text = path.read_text()
        self.assertIn("GOP totals swaps=1", text)
        self.assertIn("panic(x)", text)
        self.assertIn("next action: inspect GPU", text)
        self.assertIn("symptom: `rendering-corruption` abnormal rendering", text)
        self.assertLess(len(text.splitlines()), 30)

    def test_iterate_recovery_never_enters_edl_after_preflight_failure(self):
        plan = self.pipeline.iterate_plan(flash=True, to_edl=True)
        self.assertFalse(self.pipeline.should_recover_to_edl("preflight", plan))
        self.assertFalse(self.pipeline.should_recover_to_edl("package", plan))
        self.assertTrue(self.pipeline.should_recover_to_edl("flash", plan))
        self.assertTrue(self.pipeline.should_recover_to_edl("capture", plan))

    def test_report_last_prefers_release_with_committed_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            good = self.pipeline.initial_state("good")
            good["last_good_release"] = "good"
            self.pipeline.write_state(config, good)
            failed = self.pipeline.initial_state("failed")
            failed["status"] = "failed"
            self.pipeline.write_state(config, failed)
            selected = self.pipeline.resolve_last_release(config)
        self.assertEqual(selected, "good")

    def test_source_snapshot_records_current_repository(self):
        with tempfile.TemporaryDirectory() as directory:
            config = self.temp_config(directory)
            state = self.pipeline.initial_state("source-test")
            snapshot = self.pipeline.source_snapshot(config, state)
        self.assertEqual(snapshot["head"], self.pipeline.git("rev-parse", "HEAD"))
        self.assertIn("branch", snapshot)
        self.assertIn("tracked_inputs", snapshot)
        self.assertIn("patches/xnu-12377/series", snapshot["tracked_inputs"])
        self.assertIn("tools/nx769j_pipeline.py", snapshot["tracked_inputs"])
        self.assertIn("dirty_files", snapshot)
        self.assertLessEqual(len(snapshot["dirty_files"]), 512)


if __name__ == "__main__":
    unittest.main()
