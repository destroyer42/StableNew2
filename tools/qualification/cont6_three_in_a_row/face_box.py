"""Face boxes of some pictures, on the CPU. A script for a Python that has ``ultralytics``; it imports nothing of ours.

``face_box.py <model.pt> <writable config folder> <out.json> <picture>...`` writes ``[[[x0, y0, x1, y1, confidence], ...], ...]``,
one list per picture in the order given. No GPU is visible to it and it may not install or download anything.
"""

import json
import os
import sys

os.environ["CUDA_VISIBLE_DEVICES"] = ""
os.environ["YOLO_OFFLINE"] = "True"
os.environ["YOLO_AUTOINSTALL"] = "False"
os.environ["YOLO_CONFIG_DIR"] = sys.argv[2]


def main() -> None:
    from ultralytics import YOLO

    model = YOLO(sys.argv[1])
    found = []
    for path in sys.argv[4:]:
        result = model.predict(path, device="cpu", conf=0.25, verbose=False)[0]
        found.append(
            [
                [round(float(v)) for v in box.xyxy[0].tolist()] + [round(float(box.conf[0]), 2)]
                for box in result.boxes
            ]
        )
    with open(sys.argv[3], "w", encoding="utf-8") as out:
        json.dump(found, out)


if __name__ == "__main__":
    main()
