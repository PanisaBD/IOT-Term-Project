"""
YOLO person-detection evaluation (run ON THE RASPBERRY PI, same model + CPU as the real system).

Quantitative (criterion 9.1): accuracy, precision, recall, F1, confusion matrix,
    inference time and FPS on the Pi, a confidence-threshold sweep and per-condition results.
Qualitative (criterion 9.2): annotated examples sorted into
    correct (TP / TN) and wrong (FP / FN) folders + contact-sheet images for the slides.

Input (from collect_test_frames.py, or any photos you copy in):
    eval_data/person/*.jpg       a person IS in view
    eval_data/no_person/*.jpg    nobody in view
    File name prefix before the first "_" is the condition tag (normal_..., dark_..., far_...).

Usage:
    python evaluate_yolo.py                     # conf 0.35, imgsz 416 (same as security_monitor.py)
    python evaluate_yolo.py --conf 0.5 --imgsz 640

Output folder eval_report/:
    report.md                  all tables - paste into the slides
    results.csv                one row per image
    examples/TP|TN|FP|FN/      annotated images
    sheet_correct.jpg          grid of successful cases
    sheet_failures.jpg         grid of unsuccessful cases
"""

import argparse
import csv
import json
import shutil
import statistics
import time
from pathlib import Path

import cv2
import numpy as np
from ultralytics import YOLO

IMAGE_TYPES = {".jpg", ".jpeg", ".png"}
SWEEP = [0.20, 0.25, 0.30, 0.35, 0.40, 0.50, 0.60, 0.70]

GREEN = (60, 180, 75)
RED = (40, 40, 220)
WHITE = (255, 255, 255)


# ---------------------------------------------------------------- data

def load_dataset(data_dir: Path) -> list[dict]:
    items = []
    for label, truth in (("person", True), ("no_person", False)):
        folder = data_dir / label
        if not folder.is_dir():
            continue
        for path in sorted(folder.iterdir()):
            if path.suffix.lower() in IMAGE_TYPES:
                tag = path.stem.split("_")[0] if "_" in path.stem else "untagged"
                items.append({"path": path, "truth": truth, "tag": tag})
    return items


# ---------------------------------------------------------------- metrics

def metrics(rows: list[dict], conf: float) -> dict:
    tp = sum(1 for r in rows if r["truth"] and r["max_conf"] >= conf)
    fn = sum(1 for r in rows if r["truth"] and r["max_conf"] < conf)
    fp = sum(1 for r in rows if not r["truth"] and r["max_conf"] >= conf)
    tn = sum(1 for r in rows if not r["truth"] and r["max_conf"] < conf)
    total = tp + tn + fp + fn
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "tp": tp, "fn": fn, "fp": fp, "tn": tn, "total": total,
        "accuracy": (tp + tn) / total if total else 0.0,
        "precision": precision,
        "recall": recall,
        "specificity": tn / (tn + fp) if tn + fp else 0.0,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
    }


def pct(x: float) -> str:
    return f"{x * 100:.1f}%"


# ---------------------------------------------------------------- drawing

