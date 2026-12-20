"""Compare lossless NX769J lock screen GOP previews of the same static scene."""
import argparse
import hashlib
import json
from pathlib import Path


def compare(reference, candidate):
    from PIL import ImageChops
    for image in (reference, candidate):
        if image.mode != "RGB" or image.size != (1116, 2480):
            raise ValueError("Expected a native RGB GOP preview")
    # Keep status, date and the home indicator outside the comparison.
    # The upper gradient identifies the same wallpaper, zoom and pose.
    box = (0, 448, 1116, 2200)
    base = reference.crop(box)
    test = candidate.crop(box)
    delta = ImageChops.difference(base, test)
    if delta.crop((0, 0, 1116, 300)).getbbox():
        raise ValueError("Upper reference strip differs. Check the lock screen scene")
    r, g, b = delta.split()
    peak = ImageChops.lighter(r, ImageChops.lighter(g, b))
    hist = peak.histogram()
    return dict(box=box, pixels=sum(hist), changed=sum(hist[1:]),
                max_channel_delta=peak.getextrema()[1],
                reference_sha256=hashlib.sha256(base.tobytes()).hexdigest(),
                sample_sha256=hashlib.sha256(test.tobytes()).hexdigest())


if __name__ == "__main__":
    from PIL import Image
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("reference", type=Path)
    cli.add_argument("sample", type=Path)
    args = cli.parse_args()
    try:
        with Image.open(args.reference) as base, Image.open(args.sample) as test:
            print(json.dumps(compare(base, test), indent=2))
    except (ValueError, OSError) as exc:
        cli.error(str(exc))
