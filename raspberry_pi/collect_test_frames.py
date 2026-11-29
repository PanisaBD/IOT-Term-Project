"""
Collect labelled test frames for the YOLO evaluation (run ON THE RASPBERRY PI).

Frames are taken with the same camera settings and size (640x480) that
security_monitor.py feeds to YOLO, so the evaluation matches the real system.

Stop the monitor first (it holds the camera):   ./start_pi.sh stop

Examples
    # 30 frames with a person in view, one every second, normal room light
    python collect_test_frames.py --label person --tag normal --count 30

    # empty doorway (no one in view)
    python collect_test_frames.py --label no_person --tag empty --count 30

    # hard cases - use a tag that describes the condition
    python collect_test_frames.py --label person --tag dark --count 15
    python collect_test_frames.py --label person --tag far --count 15
    python collect_test_frames.py --label person --tag partial --count 15
    python collect_test_frames.py --label person --tag walking --count 15
    python collect_test_frames.py --label no_person --tag objects --count 15   # bag, chair, coat...

Output: eval_data/<label>/<tag>_<time>.jpg
Check the photos afterwards and delete any with the wrong label.
"""

import argparse
import time
from datetime import datetime
from pathlib import Path

import cv2
from libcamera import controls
from picamera2 import Picamera2

PREVIEW_SIZE = (640, 480)   # same as security_monitor.py
MAX_FRAME_US = 33333
ROTATION = cv2.ROTATE_90_COUNTERCLOCKWISE   # same as security_monitor.py (None = no rotation)


def main() -> None:
    parser = argparse.ArgumentParser(description="Collect labelled frames for YOLO evaluation")
    parser.add_argument("--label", required=True, choices=["person", "no_person"],
                        help="ground truth: is a person in view?")
    parser.add_argument("--tag", default="normal",
                        help="condition, e.g. normal, dark, far, partial, walking, empty, objects")
    parser.add_argument("--count", type=int, default=30, help="number of frames")
    parser.add_argument("--interval", type=float, default=1.0, help="seconds between frames")
    parser.add_argument("--delay", type=int, default=5, help="countdown before starting (s)")
    parser.add_argument("--out", default="eval_data", help="output folder")
    args = parser.parse_args()

    tag = "".join(c for c in args.tag if c.isalnum() or c in "-_") or "normal"
    out_dir = Path(args.out) / args.label
    out_dir.mkdir(parents=True, exist_ok=True)

    picam2 = Picamera2()
    config = picam2.create_preview_configuration(
        main={"size": PREVIEW_SIZE, "format": "RGB888"},
        controls={
            "FrameDurationLimits": (MAX_FRAME_US, MAX_FRAME_US),
            "AeExposureMode": controls.AeExposureModeEnum.Short,
            "AfMode": controls.AfModeEnum.Continuous,
            "AfSpeed": controls.AfSpeedEnum.Fast,
        },
    )
    picam2.configure(config)
    picam2.start()
    time.sleep(2)   # auto-exposure / focus settle

    print(f"Label: {args.label} | tag: {tag} | {args.count} frames every {args.interval}s -> {out_dir}/")
    for s in range(args.delay, 0, -1):
        print(f"  starting in {s}...", end="\r", flush=True)
        time.sleep(1)
    print()

    try:
        for i in range(1, args.count + 1):
            frame = picam2.capture_array()   # BGR order (RGB888 in Picamera2 = OpenCV order)
            if ROTATION is not None:
                frame = cv2.rotate(frame, ROTATION)
            name = f"{tag}_{datetime.now():%Y%m%d_%H%M%S_%f}"[:-3] + ".jpg"
            cv2.imwrite(str(out_dir / name), frame, [cv2.IMWRITE_JPEG_QUALITY, 92])
            print(f"  [{i}/{args.count}] {name}")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        print("\nStopped.")
    finally:
        picam2.stop()
        picam2.close()

    total = len(list(out_dir.glob("*.jpg")))
    print(f"Done. {out_dir} now has {total} frames.")


if __name__ == "__main__":
    main()
