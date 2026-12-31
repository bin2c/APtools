"""Offline only. python tools/replay_route_trace.py <blackbox folder> [--play]"""
import argparse
import json
from pathlib import Path


def timeline(folder):
    doc = json.loads((folder / "manifest.json").read_text(encoding="utf-8"))
    rows = doc.get("extra", {}).get("trace", [])
    indexed = {r["seq"]: r for r in rows if r.get("seq") is not None}
    for frame in doc["frames"]:
        stamp = frame["ts"]
        sample = indexed.get(frame.get("seq")) or min(rows, key=lambda r: abs(r["ts"] - stamp), default=None)
        if sample and sample.get("seq") != frame.get("seq") and abs(sample["ts"] - stamp) > .15:
            sample = None
        yield frame, sample


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--play", action="store_true")
    args = parser.parse_args()
    previous = None
    for frame, row in timeline(args.folder):
        print(frame["seq"], json.dumps(row, ensure_ascii=False))
        if not args.play:
            continue
        import cv2
        import numpy as np
        path = args.folder / Path(frame["file"]).name
        image = cv2.imdecode(np.frombuffer(path.read_bytes(), np.uint8), cv2.IMREAD_COLOR)
        if image is None:
            continue
        if row:
            for i, fields in enumerate(("seq state x y confidence", "waypoint yaw forward ageMs locateMs totalMs")):
                text = " ".join(f"{k}={row.get(k)}" for k in fields.split())
                cv2.putText(image, text, (6, 20+i*20), 0, .45, (0,255,255), 1)
        cv2.imshow("Route replay - ESC exits", image)
        delay = int(1000*(frame["ts"] - previous)) if previous is not None else 1
        previous = frame["ts"]
        if cv2.waitKey(max(1, min(500, delay))) == 27:
            break


if __name__ == "__main__":
    main()
