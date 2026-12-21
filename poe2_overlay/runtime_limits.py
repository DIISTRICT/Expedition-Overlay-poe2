"""Thread-Limits, bevor NumPy, OpenCV oder ONNX Runtime ihr Thread-Pool anlegen."""

from __future__ import annotations

import os


def apply_numeric_thread_env() -> None:
    """Ein Rechen-Thread und passives Warten. Muss vor dem ersten cv2-/ORT-Import laufen."""
    os.environ["OMP_NUM_THREADS"] = "1"
    os.environ["OPENBLAS_NUM_THREADS"] = "1"
    os.environ["MKL_NUM_THREADS"] = "1"
    os.environ["OMP_WAIT_POLICY"] = "PASSIVE"
    os.environ["KMP_BLOCKTIME"] = "0"


def limit_opencv_threads() -> None:
    import cv2

    cv2.setNumThreads(1)


apply_numeric_thread_env()
