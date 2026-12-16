#!/usr/bin/env python3
"""Extract Metal metrics, console text and CRC-checked frames from one CDC capture."""
import argparse
import hashlib
import importlib.util
import json
from pathlib import Path
import re

from nx769j_cdc_boot import ObserverText
from nx769j_gop_preview import captures, rgb888


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument('capture', type=Path)
    cli.add_argument('--out', type=Path, required=True)
    cli.add_argument('--require', choices=('none', 'api', 'system', 'surface'), default='none')
    args = cli.parse_args()
    raw = args.capture.read_bytes()
    spec = importlib.util.spec_from_file_location('metal_replay', Path(__file__).with_name('nx769j-metal-replay.py'))
    replay = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(replay)
    result = replay.replay(raw)
    decoder = ObserverText()
    text = (decoder.console(raw) + decoder.pending).decode('utf-8', 'replace')
    result['capture'] = {'path': str(args.capture.resolve()), 'bytes': len(raw),
                         'sha256': hashlib.sha256(raw).hexdigest()}
    result['ui_events'] = re.findall(r'NXNM ui-[^\r\n]+', text)
    result['surface_verified'] = bool(result['api_verified'] and
        'NXNM surface=PASS pixels=2961 shared_wrong=0 blit_wrong=0 padding=0' in text
        and 'NXNM surface=FAIL' not in text)
    args.out.mkdir(parents=True, exist_ok=True)
    (args.out / 'console.txt').write_text(text, encoding='utf-8')
    incomplete = []
    frames = list(captures(raw, on_incomplete=incomplete.append))
    result['incomplete_frames'] = incomplete
    result['frames'] = []
    if frames:
        from PIL import Image
        panel = args.out / 'panel'
        panel.mkdir(exist_ok=True)
        for frame in frames:
            path = panel / f'gop-{frame.sequence}-copy-{frame.copy}.png'
            pixels = rgb888(frame.pixels)
            if path.exists():
                with Image.open(path) as old:
                    if old.size != (frame.width, frame.height) or old.convert('RGB').tobytes() != pixels:
                        raise ValueError(f'Refusing to replace different frame at {path}')
            else:
                Image.frombytes('RGB', (frame.width, frame.height), pixels).save(path)
            result['frames'].append({'path': str(path), 'sequence': frame.sequence,
                'copy': frame.copy, 'device_us': frame.us,
                'rgb565_sha256': hashlib.sha256(frame.pixels).hexdigest()})
    (args.out / 'metal.json').write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')
    print(json.dumps({key: result[key] for key in ('capture', 'wait_results', 'system_jobs',
        'compositor_progress', 'gop_progress', 'compositor_stall_suspected', 'gpu_jobs',
        'ui_events', 'driver_errors', 'api_verified', 'system_gpu_verified', 'surface_verified')}, indent=2))
    print(f'Extracted {len(frames)} complete frames and {len(incomplete)} incomplete frames.')
    field = {'api': 'api_verified', 'system': 'system_gpu_verified', 'surface': 'surface_verified'}
    return 0 if args.require == 'none' or result[field[args.require]] else 1


if __name__ == '__main__':
    raise SystemExit(main())
