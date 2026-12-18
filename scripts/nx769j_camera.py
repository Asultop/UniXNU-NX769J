#!/usr/bin/env python3
"""Inventory and generate NX769J camera tables from stock ZTE Chromatix modules.

The NX769J Android vendor image ships Parameter Parser V3.6.2 sensor modules.
This script performs only static parsing. It never loads or executes Android
camera code and never writes to a device.

Commands:
  inventory  Parse the module inventory and the board DTBO topology.
  tables     Emit deterministic C++ register tables for the rear and front
             cameras used by the UniXNX camera port.
  verify     Re-parse the source modules and verify a generated header.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import struct
import sys
import zlib
from dataclasses import dataclass
from pathlib import Path

MAGIC = b"QTI Chromatix Header\0"
PARSER_PREFIX = b"Parameter Parser V3.6.2 "
ENTRY_SIZE = 60
SETTING_SIZE = 40
RESOLUTION_SIZE = 300
KNOWN_MODULES = {
    "gc02m1": "com.zte.sensormodule.zte_gc02m1_tiro.bin",
    "ov16a1q": "com.zte.sensormodule.zte_ov16a1q_tiro.bin",
    "ov16e1q": "com.zte.sensormodule.zte_ov16e1q_tiro.bin",
    "s5kgn5sp03": "com.zte.sensormodule.zte_s5kgn5sp03_tiro.bin",
    "s5kjn1sq03": "com.zte.sensormodule.zte_s5kjn1sq03_tiro.bin",
}
EXPECTED_TOPOLOGY = {
    "qcom,cam-sensor0": {"role": "rear-main", "csiphy": 2, "mclk": 2, "cci": 0, "cci_master": 1},
    "qcom,cam-sensor1": {"role": "front", "csiphy": 3, "mclk": 4, "cci": 1, "cci_master": 0},
    "qcom,cam-sensor2": {"role": "rear-ultrawide", "csiphy": 1, "mclk": 1, "cci": 0, "cci_master": 0},
    "qcom,cam-sensor3": {"role": "rear-aux", "csiphy": 0, "mclk": 0, "cci": 0, "cci_master": 0},
}


class CameraFormatError(ValueError):
    pass


@dataclass(frozen=True)
class RegisterWrite:
    address: int
    value: int
    delay_us: int
    data_bytes: int


@dataclass(frozen=True)
class CameraMode:
    index: int
    width: int
    height: int
    active_width: int
    active_height: int
    pclk: int
    fps: float
    lanes: int
    data_type: int
    registers: tuple[RegisterWrite, ...]


class ChromatixV362Module:
    def __init__(self, path: Path):
        self.path = path
        self.data = path.read_bytes()
        self.sha256 = hashlib.sha256(self.data).hexdigest()
        if not self.data.startswith(MAGIC):
            raise CameraFormatError(f"{path.name}: bad Chromatix magic")
        if not self.data.startswith(PARSER_PREFIX, 0x28):
            raise CameraFormatError(f"{path.name}: unsupported parser")
        declared = struct.unpack_from("<I", self.data, 0x1C)[0]
        if declared != len(self.data) - 4:
            raise CameraFormatError(f"{path.name}: length mismatch")
        crc = struct.unpack_from("<I", self.data, len(self.data) - 4)[0]
        if crc != zlib.crc32(self.data[:-4]):
            raise CameraFormatError(f"{path.name}: CRC32 mismatch")
        count = struct.unpack_from("<I", self.data, 0xA4)[0]
        if count != 3:
            raise CameraFormatError(f"{path.name}: expected three V3.6.2 sections")
        self.sections = {}
        for i in range(count):
            kind, offset, size = struct.unpack_from("<3I", self.data, 0xA8 + i * 12)
            self.sections[kind] = (offset, size)
        if set(self.sections) != {0, 1, 2}:
            raise CameraFormatError(f"{path.name}: incomplete section table")
        self.name_offset, self.name_size = self.sections[0]
        self.pool, self.pool_size = self.sections[1]
        self.entries = []
        self.by_name = {}
        self.by_tag = {}
        if self.name_size % ENTRY_SIZE:
            raise CameraFormatError(f"{path.name}: partial name table")
        for at in range(self.name_offset, self.name_offset + self.name_size, ENTRY_SIZE):
            tag = struct.unpack_from("<I", self.data, at)[0]
            name = self.data[at + 4:at + 36].split(b"\0", 1)[0].decode("ascii")
            fields = struct.unpack_from("<6I", self.data, at + 36)
            entry = {"tag": tag, "name": name, "offset": fields[3], "size": fields[4], "next": fields[5]}
            self.entries.append(entry)
            self.by_tag[tag] = entry
            self.by_name.setdefault(name, []).append(entry)

    def named(self, name: str, occurrence: int = 0) -> dict:
        try:
            return self.by_name[name][occurrence]
        except (KeyError, IndexError) as error:
            raise CameraFormatError(f"{self.path.name}: missing {name}") from error

    def payload(self, entry: dict) -> bytes:
        start = self.pool + entry["offset"]
        end = start + entry["size"]
        if start < self.pool or end > self.pool + self.pool_size:
            raise CameraFormatError(f"{self.path.name}: payload outside pool")
        return self.data[start:end]

    def logical_camera_type(self) -> int:
        return struct.unpack("<H", self.payload(self.named("logicalcameratype")))[0]

    def _value_for_tag(self, tag: int) -> bytes:
        try:
            entry = self.by_tag[tag]
        except KeyError as error:
            raise CameraFormatError(f"{self.path.name}: unknown tag {tag}") from error
        return self.payload(entry)

    def decode_setting(self, raw: bytes) -> RegisterWrite:
        if len(raw) != SETTING_SIZE:
            raise CameraFormatError(f"{self.path.name}: bad setting size")
        words = struct.unpack_from("<10I", raw)
        address = words[2]
        data_tag = words[4]
        data_bytes = words[6]
        operation = words[7]
        address_type = words[5]
        delay_tag = words[9]
        if operation != 0 or address_type not in (1, 2, 4) or data_bytes not in (1, 2, 4):
            raise CameraFormatError(
                f"{self.path.name}: unsupported setting "
                f"addr_type={address_type} data_bytes={data_bytes} op={operation}"
            )
        data = self._value_for_tag(data_tag)
        delay = self._value_for_tag(delay_tag)
        if len(data) < data_bytes or len(delay) != 4:
            raise CameraFormatError(f"{self.path.name}: short setting value")
        return RegisterWrite(
            address=address,
            value=int.from_bytes(data[:data_bytes], "little"),
            delay_us=struct.unpack("<I", delay)[0],
            data_bytes=data_bytes,
        )

    def decode_setting_array(self, entry: dict) -> tuple[RegisterWrite, ...]:
        raw = self.payload(entry)
        if len(raw) % SETTING_SIZE:
            raise CameraFormatError(f"{self.path.name}: partial register array")
        return tuple(self.decode_setting(raw[i:i + SETTING_SIZE]) for i in range(0, len(raw), SETTING_SIZE))

    def modes(self) -> tuple[CameraMode, ...]:
        raw = self.payload(self.named("resolutionData"))
        if not raw or len(raw) % RESOLUTION_SIZE:
            raise CameraFormatError(f"{self.path.name}: bad resolution table")
        result = []
        for index, chunk in enumerate(raw[i:i + RESOLUTION_SIZE] for i in range(0, len(raw), RESOLUTION_SIZE)):
            words = struct.unpack_from("<75I", chunk)
            stream_entry = self.by_tag.get(words[8])
            setting_entry = self.by_tag.get(words[30])
            if not stream_entry or not setting_entry or setting_entry["name"] != "regSetting":
                raise CameraFormatError(f"{self.path.name}: unresolved mode {index}")
            stream = struct.unpack_from("<19I", self.payload(stream_entry))
            registers = self.decode_setting_array(setting_entry)
            fps = struct.unpack_from("<d", chunk, 72)[0]
            result.append(CameraMode(
                index=index,
                width=stream[5],
                height=stream[6],
                active_width=words[11],
                active_height=words[12],
                pclk=words[15],
                fps=fps,
                lanes=words[22],
                data_type=stream[7],
                registers=registers,
            ))
        return tuple(result)


def _load_modules(camera_dir: Path) -> dict[str, ChromatixV362Module]:
    result = {}
    for key, filename in KNOWN_MODULES.items():
        path = camera_dir / filename
        if not path.is_file():
            raise CameraFormatError(f"missing camera module: {path}")
        result[key] = ChromatixV362Module(path)
    return result


def _u32s(raw: bytes) -> tuple[int, ...]:
    return struct.unpack(">" + "I" * (len(raw) // 4), raw) if raw and len(raw) % 4 == 0 else ()


def read_dtbo_topology(dtbo: Path) -> dict:
    """Read the board camera nodes from the stock DTBO without applying it."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import fdt  # local scripts/fdt.py
    data = dtbo.read_bytes()
    magic, size, header, stride, count, table = struct.unpack_from(">6I", data)
    if (magic, header, stride) != (0xD7B7AB1E, 32, 32) or size > len(data):
        raise CameraFormatError(f"{dtbo.name}: unsupported DTBO header")
    if table + count * stride > size:
        raise CameraFormatError(f"{dtbo.name}: truncated DTBO table")
    found = {}
    for index in range(count):
        length, offset = struct.unpack_from(">2I", data, table + index * stride)
        if length < 40 or offset + length > size:
            raise CameraFormatError(f"{dtbo.name}: invalid DTBO entry {index}")
        blob = data[offset:offset + length]
        for node_path, props in fdt.walk(blob):
            name = node_path.rsplit("/", 1)[-1]
            if name not in EXPECTED_TOPOLOGY:
                continue
            words = _u32s(props.get("clocks", b""))
            mclk = None
            if len(words) >= 2 and 96 <= words[1] <= 110 and words[1] % 2 == 0:
                mclk = (words[1] - 96) // 2
            csiphy_words = _u32s(props.get("csiphy-sd-index", b""))
            cci_words = _u32s(props.get("cci-master", b""))
            found[name] = {
                "role": EXPECTED_TOPOLOGY[name]["role"],
                "csiphy": csiphy_words[0] if csiphy_words else None,
                "mclk": mclk,
                "cci": EXPECTED_TOPOLOGY[name]["cci"],
                "cci_master": cci_words[0] if cci_words else None,
                "status": props.get("status", b"").split(b"\0", 1)[0].decode("ascii", "replace") or "ok",
                "dtbo_entry": index,
            }
    if set(found) != set(EXPECTED_TOPOLOGY):
        raise CameraFormatError(f"{dtbo.name}: missing camera sensor nodes")
    for name, expected in EXPECTED_TOPOLOGY.items():
        row = found[name]
        if (row["csiphy"] != expected["csiphy"] or row["mclk"] != expected["mclk"] or
            row["cci_master"] != expected["cci_master"]):
            raise CameraFormatError(f"{dtbo.name}: {name} route mismatch")
    return found


