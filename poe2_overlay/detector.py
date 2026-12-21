from __future__ import annotations

import logging
import time
from dataclasses import dataclass, replace

import cv2
import numpy as np

from poe2_overlay.runtime_limits import limit_opencv_threads

limit_opencv_threads()

from poe2_overlay.capture import ScreenGrabber
from poe2_overlay.config import OcrConfig, Region, TriggerConfig
from poe2_overlay.translations import title_matches

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class TriggerHit:
    detected: bool
    score: float
    detail: str


class TriggerDetector:
    def __init__(self, config: TriggerConfig, debug: bool = False) -> None:
        self._config = config
        self._debug = bool(debug)
        self._template: np.ndarray | None = None
        self._warned_missing = False
        self._warned_fit = False
        self._last_logged = 0.0
        self._last_detected: bool | None = None
        self._title_reader = None
        self._roi_sig: np.ndarray | None = None
        self._roi_hit: TriggerHit | None = None
        self._title_ocr_at = 0.0
        if config.mode == "template":
            self._template = self._load_template(config.template_path)

    def set_search_region(self, region: Region) -> None:
        if region == self._config.search_region:
            return
        self._config = replace(self._config, search_region=region)
        self._warned_fit = False
        self._roi_sig = None
        self._roi_hit = None
        self._title_ocr_at = 0.0

    def check(self, grabber: ScreenGrabber) -> TriggerHit:
        if self._config.mode == "pixel":
            return self._check_pixel(grabber)
        return self._check_template(grabber)

    def _check_template(self, grabber: ScreenGrabber) -> TriggerHit:
        box = self._config.search_region.to_abs(grabber.monitor)
        frame = grabber.grab(box)
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        signature = _roi_signature(gray)
        if self._roi_hit is not None and not _roi_changed(self._roi_sig, signature):
            return self._roi_hit
        self._roi_sig = signature
        hit = self._match_template(frame, gray)
        self._roi_hit = hit
        return hit

    def _match_template(self, frame: np.ndarray, haystack: np.ndarray) -> TriggerHit:
        score = 0.0
        if self._template is None:
            if not self._warned_missing:
                log.warning(
                    "Template fehlt (%s). Es wird nur noch die Titelzeile per OCR geprüft.",
                    self._config.template_path,
                )
                self._warned_missing = True
        else:
            needle = self._template
            if needle.shape[0] > haystack.shape[0] or needle.shape[1] > haystack.shape[1]:
                if not self._warned_fit:
                    log.info(
                        "Template %dx%d ist größer als die Suchregion %dx%d und wird dafür herunterskaliert.",
                        needle.shape[1],
                        needle.shape[0],
                        haystack.shape[1],
                        haystack.shape[0],
                    )
                    self._warned_fit = True
            score = _best_match(haystack, needle, self._config.scales)
            if score >= self._config.threshold:
                self._log_score(True, score)
                return TriggerHit(True, score, f"template {score:.3f}")
        if self._title_ocr_due() and self._title_in_frame(frame):
            found = max(score, self._config.threshold)
            self._log_score(True, found)
            return TriggerHit(True, found, "ocr-title")
        detail = "template fehlt" if self._template is None else f"template {score:.3f}"
        self._log_score(False, score)
        return TriggerHit(False, score, detail)

    def _title_ocr_due(self) -> bool:
        """Offenes Fenster sofort nachprüfen. Sonst höchstens alle 1,5 s, und nur nach einem Pixel-Diff."""
        previous = self._roi_hit
        if previous is not None and previous.detected:
            return True
        now = time.monotonic()
        if now - self._title_ocr_at < 1.5:
            return False
        self._title_ocr_at = now
        return True

    def _title_in_frame(self, frame_bgr: np.ndarray) -> bool:
        """OCR-Fallback, wenn die englische Vorlage nicht trifft. Fünf Client-Titel."""
        try:
            if self._title_reader is None:
                from poe2_overlay.ocr_reader import OcrReader

                self._title_reader = OcrReader(OcrConfig(min_score=0.30, line_y_tolerance_px=12))
            lines = self._title_reader.read(frame_bgr, 0, 0)
        except Exception:
            log.debug("Titel-OCR fehlgeschlagen", exc_info=True)
            return False
        text = " ".join(line.text for line in lines)
        return bool(text) and title_matches(text)

    def _check_pixel(self, grabber: ScreenGrabber) -> TriggerHit:
        probe = self._config.pixel_probe
        cx, cy = probe.origin(grabber.monitor)
        half = max(1, probe.sample // 2)
        box = (
            cx - half,
            cy - half,
            probe.sample,
            probe.sample,
        )
        mon = grabber.monitor
        ml, mt = int(mon["left"]), int(mon["top"])
        mr, mb = ml + int(mon["width"]), mt + int(mon["height"])
        x1 = min(max(box[0], ml), mr - 1)
        y1 = min(max(box[1], mt), mb - 1)
        x2 = min(max(box[0] + box[2], x1 + 1), mr)
        y2 = min(max(box[1] + box[3], y1 + 1), mb)
        patch = grabber.grab((x1, y1, x2 - x1, y2 - y1))
        mean = patch.reshape(-1, 3).mean(axis=0)
        target = np.array(probe.color_bgr, dtype=np.float32)
        distance = float(np.max(np.abs(mean - target)))
        detected = distance <= probe.tolerance
        score = max(0.0, 1.0 - distance / 255.0)
        self._log_score(detected, score)
        return TriggerHit(detected, score, f"pixel Δ{distance:.1f}")

    def _log_score(self, detected: bool, score: float) -> None:
        """Echte Zustandswechsel immer. Mit --debug-trigger zusätzlich höchstens alle 2 s."""
        previous = self._last_detected
        self._last_detected = detected
        changed = previous is not None and detected != previous
        if not self._debug and not changed:
            return
        now = time.monotonic()
        if self._debug and not changed and now - self._last_logged < 2.0:
            return
        self._last_logged = now
        log.info(
            "Trigger-Score %.3f / Schwelle %.2f (%s)",
            score,
            self._config.threshold,
            "Treffer" if detected else "kein Treffer",
        )

    @staticmethod
    def _load_template(path) -> np.ndarray | None:
        if not path.is_file():
            return None
        image = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        if image is None or image.size == 0:
            log.warning("Template konnte nicht gelesen werden: %s", path)
            return None
        if float(image.std()) < 2.0:
            log.warning(
                "Template %s ist nahezu einfarbig. Template-Matching braucht sichtbaren Kontrast.",
                path,
            )
        else:
            log.info(
                "Template %s geladen (%dx%d, Kontrast %.1f)",
                path.name,
                image.shape[1],
                image.shape[0],
                float(image.std()),
            )
        return image


_ROI_SIG = (160, 120)
_ROI_DELTA = 18
_ROI_FRACTION = 0.005


def _roi_signature(gray: np.ndarray) -> np.ndarray:
    return cv2.resize(gray, _ROI_SIG, interpolation=cv2.INTER_AREA)


def _roi_changed(previous: np.ndarray | None, current: np.ndarray) -> bool:
    """Gleiches Kriterium wie der Options-Diff: nur deutliche Pixeländerungen zählen."""
    if previous is None or previous.shape != current.shape:
        return True
    delta = np.abs(previous.astype(np.int16) - current.astype(np.int16))
    return float((delta > _ROI_DELTA).mean()) >= _ROI_FRACTION


def _best_match(haystack: np.ndarray, needle: np.ndarray, scales: tuple[float, ...]) -> float:
    """TM_CCOEFF_NORMED ist gegen gleichmäßige Abdunklung (Pause) weitgehend stabil.

    Passt die Vorlage nicht in die Suchregion, wird sie zusätzlich herunterskaliert.
    """
    use_scales = list(scales)
    needle_h, needle_w = needle.shape[:2]
    hay_h, hay_w = haystack.shape[:2]
    if needle_h > 1 and needle_w > 1 and (needle_h > hay_h or needle_w > hay_w):
        fit = min(hay_h / needle_h, hay_w / needle_w) * 0.98
        if fit >= 0.45:
            use_scales.append(fit)
    best = 0.0
    for scale in use_scales:
        templ = needle
        if scale != 1.0:
            interp = cv2.INTER_AREA if scale < 1.0 else cv2.INTER_CUBIC
            templ = cv2.resize(needle, None, fx=scale, fy=scale, interpolation=interp)
        if templ.shape[0] < 2 or templ.shape[1] < 2:
            continue
        if templ.shape[0] > haystack.shape[0] or templ.shape[1] > haystack.shape[1]:
            continue
        result = cv2.matchTemplate(haystack, templ, cv2.TM_CCOEFF_NORMED)
        _min_val, max_val, _min_loc, _max_loc = cv2.minMaxLoc(result)
        if max_val > best:
            best = float(max_val)
    return best