def annotate(image: np.ndarray, boxes: list, conf: float, outcome: str) -> np.ndarray:
    img = image.copy()
    for (x1, y1, x2, y2, c) in boxes:
        if c < conf:
            continue
        cv2.rectangle(img, (x1, y1), (x2, y2), GREEN, 2)
        cv2.putText(img, f"person {c:.2f}", (x1, max(y1 - 8, 18)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6, GREEN, 2)
    colour = GREEN if outcome in ("TP", "TN") else RED
    cv2.rectangle(img, (0, 0), (img.shape[1] - 1, img.shape[0] - 1), colour, 6)
    return img


def contact_sheet(rows: list[dict], images: dict, title: str, out_path: Path,
                  cols: int = 4, max_items: int = 12) -> bool:
    rows = rows[:max_items]
    if not rows:
        return False
    tw, th, cap = 320, 240, 44
    n_rows = (len(rows) + cols - 1) // cols
    sheet = np.full((60 + n_rows * (th + cap), cols * tw, 3), 255, np.uint8)
    cv2.putText(sheet, title, (12, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (30, 30, 30), 2)
    for i, r in enumerate(rows):
        x, y = (i % cols) * tw, 60 + (i // cols) * (th + cap)
        sheet[y:y + th, x:x + tw] = cv2.resize(images[r["file"]], (tw, th))
        colour = GREEN if r["outcome"] in ("TP", "TN") else RED
        cv2.putText(sheet, f"{r['outcome']}  {r['tag']}", (x + 6, y + th + 18),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.55, colour, 2)
        cv2.putText(sheet, f"truth: {'person' if r['truth'] else 'none'}  conf {r['max_conf']:.2f}",
                    (x + 6, y + th + 38), cv2.FONT_HERSHEY_SIMPLEX, 0.45, (60, 60, 60), 1)
    cv2.imwrite(str(out_path), sheet, [cv2.IMWRITE_JPEG_QUALITY, 90])
    return True


# ---------------------------------------------------------------- main

def main() -> None:
    parser = argparse.ArgumentParser(description="Evaluate YOLO person detection")
    parser.add_argument("--data", type=Path, default=Path("eval_data"))
    parser.add_argument("--out", type=Path, default=Path("eval_report"))
    parser.add_argument("--model", default="yolo26n.pt")
    parser.add_argument("--conf", type=float, default=0.35, help="threshold used by security_monitor.py")
    parser.add_argument("--imgsz", type=int, default=416, help="MODEL_SIZE in security_monitor.py")
    args = parser.parse_args()

    items = load_dataset(args.data)
    n_pos = sum(1 for i in items if i["truth"])
    n_neg = len(items) - n_pos
    if not items:
        raise SystemExit(f"No images in {args.data}/person or {args.data}/no_person - run collect_test_frames.py first")
    print(f"Dataset: {len(items)} images ({n_pos} person, {n_neg} no_person)")
    if n_pos == 0 or n_neg == 0:
        print("WARNING: you need BOTH classes for precision / specificity to mean anything")

    model = YOLO(args.model)
    warm = np.zeros((640, 480, 3), np.uint8)   # portrait, like the rotated camera frames
    for _ in range(3):   # warm-up, not timed
        model.predict(warm, imgsz=args.imgsz, classes=[0], device="cpu", verbose=False)

    if args.out.exists():
        shutil.rmtree(args.out)
    for outcome in ("TP", "TN", "FP", "FN"):
        (args.out / "examples" / outcome).mkdir(parents=True, exist_ok=True)

    # Predict once with a low threshold; every threshold is then evaluated from the stored scores
    rows, raw, times_ms = [], {}, []
    for k, item in enumerate(items, 1):
        image = cv2.imread(str(item["path"]))
        if image is None:
            print(f"  skipped unreadable {item['path']}")
            continue
        t0 = time.perf_counter()
        result = model.predict(image, imgsz=args.imgsz, conf=0.10, classes=[0],
                               device="cpu", verbose=False)[0]
        times_ms.append((time.perf_counter() - t0) * 1000)

        boxes = [(*map(int, b.xyxy[0].tolist()), float(b.conf[0])) for b in result.boxes]
        max_conf = max((b[4] for b in boxes), default=0.0)
        file = f"{'person' if item['truth'] else 'no_person'}/{item['path'].name}"
        raw[file] = (image, boxes)
        rows.append({"file": file, "tag": item["tag"], "truth": item["truth"],
                     "max_conf": max_conf, "boxes": sum(1 for b in boxes if b[4] >= args.conf)})
        print(f"  [{k}/{len(items)}] {file}: conf {max_conf:.2f}", end="\r")
    print()

    # Outcome at the chosen threshold + annotated examples
    shown = {}
    for r in rows:
        detected = r["max_conf"] >= args.conf
        r["outcome"] = ("TP" if detected else "FN") if r["truth"] else ("FP" if detected else "TN")
        image, boxes = raw[r["file"]]
        shown[r["file"]] = annotate(image, boxes, args.conf, r["outcome"])
        cv2.imwrite(str(args.out / "examples" / r["outcome"] / r["file"].replace("/", "__")),
                    shown[r["file"]])

    m = metrics(rows, args.conf)
    mean_ms = statistics.mean(times_ms)
    p95_ms = sorted(times_ms)[max(0, int(len(times_ms) * 0.95) - 1)]
    timing = {
        "mean_ms": mean_ms, "median_ms": statistics.median(times_ms), "p95_ms": p95_ms,
        "fps": 1000 / mean_ms,
    }

    # Per-condition breakdown
    by_tag = {}
    for r in rows:
        key = ("person" if r["truth"] else "no_person", r["tag"])
        by_tag.setdefault(key, []).append(r)

    # Contact sheets: failures first (most useful for the discussion)
    correct = sorted([r for r in rows if r["outcome"] in ("TP", "TN")], key=lambda r: (r["outcome"], r["tag"]))
    # spread successes across tags so every condition appears
    seen, spread = set(), []
    for r in correct:
        if (r["outcome"], r["tag"]) not in seen:
            seen.add((r["outcome"], r["tag"]))
            spread.append(r)
    spread += [r for r in correct if r not in spread]
    failures = sorted([r for r in rows if r["outcome"] in ("FP", "FN")], key=lambda r: (r["outcome"], -r["max_conf"]))
    contact_sheet(spread, shown, "Successful cases (green = correct)", args.out / "sheet_correct.jpg")
    has_fail = contact_sheet(failures, shown, "Unsuccessful cases (red = wrong)", args.out / "sheet_failures.jpg")

    # ---------------- report
    lines = [
        "# YOLO person detection - evaluation",
        "",
        f"Model `{args.model}`, input size {args.imgsz}, confidence threshold **{args.conf}**, "
        f"CPU of the Raspberry Pi 5 (same settings as `security_monitor.py`).",
        f"Test set: **{len(rows)} frames** - {n_pos} with a person, {n_neg} without.",
        "",
        "## Accuracy",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Accuracy | **{pct(m['accuracy'])}** |",
        f"| Precision (detections that were real people) | {pct(m['precision'])} |",
        f"| Recall (people that were detected) | {pct(m['recall'])} |",
        f"| Specificity (empty frames correctly ignored) | {pct(m['specificity'])} |",
        f"| F1 score | {m['f1']:.3f} |",
        "",
        "## Confusion matrix",
        "",
        "| | Predicted person | Predicted no person |",
        "|---|---|---|",
        f"| **Actual person** | TP = {m['tp']} | FN = {m['fn']} |",
        f"| **Actual no person** | FP = {m['fp']} | TN = {m['tn']} |",
        "",
        "## Speed on the Raspberry Pi 5",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Mean inference time | {timing['mean_ms']:.1f} ms |",
        f"| Median inference time | {timing['median_ms']:.1f} ms |",
        f"| 95th percentile | {timing['p95_ms']:.1f} ms |",
        f"| Throughput (model only) | **{timing['fps']:.1f} FPS** |",
        "",
        "End-to-end FPS of the running system (capture + detection) is stored per event in "
        "InfluxDB (`human_detection`, field `fps`).",
        "",
        "## Confidence threshold sweep",
        "",
        "| Threshold | Accuracy | Precision | Recall | F1 |",
        "|---|---|---|---|---|",
    ]
    for t in SWEEP:
        s = metrics(rows, t)
        mark = " ← used" if abs(t - args.conf) < 1e-9 else ""
        lines.append(f"| {t:.2f}{mark} | {pct(s['accuracy'])} | {pct(s['precision'])} | "
                     f"{pct(s['recall'])} | {s['f1']:.3f} |")

    lines += ["", "## Results by condition", "",
              "| Ground truth | Condition | Frames | Correct | Accuracy |", "|---|---|---|---|---|"]
    for (truth, tag), group in sorted(by_tag.items()):
        ok = sum(1 for r in group if r["outcome"] in ("TP", "TN"))
        lines.append(f"| {truth} | {tag} | {len(group)} | {ok} | {pct(ok / len(group))} |")

    lines += ["", "## Qualitative examples", "",
              "- `sheet_correct.jpg` - successful detections and correctly ignored empty frames",
              "- `sheet_failures.jpg` - missed people (FN) and false alarms (FP)" if has_fail
              else "- No failures at this threshold.",
              "- All annotated images: `examples/TP`, `examples/TN`, `examples/FP`, `examples/FN`", ""]
    if has_fail:
        lines += ["### Failure list", "", "| Outcome | File | Condition | Max confidence |", "|---|---|---|---|"]
        lines += [f"| {r['outcome']} | {r['file']} | {r['tag']} | {r['max_conf']:.2f} |" for r in failures]
        lines.append("")

    (args.out / "report.md").write_text("\n".join(lines), encoding="utf-8")
    (args.out / "summary.json").write_text(json.dumps(
        {"conf": args.conf, "imgsz": args.imgsz, "metrics": m, "timing": timing}, indent=2), encoding="utf-8")
    with open(args.out / "results.csv", "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["file", "tag", "truth_person", "max_conf", "boxes", "outcome"])
        for r in rows:
            writer.writerow([r["file"], r["tag"], r["truth"], f"{r['max_conf']:.4f}", r["boxes"], r["outcome"]])

    print(f"\nAccuracy {pct(m['accuracy'])} | Precision {pct(m['precision'])} | "
          f"Recall {pct(m['recall'])} | F1 {m['f1']:.3f}")
    print(f"TP {m['tp']}  FN {m['fn']}  FP {m['fp']}  TN {m['tn']}")
    print(f"Inference {timing['mean_ms']:.1f} ms mean -> {timing['fps']:.1f} FPS")
    print(f"Report: {args.out / 'report.md'}")


if __name__ == "__main__":
    main()