def inventory(camera_dir: Path, dtbo: Path | None) -> dict:
    modules = _load_modules(camera_dir)
    rows = {}
    for key, module in modules.items():
        modes = module.modes()
        rows[key] = {
            "path": str(module.path),
            "sha256": module.sha256,
            "parser": module.data[0x28:0x3C].split(b"\0", 1)[0].decode("ascii"),
            "logical_camera_type": module.logical_camera_type(),
            "modes": [
                {
                    "index": mode.index,
                    "output": [mode.width, mode.height],
                    "active": [mode.active_width, mode.active_height],
                    "pclk": mode.pclk,
                    "fps": mode.fps,
                    "lanes": mode.lanes,
                    "data_type": mode.data_type,
                    "register_count": len(mode.registers),
                }
                for mode in modes
            ],
        }
    result = {"modules": rows}
    if dtbo:
        result["topology_source"] = str(dtbo)
        result["topology"] = read_dtbo_topology(dtbo)
    return result


def _c_array(name: str, registers: tuple[RegisterWrite, ...], comment: str) -> str:
    lines = [f"/* {comment} */", f"static const CamRegWrite {name}[{len(registers)}] = {{"]
    for register in registers:
        lines.append(
            "    {0x%04xu, 0x%xu, %uu, %uu, {0u, 0u, 0u}},"
            % (register.address, register.value, register.delay_us, register.data_bytes)
        )
    lines.append("};")
    return "\n".join(lines)


