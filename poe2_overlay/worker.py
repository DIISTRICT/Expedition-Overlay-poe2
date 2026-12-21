from __future__ import annotations

import ctypes
import logging
import threading
import time
from dataclasses import replace

import cv2
import numpy as np
from PyQt6.QtCore import QThread, pyqtSignal

from poe2_overlay.runtime_limits import limit_opencv_threads

limit_opencv_threads()

from poe2_overlay.capture import ScreenGrabber
from poe2_overlay.config import AppConfig, Region
from poe2_overlay.detector import TriggerDetector, TriggerHit
from poe2_overlay.hotkeys import ManualTrigger
from poe2_overlay.models import OverlayFrame, PriceTag, TextLine
from poe2_overlay.ocr_reader import OCR_METER, OcrReader, sample_lines
from poe2_overlay.pricing import PriceBook, PriceDetail, best_price_indices, format_total, league_cache_path

log = logging.getLogger(__name__)

_SIG_SIZE = (160, 120)
_CHANGE_DELTA = 18
_CHANGE_FRACTION = 0.005
_IDLE_WAIT_S = 1.5
_ACTIVE_WAIT_S = 0.25
_LURK_MIN_S = 0.4
_LURK_MAX_S = 0.6
_FOCUS_INTERVAL_S = 1.5


class VisibilityGate:
    """Öffnen, Schließen und F8, ohne den Speicher-Knopf mit dem manuellen Modus zu vermischen."""

    def __init__(self, close_misses: int = 2) -> None:
        self.close_misses = max(1, int(close_misses))
        self.stable_open = False
        self.misses = 0
        self.signature: np.ndarray | None = None
        self.forced = False
        self.force_dirty = False

    def toggle_forced(self) -> bool:
        self.forced = not self.forced
        self.force_dirty = self.forced
        return self.forced

    def apply_settings_save(self) -> None:
        """Config übernehmen und neu zeichnen. `forced` bleibt unangetastet."""
        self.signature = None
        if self.forced:
            self.force_dirty = True

    def observe(self, detected: bool) -> str | None:
        """`opened` beim Übergang zu, `closed` nach genug Fehlversuchen."""
        if detected:
            opened = not self.stable_open
            self.misses = 0
            self.stable_open = True
            if opened:
                self.signature = None
                return "opened"
            return None
        self.misses += 1
        if self.stable_open and self.misses >= self.close_misses:
            self.stable_open = False
            self.signature = None
            return "closed"
        return None

    def wants_hide(self) -> bool:
        return (not self.stable_open) and (not self.forced)


def resolve_scan_lines(
    lines: list[TextLine],
    demo_overlay: bool,
    samples: list[TextLine],
) -> tuple[list[TextLine], str]:
    """Beispielzeilen nur mit --demo-overlay. Sonst bleibt ein leerer Scan unsichtbar."""
    if lines:
        return lines, "OCR"
    if demo_overlay and samples:
        return samples, "Beispielpreise"
    return [], "OCR"


def empty_overlay_frame() -> OverlayFrame:
    return OverlayFrame([], None)


