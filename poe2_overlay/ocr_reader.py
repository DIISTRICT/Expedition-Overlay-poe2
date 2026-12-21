from __future__ import annotations

import logging
import threading
import time
from typing import Any

import numpy as np

from poe2_overlay.config import OcrConfig
from poe2_overlay.models import TextLine

log = logging.getLogger(__name__)

_ENGINE: Any = None
_ENGINE_FAILED = False
_ENGINE_LOCK = threading.Lock()
_ORT_INTRA_THREADS = 1
_ORT_INTER_THREADS = 1


class OcrCallMeter:
    """Zählt echte RapidOCR-Aufrufe und meldet einmal pro Minute die Rate."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self.total = 0
        self._window = 0
        self._start = time.monotonic()

    def mark(self) -> None:
        with self._lock:
            self.total += 1
            self._window += 1

    def take_report(self) -> str | None:
        with self._lock:
            elapsed = time.monotonic() - self._start
            if elapsed < 60.0:
                return None
            per_min = self._window * 60.0 / elapsed
            text = (
                f"OCR-Aufrufe: {per_min:.1f}/min "
                f"({self._window} in {elapsed:.0f}s, gesamt {self.total})"
            )
            self._window = 0
            self._start = time.monotonic()
            return text


OCR_METER = OcrCallMeter()


class OcrReader:
    def __init__(self, config: OcrConfig) -> None:
        self._config = config

    def read(self, image_bgr: np.ndarray, origin_x: int, origin_y: int) -> list[TextLine]:
        engine = shared_engine()
        if engine is None:
            return []
        OCR_METER.mark()
        try:
            raw = engine(image_bgr, use_cls=False)
        except TypeError:
            raw = engine(image_bgr)
        lines = [
            line
            for line in (_to_line(item, origin_x, origin_y) for item in iter_ocr_items(raw))
            if line is not None and line.score >= self._config.min_score and len(line.text.strip()) >= 3
        ]
        return merge_lines(lines, self._config.line_y_tolerance_px)


def iter_ocr_items(raw: Any):
    if raw is None:
        return
    if isinstance(raw, tuple) and len(raw) == 2 and (raw[0] is None or isinstance(raw[0], list)):
        raw = raw[0]
    if raw is None:
        return
    txts = getattr(raw, "txts", None)
    boxes = getattr(raw, "boxes", None)
    if txts is not None and boxes is not None:
        scores = getattr(raw, "scores", None) or (1.0,) * len(txts)
        for box, text, score in zip(boxes, txts, scores):
            yield box, text, score
        return
    if isinstance(raw, list):
        for item in raw:
            if item and len(item) >= 3:
                yield item[0], item[1], item[2]


def merge_lines(lines: list[TextLine], y_tolerance: int) -> list[TextLine]:
    ordered = sorted(lines, key=lambda line: (line.y + line.height / 2, line.x))
    merged: list[TextLine] = []
    for line in ordered:
        if not merged or abs(_center_y(line) - _center_y(merged[-1])) > y_tolerance:
            merged.append(line)
            continue
        previous = merged[-1]
        x1 = min(previous.x, line.x)
        y1 = min(previous.y, line.y)
        x2 = max(previous.x + previous.width, line.x + line.width)
        y2 = max(previous.y + previous.height, line.y + line.height)
        if line.x >= previous.x:
            text = f"{previous.text} {line.text}"
        else:
            text = f"{line.text} {previous.text}"
        merged[-1] = TextLine(
            text.strip(),
            x1,
            y1,
            x2 - x1,
            y2 - y1,
            min(previous.score, line.score),
        )
    return merged


def sample_lines(box: tuple[int, int, int, int], texts: list[str], limit: int = 5) -> list[TextLine]:
    x, y, width, height = box
    chosen = [text for text in texts if text.strip()][:limit]
    if not chosen:
        return []
    slot = height / (len(chosen) + 1)
    row_h = max(18, int(slot * 0.55))
    row_w = max(40, int(width * 0.72))
    lines: list[TextLine] = []
    for index, text in enumerate(chosen):
        line_y = int(y + slot * (index + 1) - row_h / 2)
        lines.append(TextLine(text, x + 12, line_y, row_w, row_h, 1.0))
    return lines


def shared_engine() -> Any:
    """Eine Prozess-weite RapidOCR-Instanz. Detektor und Optionsleser teilen sie sich."""
    global _ENGINE, _ENGINE_FAILED
    if _ENGINE is not None or _ENGINE_FAILED:
        return _ENGINE
    with _ENGINE_LOCK:
        if _ENGINE is None and not _ENGINE_FAILED:
            try:
                _ENGINE = _create_engine()
            except Exception:
                log.exception(
                    "RapidOCR konnte nicht geladen werden. Preise bleiben ohne Texterkennung leer."
                )
                _ENGINE_FAILED = True
                return None
            log.info(
                "RapidOCR bereit (eine Instanz, intra=%d, inter=%d, spinning aus, use_cls aus)",
                _ORT_INTRA_THREADS,
                _ORT_INTER_THREADS,
            )
    return _ENGINE


def _create_engine() -> Any:
    _patch_ort_spinning()
    try:
        from rapidocr import RapidOCR
    except ImportError:
        from rapidocr_onnxruntime import RapidOCR

        return _create_legacy_engine(RapidOCR)
    return RapidOCR(
        params={
            "Global.use_cls": False,
            "EngineConfig.onnxruntime.intra_op_num_threads": _ORT_INTRA_THREADS,
            "EngineConfig.onnxruntime.inter_op_num_threads": _ORT_INTER_THREADS,
        }
    )


def _create_legacy_engine(rapid_cls: Any) -> Any:
    try:
        return rapid_cls(
            intra_op_num_threads=_ORT_INTRA_THREADS,
            inter_op_num_threads=_ORT_INTER_THREADS,
        )
    except TypeError:
        return rapid_cls()


def _patch_ort_spinning() -> None:
    """Schaltet das aktive Warten der ONNX-Threadpools ab. Greift erst beim Session-Start."""
    try:
        from onnxruntime import ExecutionMode
        from rapidocr.inference_engine.onnxruntime.main import OrtInferSession
    except Exception:
        log.debug("ONNX-Spinning-Patch übersprungen", exc_info=True)
        return
    if getattr(OrtInferSession, "_poe_spin_patched", False):
        return
    original = OrtInferSession._init_sess_opts

    def _init_sess_opts(cfg: Any) -> Any:
        sess_opt = original(cfg)
        sess_opt.intra_op_num_threads = _ORT_INTRA_THREADS
        sess_opt.inter_op_num_threads = _ORT_INTER_THREADS
        sess_opt.execution_mode = ExecutionMode.ORT_SEQUENTIAL
        for key in (
            "session.intra_op.allow_spinning",
            "session.inter_op.allow_spinning",
            "session.intra_op.spin_duration_us",
            "session.inter_op.spin_duration_us",
        ):
            sess_opt.add_session_config_entry(key, "0")
        return sess_opt

    OrtInferSession._init_sess_opts = staticmethod(_init_sess_opts)
    OrtInferSession._poe_spin_patched = True


def _to_line(item, origin_x: int, origin_y: int) -> TextLine | None:
    box, text, score = item
    text = str(text).strip()
    if not text:
        return None
    xs = [float(point[0]) for point in box]
    ys = [float(point[1]) for point in box]
    x1, y1, x2, y2 = min(xs), min(ys), max(xs), max(ys)
    return TextLine(
        text,
        origin_x + int(round(x1)),
        origin_y + int(round(y1)),
        max(1, int(round(x2 - x1))),
        max(1, int(round(y2 - y1))),
        float(score),
    )


def _center_y(line: TextLine) -> float:
    return line.y + line.height / 2.0