@dataclass(frozen=True)
class SensorProgram:
    sid7: int
    id_register: int
    chip_id: int
    init: tuple[RegisterWrite, ...]
    mode: tuple[RegisterWrite, ...]
    stream_on: tuple[RegisterWrite, ...]
    stream_off: tuple[RegisterWrite, ...]
    power_up: tuple[tuple[int, int, int], ...]
    power_down: tuple[tuple[int, int, int], ...]


def sensor_program(module: ChromatixV362Module, name: str) -> SensorProgram:
    # Pin the two tiro modules. The alternate OV16E1Q uses the same I2C address.
    slot, mode_index, slave, reg, chip, width, on_value = {
        "s5kgn5sp03": (0, 4, 0x5A, 0, 0x08E5, 2, 0x0103),
        "ov16a1q": (1, 1, 0x6C, 0x300B, 0x1641, 1, 1),
    }[name]
    raw = module.payload(module.named("sensorDriverData"))
    if len(raw) != 640:
        raise CameraFormatError(f"{name}: invalid sensorDriverData layout")
    driver = struct.unpack("<160I", raw)
    if (module.logical_camera_type() != slot or
            module._value_for_tag(driver[4]) != (name + "_tiro\0").encode() or
            driver[11:17] != (slave, 2, 2, reg, chip, 0xFFFFFFFF) or
            any(e["size"] for e in module.by_name.get("sensorSlaveAddress", ()))):
        raise CameraFormatError(f"{name}: sensor identity or address override mismatch")

    def settings(count: int, tag: int) -> tuple[RegisterWrite, ...]:
        entry = module.by_tag.get(tag)
        if not count or not entry or entry["name"] != "regSetting" or entry["size"] != count * SETTING_SIZE:
            raise CameraFormatError(f"{name}: invalid register array")
        for words in struct.iter_unpack("<10I", module.payload(entry)):
            if (words[0] or words[2] > 0xFFFF or words[3] != 1 or
                    words[5:9] != (2, width, 0, 1)):
                raise CameraFormatError(f"{name}: unsupported CCI transfer")
        return module.decode_setting_array(entry)

    # V3.6.2 references the init group separately from resolutionData.
    init = module.by_tag.get(driver[121])
    if driver[120] != 1 or not init or init["name"] != "initSettings" or init["size"] != 12:
        raise CameraFormatError(f"{name}: invalid init group")
    version, count, tag = struct.unpack("<3I", module.payload(init))
    if version:
        raise CameraFormatError(f"{name}: unsupported init version")
    init_writes = settings(count, tag)
    modes = module.payload(module.named("resolutionData"))
    mode = settings(*struct.unpack_from("<2I", modes, mode_index * RESOLUTION_SIZE + 29 * 4))
    stream_on = settings(*driver[104:106])
    stream_off = settings(*driver[106:108])
    if (stream_on != (RegisterWrite(0x0100, on_value, 0, width),) or
            stream_off != (RegisterWrite(0x0100, 0, 0, width),) or
            any(r.address == 0x0100 for r in init_writes + mode)):
        raise CameraFormatError(f"{name}: unexpected stream control")
    def power_steps(index: int) -> tuple[tuple[int, int, int], ...]:
        count, tag = driver[index:index + 2]
        entry = module.by_tag.get(tag)
        if not entry or entry["name"] != "powerSetting" or entry["size"] != count * 12:
            raise CameraFormatError(f"{name}: invalid power settings")
        steps = tuple(struct.iter_unpack("<3I", module.payload(entry)))
        # cam_sensor_util.c skips unbound VAF and CUSTOM_REG1 supplies.
        # Preserve the delay after each skipped vote.
        bound = []
        for code, value, delay in steps:
            if code in (4, 6) and not slot and bound:
                prev_code, prev_value, prev_delay = bound.pop()
                bound.append((prev_code, prev_value, prev_delay + delay))
            else:
                bound.append((code, value, delay))
        return tuple(bound)

    up, down = power_steps(22), power_steps(24)
    expected = (
        (((10, 1, 0), (3, 1, 5), (9, 1, 11), (2, 1, 5), (8, 1, 1), (0, 19200000, 10)),
         ((0, 0, 1), (8, 0, 2), (9, 0, 2), (3, 0, 0), (2, 0, 1), (10, 0, 1))),
        (((10, 1, 0), (9, 1, 0), (3, 1, 0), (8, 1, 5), (0, 24000000, 2)),
         ((0, 0, 1), (8, 0, 1), (9, 1, 0), (3, 0, 0), (10, 0, 0))),
    )
    if (up, down) != expected[slot]:
        raise CameraFormatError(f"{name}: unexpected power sequence")
    return SensorProgram(driver[11] >> 1, driver[14], driver[15], init_writes, mode, stream_on, stream_off, up, down)