class ScanWorker(QThread):
    tags_changed = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(
        self,
        config: AppConfig,
        manual: ManualTrigger,
        league: str | None = None,
        *,
        demo_overlay: bool = False,
        debug_trigger: bool = False,
    ) -> None:
        super().__init__()
        self._config = config
        self._manual = manual
        self._demo_overlay = bool(demo_overlay)
        self._debug_trigger = bool(debug_trigger)
        self._lock = threading.Lock()
        pricing = config.pricing
        self._league = league or (
            pricing.known_leagues[0] if pricing.league.casefold() == "auto" else pricing.league
        )
        cache_dir = pricing.cache_dir or (config.project_root / "data" / "cache")
        self._book = PriceBook(
            league_cache_path(cache_dir, self._league),
            fuzzy_threshold=pricing.fuzzy_threshold,
            auto_reload=pricing.auto_reload,
            currency_unit=pricing.currency_unit,
            fallback_path=pricing.path,
        )
        self._show_unknown = pricing.show_unknown
        self._currency_unit = pricing.currency_unit
        self._price_gap = config.overlay.price_gap_px
        self._auto_detect = config.ui.auto_detect
        self._settings_dirty = False
        self._grabber: ScreenGrabber | None = None
        self._shown_key: tuple | None = None

    def run(self) -> None:
        try:
            self._loop()
        except Exception as exc:
            log.exception("Scan-Schleife abgebrochen")
            self.failed.emit(str(exc))
        finally:
            if self._grabber is not None:
                self._grabber.close()
                self._grabber = None

    def request_stop(self) -> None:
        self.requestInterruption()
        self._manual.wake.set()

    def set_league(self, league: str) -> None:
        league = (league or "").strip()
        if not league or league.casefold() == "auto":
            return
        cache_dir = self._config.pricing.cache_dir or (self._config.project_root / "data" / "cache")
        with self._lock:
            self._league = league
            self._book.set_path(league_cache_path(cache_dir, league), self._config.pricing.path)
            self._book.set_currency_unit(self._currency_unit)
            self._settings_dirty = True
        log.info("Preis-Cache gewechselt: %s", league)
        self._manual.wake.set()

    def set_show_unknown(self, enabled: bool) -> None:
        self._mark_settings(show_unknown=bool(enabled))

    def set_currency_unit(self, unit: str) -> None:
        unit = (unit or "auto").strip().lower() or "auto"
        with self._lock:
            self._currency_unit = unit
            self._book.set_currency_unit(unit)
            self._settings_dirty = True
        self._manual.wake.set()

    def set_price_gap(self, pixels: int) -> None:
        self._mark_settings(price_gap=max(0, int(pixels)))

    def set_auto_detect(self, enabled: bool) -> None:
        enabled = bool(enabled)
        self._mark_settings(auto_detect=enabled)
        log.info("Auto-Erkennung: %s", "an" if enabled else "aus")

    def set_capture_regions(
        self,
        search_width: float,
        search_height: float,
        options_width: float,
        options_height: float,
    ) -> None:
        """Breite und Höhe als Anteil am Monitor (0–1). Position und Einheit bleiben."""
        with self._lock:
            search = self._config.trigger.search_region
            options = self._config.options_region
            self._config = replace(
                self._config,
                trigger=replace(
                    self._config.trigger,
                    search_region=Region(
                        search.unit,
                        search.x,
                        search.y,
                        search_width,
                        search_height,
                    ),
                ),
                options_region=Region(
                    options.unit,
                    options.x,
                    options.y,
                    options_width,
                    options_height,
                ),
            )
            self._settings_dirty = True
        self._manual.wake.set()

    def poke(self) -> None:
        """Weckt die Schleife, ohne den manuellen F8-Trigger umzuschalten."""
        with self._lock:
            self._settings_dirty = True
        self._manual.wake.set()

    def snapshot(self) -> dict:
        with self._lock:
            data = self._book.snapshot()
            data["selected_league"] = self._league
            data["show_unknown"] = self._show_unknown
            data["currency_unit"] = self._currency_unit
            data["auto_detect"] = self._auto_detect
            data["price_gap_px"] = self._price_gap
            return data

    def _mark_settings(self, **changes) -> None:
        with self._lock:
            if "show_unknown" in changes:
                self._show_unknown = changes["show_unknown"]
            if "price_gap" in changes:
                self._price_gap = changes["price_gap"]
            if "auto_detect" in changes:
                self._auto_detect = changes["auto_detect"]
            self._settings_dirty = True
        self._manual.wake.set()

    def _note_book_changes(self) -> bool:
        with self._lock:
            changed = self._book.reload_if_changed()
            dirty = self._settings_dirty
            self._settings_dirty = False
            return changed or dirty

    def _loop(self) -> None:
        config = self._config
        grabber = ScreenGrabber(config.monitor_index)
        self._grabber = grabber
        detector = TriggerDetector(config.trigger, debug=self._debug_trigger)
        reader = OcrReader(config.ocr)
        options_box = config.options_region.to_abs(grabber.monitor)
        search_box = config.trigger.search_region.to_abs(grabber.monitor)
        lurk_s = _lurk_seconds(config.poll_interval_ms)
        log.info(
            "Poll Lauer %.0f ms, aktiv %.0f ms, Leerlauf %.0f ms | Suche %s | Optionen %s | Liga %s",
            lurk_s * 1000,
            _ACTIVE_WAIT_S * 1000,
            _IDLE_WAIT_S * 1000,
            _fmt_box(search_box),
            _fmt_box(options_box),
            self._league,
        )

        gate = VisibilityGate(config.close_misses)
        focus = _ForegroundGate()
        showing = False

        while not self.isInterruptionRequested():
            report = OCR_METER.take_report()
            if report:
                log.info(report)

            with self._lock:
                auto_detect = self._auto_detect
            if not _scan_allowed(auto_detect, gate.forced, focus):
                reason = (
                    "Scan pausiert"
                    if not auto_detect and not gate.forced
                    else "Spiel nicht im Vordergrund"
                )
                showing = self._release_overlay(gate, showing, reason)
                self._manual.wake.wait(_IDLE_WAIT_S)
                self._manual.wake.clear()
                if self.isInterruptionRequested():
                    break
                if self._manual.consume():
                    forced = gate.toggle_forced()
                    log.info("Manueller Trigger: %s", "an" if forced else "aus")
                with self._lock:
                    auto_detect = self._auto_detect
                if not _scan_allowed(auto_detect, gate.forced, focus, force_focus=True):
                    continue
            else:
                interval = _ACTIVE_WAIT_S if gate.stable_open else lurk_s
                self._manual.wake.wait(interval)
                self._manual.wake.clear()
                if self.isInterruptionRequested():
                    break
                if self._manual.consume():
                    forced = gate.toggle_forced()
                    log.info("Manueller Trigger: %s", "an" if forced else "aus")

            with self._lock:
                auto_detect = self._auto_detect
                search_region = self._config.trigger.search_region
                options_region = self._config.options_region
            detector.set_search_region(search_region)
            options_box = options_region.to_abs(grabber.monitor)
            if auto_detect:
                hit = detector.check(grabber)
            else:
                hit = TriggerHit(False, 0.0, "Automatik pausiert")
            event = gate.observe(hit.detected)
            if event == "opened":
                log.info("Remnant-Fenster erkannt (%s)", hit.detail)
            elif event == "closed":
                log.info("Remnant-Fenster geschlossen (%s)", hit.detail)

            if self._note_book_changes():
                gate.apply_settings_save()

            if gate.wants_hide():
                if showing:
                    self._emit_frame(empty_overlay_frame(), "geschlossen")
                    showing = False
                gate.signature = None
                continue

            should_read = False
            frame = None
            if gate.stable_open:
                frame = grabber.grab(options_box)
                current = _signature(frame)
                if gate.signature is None or _changed(gate.signature, current):
                    gate.signature = current
                    should_read = True
                    gate.force_dirty = False
            elif gate.force_dirty:
                gate.force_dirty = False
                frame = grabber.grab(options_box)
                should_read = True

            if not should_read or frame is None:
                continue

            lines = reader.read(frame, options_box[0], options_box[1])
            samples: list[TextLine] = []
            if not lines and self._demo_overlay:
                samples = sample_lines(options_box, self._sample_texts())
            lines, source = resolve_scan_lines(lines, self._demo_overlay, samples)
            if source == "Beispielpreise":
                log.info("Demo-Overlay: Beispielzeilen (CLI --demo-overlay).")
            tags, total = self._price_lines(lines)
            if not tags:
                if showing:
                    self._emit_frame(empty_overlay_frame(), source)
                    showing = False
                else:
                    log.info("Keine brauchbare Optionszeile erkannt, Overlay bleibt aus")
                continue
            self._emit_frame(OverlayFrame(tags, total), source)
            showing = True

    def _sample_texts(self) -> list[str]:
        with self._lock:
            return self._book.sample_texts()

    def _price_lines(self, lines: list[TextLine]) -> tuple[list[PriceTag], str | None]:
        with self._lock:
            self._book.reload_if_changed()
            gap = self._price_gap
            show_unknown = self._show_unknown
            rows: list[tuple[TextLine, str, PriceDetail]] = []
            for line in lines:
                detail = self._book.lookup_detail(line.text)
                if detail.formatted is None:
                    if not show_unknown:
                        continue
                    price = self._book.unknown
                    detail = PriceDetail(price, None, None, {}, detail.quantity, False, False)
                else:
                    price = detail.formatted
                log.info("Zeile: %s -> %s", line.text, price)
                rows.append((line, price, detail))
            details = [detail for _, _, detail in rows]
            best = set(best_price_indices(details, self._book.rates))
            tags = [
                PriceTag(
                    text=line.text,
                    price=price,
                    x=line.x + line.width + gap,
                    y=line.y,
                    height=line.height,
                    highlight=index in best,
                )
                for index, (line, price, _) in enumerate(rows)
            ]
            total = format_total(details, self._book.rates, self._currency_unit)
            return tags, total

    def _release_overlay(self, gate: VisibilityGate, showing: bool, reason: str) -> bool:
        gate.stable_open = False
        gate.misses = 0
        gate.signature = None
        if showing:
            self._emit_frame(empty_overlay_frame(), reason)
        return False

    def _emit_frame(self, frame: OverlayFrame, source: str) -> None:
        key = (
            tuple((tag.text, tag.price, tag.x, tag.y, tag.height, tag.highlight) for tag in frame.tags),
            frame.total if frame.tags else None,
        )
        if key == self._shown_key:
            return
        self._shown_key = key
        if frame.total:
            log.info("%s: %d Preis-Marken, %s", source, len(frame.tags), frame.total)
        else:
            log.info("%s: %d Preis-Marken", source, len(frame.tags))
        self.tags_changed.emit(frame)


