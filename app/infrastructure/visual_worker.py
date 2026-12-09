"""Launched only by an explicit visual upload; heavy dependencies stay in this process."""
import json
import math
import sys
from pathlib import Path

EMOTIONS = ("angry", "disgust", "fear", "happy", "sad", "surprise", "neutral")


def analyze(path, region):
    try:
        import cv2
        from deepface import DeepFace
    except ImportError:
        return {"status": "unavailable", "reason": "dependencies_missing", "samples": []}
    capture = cv2.VideoCapture(str(path))
    try:
        fps, frames = capture.get(cv2.CAP_PROP_FPS), capture.get(cv2.CAP_PROP_FRAME_COUNT)
        duration = frames / fps if fps > 0 else 0
        if not capture.isOpened() or not math.isfinite(duration) or not 0 < duration <= 300:
            return {"status": "unavailable", "reason": "invalid_video", "samples": []}
        interval = max(1.0, duration / 120)
        samples, skipped = [], 0
        for index in range(min(120, math.ceil(duration / interval))):
            seconds = index * interval
            capture.set(cv2.CAP_PROP_POS_MSEC, seconds * 1000)
            ok, frame = capture.read()
            if not ok:
                skipped += 1
                continue
            width = frame.shape[1]
            if region == "left":
                frame = frame[:, :width // 2]
            elif region == "right":
                frame = frame[:, width // 2:]
            h, w = frame.shape[:2]
            if max(h, w) > 640:
                frame = cv2.resize(frame, (max(1, int(w * 640 / max(h, w))), max(1, int(h * 640 / max(h, w)))))
            try:
                faces = DeepFace.analyze(frame, actions=["emotion"], enforce_detection=True,
                                         detector_backend="opencv", silent=True)
                # Never select the largest face and guess its identity/role.
                if len(faces) != 1 or float(faces[0].get("face_confidence", 0)) < .9:
                    skipped += 1
                    continue
                scores = {k: float(faces[0]["emotion"].get(k, 0)) for k in EMOTIONS}
                total = sum(scores.values())
                if total <= 0 or any(not math.isfinite(v) or v < 0 for v in scores.values()):
                    skipped += 1
                    continue
                distribution = {k: round(v / total, 4) for k, v in scores.items()}
                samples.append({"seconds": round(seconds, 3), "emotion": max(scores, key=scores.get),
                                "distribution": distribution})
            except Exception:  # noqa: BLE001 - a failed frame must not stop the remaining samples
                skipped += 1
        return {"status": "available" if samples else "unavailable", "reason": "" if samples else "no_usable_faces",
                "samples": samples, "duration_seconds": duration, "sample_interval_seconds": interval,
                "skipped_frames": skipped, "sampled_frames": len(samples) + skipped,
                "region": region, "model": "deepface-emotion"}
    finally:
        capture.release()


def main():
    try:
        result = analyze(Path(sys.argv[1]), sys.argv[3])
    except Exception:  # noqa: BLE001 - isolate optional model failures from the API process
        result = {"status": "unavailable", "reason": "worker_failed", "samples": []}
    Path(sys.argv[2]).write_text(json.dumps(result, ensure_ascii=False), encoding="utf-8")


if __name__ == "__main__":
    main()