def _power_array(name: str, steps: tuple[tuple[int, int, int], ...]) -> str:
    names = {0: "Mclk", 2: "Digital", 3: "Io", 8: "Reset", 9: "Standby", 10: "Custom1"}
    lines = [f"static constexpr PowerStep {name}[] = {{"]
    lines.extend(f"    {{{names[code]}, {value}, {delay}}}," for code, value, delay in steps)
    return "\n".join(lines + ["};"])


def generate_header(camera_dir: Path) -> str:
    modules = _load_modules(camera_dir)
    rear = modules["s5kgn5sp03"]
    front = modules["ov16a1q"]
    rear_modes = rear.modes()
    front_modes = front.modes()
    if len(rear_modes) != 5 or len(front_modes) != 2:
        raise CameraFormatError("unexpected selected sensor mode count")
    if (rear_modes[4].width, rear_modes[4].height) != (1920, 1080):
        raise CameraFormatError("rear mode 4 is not the 1920x1080 UVC source")
    if (front_modes[1].width, front_modes[1].height) != (2304, 1728):
        raise CameraFormatError("front mode 1 is not the 2304x1728 UVC source")
    if (rear_modes[4].lanes, rear_modes[4].data_type, front_modes[1].lanes, front_modes[1].data_type) != (3, 10, 4, 10):
        raise CameraFormatError("unexpected lane count or RAW bit depth")
    rp = sensor_program(rear, "s5kgn5sp03")
    fp = sensor_program(front, "ov16a1q")
    header = f"""/*
 * Auto-generated by scripts/nx769j_camera.py. Do not hand-edit.
 * NX769J tiro stock camera modules, Parameter Parser V3.6.2.
 * Rear main: S5KGN5SP03 {rear.sha256}
 * Front: OV16A1Q {front.sha256}
 */
#pragma once
#include <stdint.h>

struct CamRegWrite {{
    uint32_t addr;
    uint32_t val;
    uint32_t delayUs;
    uint8_t dataBytes;
    uint8_t pad[3];
}};

/* Output contracts used by the Cihong-derived UVC path. */
#define NX769J_CAM_OUT_WIDTH 1280u
#define NX769J_CAM_OUT_HEIGHT 720u
#define NX769J_CAM_OUT_YUY2_BYTES (NX769J_CAM_OUT_WIDTH * NX769J_CAM_OUT_HEIGHT * 2u)
#define NX769J_CAM_REAR_WIDTH 1920u
#define NX769J_CAM_REAR_HEIGHT 1080u
#define NX769J_CAM_FRONT_WIDTH 2304u
#define NX769J_CAM_FRONT_HEIGHT 1728u

struct CamSensor {{
    uint8_t cci;
    uint8_t master;
    uint8_t sid7;
    uint16_t idRegister;
    uint16_t chipId;
}};

static constexpr CamSensor kRearSensor = {{0, 1, {rp.sid7:#04x}, {rp.id_register:#06x}, {rp.chip_id:#06x}}};
static constexpr CamSensor kFrontSensor = {{1, 0, {fp.sid7:#04x}, {fp.id_register:#06x}, {fp.chip_id:#06x}}};

namespace nx769j {{
enum PowerCode : unsigned {{ Mclk = 0, Digital = 2, Io = 3, Reset = 8, Standby = 9, Custom1 = 10 }};
struct PowerStep {{ PowerCode code; unsigned value, delayMs; }};
{_power_array("rearUp", rp.power_up)}
{_power_array("rearDown", rp.power_down)}
{_power_array("frontUp", fp.power_up)}
{_power_array("frontDown", fp.power_down)}
}} // namespace nx769j

{_c_array('kSc820csInit', fp.init, 'OV16A1Q init')}
{_c_array('kSc820csMode3264x2448', front_modes[0].registers, 'OV16A1Q front mode 0, 4608x3456 RAW10')}
{_c_array('kSc820csMode1632x1224', fp.mode, 'OV16A1Q front mode 1, 2304x1728 RAW10')}
{_c_array('kSc820csStreamOn', fp.stream_on, 'OV16A1Q stream on')}
{_c_array('kSc820csStreamOff', fp.stream_off, 'OV16A1Q stream off')}
{_c_array('kSc1320csInit', rp.init, 'S5KGN5SP03 init')}
{_c_array('kSc1320csMode1920x1080', rp.mode, 'S5KGN5SP03 rear mode 4, 1920x1080 RAW10')}
{_c_array('kSc1320csStreamOn', rp.stream_on, 'S5KGN5SP03 stream on')}
{_c_array('kSc1320csStreamOff', rp.stream_off, 'S5KGN5SP03 stream off')}
"""
    return header