def _signature(image_bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(image_bgr, cv2.COLOR_BGR2GRAY)
    return cv2.resize(gray, _SIG_SIZE, interpolation=cv2.INTER_AREA)


def _changed(previous: np.ndarray, current: np.ndarray) -> bool:
    """Anteil deutlich geänderter Pixel. Ein Mittelwert über das ganze Pergament übersieht einzelne Zeilen."""
    if previous.shape != current.shape:
        return True
    delta = np.abs(previous.astype(np.int16) - current.astype(np.int16))
    return float((delta > _CHANGE_DELTA).mean()) >= _CHANGE_FRACTION


def _fmt_box(box: tuple[int, int, int, int]) -> str:
    return f"{box[2]}x{box[3]} @ ({box[0]},{box[1]})"


def _lurk_seconds(poll_ms: int) -> float:
    return min(_LURK_MAX_S, max(_LURK_MIN_S, float(poll_ms) / 1000.0))


def _scan_allowed(
    auto_detect: bool,
    forced: bool,
    focus: _ForegroundGate,
    *,
    force_focus: bool = False,
) -> bool:
    """F8-Zwang scannt sofort. Automatik nur, solange Path of Exile 2 vorne liegt."""
    if forced:
        return True
    if not auto_detect:
        return False
    return focus.game_focused(force=force_focus)


def title_is_poe2(title: str) -> bool:
    return "path of exile 2" in (title or "").casefold()


def poe2_is_foreground() -> bool:
    """GetForegroundWindow. win32gui, falls installiert, sonst dieselbe user32-Funktion."""
    try:
        import win32gui
    except ImportError:
        win32gui = None
    try:
        if win32gui is not None:
            return title_is_poe2(win32gui.GetWindowText(win32gui.GetForegroundWindow()))
        return title_is_poe2(_foreground_title())
    except Exception:
        log.debug("Vordergrundfenster nicht lesbar", exc_info=True)
        return False


def _foreground_title() -> str:
    user32 = ctypes.windll.user32
    get_fg = user32.GetForegroundWindow
    get_len = user32.GetWindowTextLengthW
    get_text = user32.GetWindowTextW
    get_fg.restype = ctypes.c_void_p
    get_len.argtypes = [ctypes.c_void_p]
    get_len.restype = ctypes.c_int
    get_text.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_int]
    get_text.restype = ctypes.c_int
    hwnd = get_fg()
    if not hwnd:
        return ""
    length = int(get_len(hwnd) or 0)
    buf = ctypes.create_unicode_buffer(max(1, length + 1))
    get_text(hwnd, buf, len(buf))
    return buf.value


class _ForegroundGate:
    def __init__(self) -> None:
        self._checked = 0.0
        self._focused = False
        self._seen = False

    def game_focused(self, *, force: bool = False) -> bool:
        now = time.monotonic()
        if not force and self._seen and (now - self._checked) < _FOCUS_INTERVAL_S:
            return self._focused
        self._checked = now
        focused = poe2_is_foreground()
        if not self._seen or focused != self._focused:
            log.info("Path of Exile 2 im Vordergrund: %s", "ja" if focused else "nein")
        self._seen = True
        self._focused = focused
        return focused