def verify_header(header_path: Path, camera_dir: Path) -> dict:
    text = header_path.read_text(encoding="utf-8")
    modules = _load_modules(camera_dir)
    expected = generate_header(camera_dir)
    if text != expected:
        raise CameraFormatError("generated header differs from current stock modules")
    return {
        "header": str(header_path),
        "header_sha256": hashlib.sha256(text.encode()).hexdigest(),
        "source_sha256": {key: module.sha256 for key, module in modules.items()},
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--camera-dir", type=Path, required=True)
    sub = parser.add_subparsers(dest="command", required=True)
    inv = sub.add_parser("inventory")
    inv.add_argument("--dtbo", type=Path)
    inv.add_argument("--json", action="store_true")
    tables = sub.add_parser("tables")
    tables.add_argument("--output", type=Path, required=True)
    verify = sub.add_parser("verify")
    verify.add_argument("--header", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "inventory":
        result = inventory(args.camera_dir, args.dtbo)
        print(json.dumps(result, indent=2, sort_keys=True) if args.json else result)
    elif args.command == "tables":
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(generate_header(args.camera_dir), encoding="utf-8", newline="\n")
        print(args.output)
    else:
        print(json.dumps(verify_header(args.header, args.camera_dir), indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (CameraFormatError, OSError, struct.error) as error:
        print(f"camera: {error}", file=sys.stderr)
        raise SystemExit(2)
