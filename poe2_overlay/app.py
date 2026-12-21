from __future__ import annotations

import ctypes
import json
import logging
import sys
import threading
import traceback
from dataclasses import replace
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PyQt6.QtCore import QThread, QTimer, pyqtSignal
from PyQt6.QtGui import QIcon
from PyQt6.QtWidgets import QApplication

from poe2_overlay.capture import describe_monitors
from poe2_overlay.config import (
    Region,
    bind_runtime_paths,
    load_config,
    log_file_path,
    prepare_user_data,
    resource_path,
    save_config,
)
from poe2_overlay.updater import UpdateController
from poe2_overlay.version import APP_MUTEX_NAME, APP_USER_MODEL_ID, APP_VERSION
from poe2_overlay.hotkeys import HotkeyService, ManualTrigger
from poe2_overlay.i18n import set_language, tr
from poe2_overlay.models import OverlayFrame
from poe2_overlay.overlay import PriceOverlay, screen_for_monitor
from poe2_overlay.price_sync import fetch_leagues, resolve_league, sync_prices
from poe2_overlay.pricing import league_cache_path
from poe2_overlay.settings_window import SettingsWindow
from poe2_overlay.worker import ScanWorker

log = logging.getLogger(__name__)
_MUTEX_HANDLE: int | None = None


class PriceSyncThread(QThread):
    succeeded = pyqtSignal(object)
    failed = pyqtSignal(str)

    def __init__(self, **kwargs) -> None:
        super().__init__()
        self._kwargs = kwargs

    def run(self) -> None:
        try:
            result = sync_prices(**self._kwargs)
        except Exception as exc:
            log.exception("Preis-Sync abgebrochen")
            self.failed.emit(str(exc))
            return
        if not result.ok:
            self.failed.emit(result.error or "Sync fehlgeschlagen")
            return
        self.succeeded.emit(result)


class SyncSchedule:
    """Intervall-Timer und Überlappungsschutz. Fehler lassen `timer_active` unverändert."""

    def __init__(self) -> None:
        self.timer_active = False
        self.busy = False
        self.pending = False
        self.interval_ms = 1_800_000

    def configure(self, enabled: bool, interval_min: int) -> int:
        self.interval_ms = max(1, int(interval_min)) * 60_000
        self.timer_active = bool(enabled)
        return self.interval_ms

    def request(self) -> str:
        if self.busy:
            self.pending = True
            return "busy"
        self.busy = True
        return "start"

    def finish(self, ok: bool) -> str:
        self.busy = False
        if self.pending:
            self.pending = False
            return "restart"
        return "idle" if ok else "keep-timer"


def cache_needs_sync(path: Path, interval_min: int, now: datetime | None = None) -> tuple[bool, str]:
    """Ob der Cache sofort synchronisiert werden muss. Zeitvergleich strikt in UTC."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    now = now.astimezone(timezone.utc)
    limit_min = max(1, int(interval_min))
    if not path.is_file():
        return True, f"Cache-Datei fehlt ({path.name})"
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return True, "Cache-Datei ist ungültig"
    updated = raw.get("updated_at") if isinstance(raw, dict) else None
    if updated is None or str(updated).strip() == "":
        return True, "updated_at ist leer"
    moment = _parse_utc(updated)
    if moment is None:
        return True, "updated_at ist ungültig"
    age_s = (now - moment).total_seconds()
    if age_s >= limit_min * 60:
        return True, f"Cache ist {age_s / 60:.0f} min alt (Intervall {limit_min} min, UTC)"
    return False, f"Cache ist {max(0.0, age_s) / 60:.0f} min alt, jünger als {limit_min} min (UTC)"


def _parse_utc(value) -> datetime | None:
    text = str(value).strip().replace("Z", "+00:00")
    if not text:
        return None
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return moment.astimezone(timezone.utc)


class _NullStream:
    """Ersatz für sys.stdout/sys.stderr, die bei --noconsole None sind."""

    encoding = "utf-8"

    def write(self, text: str) -> int:
        return len(text or "")

    def flush(self) -> None:
        return None

    def isatty(self) -> bool:
        return False


def _ensure_stdio() -> None:
    if sys.stdout is None:
        sys.stdout = _NullStream()
    if sys.stderr is None:
        sys.stderr = _NullStream()


def _install_excepthooks() -> None:
    def _persist(prefix: str, exc_type, exc, tb) -> None:
        logger = logging.getLogger("poe2_overlay.crash")
        if logging.getLogger().handlers or logger.handlers:
            logger.critical("%s", prefix, exc_info=(exc_type, exc, tb))
            return
        try:
            path = log_file_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as handle:
                handle.write(f"{datetime.now():%H:%M:%S} CRITICAL {prefix}\n")
                traceback.print_exception(exc_type, exc, tb, file=handle)
        except Exception:
            return

    def _sys_hook(exc_type, exc, tb) -> None:
        if exc_type is KeyboardInterrupt:
            sys.__excepthook__(exc_type, exc, tb)
            return
        _persist("Unbehandelte Ausnahme", exc_type, exc, tb)

    def _thread_hook(args: threading.ExceptHookArgs) -> None:
        name = getattr(args.thread, "name", "?")
        _persist(f"Unbehandelte Thread-Ausnahme in {name}", args.exc_type, args.exc_value, args.exc_traceback)

    sys.excepthook = _sys_hook
    threading.excepthook = _thread_hook


def main(argv: list[str] | None = None) -> int:
    _ensure_stdio()
    _install_excepthooks()
    args = list(sys.argv[1:] if argv is None else argv[1:])
    if "--self-test" in args:
        from poe2_overlay.selftest import run_self_test

        return run_self_test()
    if "--dump-monitors" in args:
        for line in describe_monitors():
            print(line)
        return 0

    _configure_logging()
    user_root = prepare_user_data()
    config_path = user_root / "config.json"
    if "--config" in args:
        config_path = Path(args[args.index("--config") + 1])
    config = bind_runtime_paths(load_config(config_path, config_path.parent))
    set_language(config.ui.language)
    demo_overlay = "--demo-overlay" in args
    debug_trigger = "--debug-trigger" in args
    if "--sync-prices" in args:
        return _sync_once(config)
    if not acquire_single_instance():
        log.info("Overlay läuft bereits")
        return 0

    _enable_windows_dpi()
    _set_app_user_model_id()
    app = QApplication(["poe2-expedition-overlay"])
    app.setQuitOnLastWindowClosed(False)
    _apply_window_icon(app)

    available: list[str] = []
    if config.pricing.league.casefold() == "auto":
        try:
            available = fetch_leagues(list(config.pricing.known_leagues))
        except Exception:
            log.warning("Liga 'auto' konnte nicht aufgelöst werden", exc_info=True)
    league = resolve_league(config.pricing.league, config.pricing.known_leagues, available or None)

    overlay = PriceOverlay(config.overlay)
    manual = ManualTrigger()
    worker = ScanWorker(
        config,
        manual,
        league,
        demo_overlay=demo_overlay,
        debug_trigger=debug_trigger,
    )
    hotkeys = HotkeyService(
        config.trigger.fallback_hotkey,
        manual,
        config.ui.settings_hotkey,
    )
    panel = SettingsWindow(config, worker.snapshot)
    state = {"league": league, "thread": None, "again": False, "monitor": None}

    def on_tags(frame) -> None:
        if isinstance(frame, OverlayFrame):
            overlay.set_tags(list(frame.tags), frame.total)
            return
        if isinstance(frame, dict):
            overlay.set_tags(list(frame.get("tags") or []), frame.get("total"))
            return
        overlay.set_tags(list(frame or []))

    def on_failed(message: str) -> None:
        log.error("Scan fehlgeschlagen: %s", message)
        app.quit()

    def on_synced(result) -> None:
        ok = sum(1 for item in result.categories_status.values() if item.get("ok"))
        bad = sum(1 for item in result.categories_status.values() if not item.get("ok"))
        state["last_ok"] = True
        log.info(
            "Preise aktualisiert: %s, %d Einträge, Kategorien %d ok / %d fehlgeschlagen",
            result.league,
            result.total,
            ok,
            bad,
        )
        panel.set_sync_error(None)
        worker.poke()

    def on_sync_failed(message: str) -> None:
        state["last_ok"] = False
        log.warning("Preis-Sync offline oder unvollständig: %s", message)
        if schedule.timer_active:
            log.info("Auto-Preis-Sync-Timer bleibt aktiv")
        panel.set_sync_error(message)

    def start_sync() -> None:
        if schedule.request() == "busy":
            log.info("Preis-Sync läuft bereits, überlappender Lauf wird nachgezogen")
            return
        current = state["league"]
        cache_dir = config.pricing.cache_dir or (config.project_root / "data" / "cache")
        thread = PriceSyncThread(
            league=current,
            out_path=league_cache_path(cache_dir, current),
            seed_path=config.pricing.path,
            api_url=config.pricing.api_url,
            api_urls=list(config.pricing.api_urls),
            categories=list(config.pricing.categories),
            known_leagues=list(config.pricing.known_leagues),
        )
        thread.succeeded.connect(on_synced)
        thread.failed.connect(on_sync_failed)
        thread.finished.connect(_sync_finished)
        state["thread"] = thread
        state["last_ok"] = False
        log.info("Preis-Sync gestartet (%s)", current)
        thread.start()

    def _sync_finished() -> None:
        action = schedule.finish(bool(state.get("last_ok")))
        if action == "restart":
            QTimer.singleShot(0, start_sync)

    def on_league(name: str) -> None:
        state["league"] = name
        try:
            save_config(config_path, {"pricing": {"league": name}})
        except Exception:
            log.exception("Liga konnte nicht gespeichert werden")
        worker.set_league(name)
        start_sync()

    def on_display(values: dict) -> None:
        nonlocal config
        sync_enabled = bool(values.get("sync_enabled", config.pricing.sync_enabled))
        refresh_min = max(1, int(values.get("refresh_interval_min", config.pricing.refresh_interval_min)))
        show_total = bool(values.get("show_total", config.overlay.show_total))
        search_w = _percent_fraction(values.get("search_width_pct"), config.trigger.search_region.width)
        search_h = _percent_fraction(values.get("search_height_pct"), config.trigger.search_region.height)
        options_w = _percent_fraction(values.get("options_width_pct"), config.options_region.width)
        options_h = _percent_fraction(values.get("options_height_pct"), config.options_region.height)
        timer_changed = (
            sync_enabled != config.pricing.sync_enabled
            or refresh_min != config.pricing.refresh_interval_min
        )
        auto_download = bool(values.get("auto_download", config.updater.auto_download))
        language = str(values.get("language") or config.ui.language)
        scan_hotkey = str(values.get("scan_hotkey") or config.trigger.fallback_hotkey)
        menu_hotkey = str(values.get("settings_hotkey") or config.ui.settings_hotkey)
        hotkeys_changed = (
            scan_hotkey != config.trigger.fallback_hotkey or menu_hotkey != config.ui.settings_hotkey
        )
        try:
            save_config(
                config_path,
                {
                    "pricing": {
                        "currency_unit": values["currency_unit"],
                        "show_unknown": values["show_unknown"],
                        "sync_enabled": sync_enabled,
                        "refresh_interval_min": refresh_min,
                    },
                    "overlay": {
                        "font_size": values["font_size"],
                        "price_gap_px": values["price_gap_px"],
                        "show_total": show_total,
                    },
                    "ui": {
                        "auto_detect": values["auto_detect"],
                        "language": language,
                        "settings_hotkey": menu_hotkey,
                    },
                    "trigger": {
                        "fallback_hotkey": scan_hotkey,
                        "search_region": {"width": search_w, "height": search_h},
                    },
                    "options_region": {"width": options_w, "height": options_h},
                    "updater": {"auto_download": auto_download},
                },
            )
        except Exception:
            log.exception("Einstellungen konnten nicht gespeichert werden")
            return
        config = replace(
            config,
            pricing=replace(
                config.pricing,
                currency_unit=str(values["currency_unit"]),
                show_unknown=bool(values["show_unknown"]),
                sync_enabled=sync_enabled,
                refresh_interval_min=refresh_min,
            ),
            overlay=replace(
                config.overlay,
                font_size=int(values["font_size"]),
                price_gap_px=int(values["price_gap_px"]),
                show_total=show_total,
            ),
            ui=replace(
                config.ui,
                auto_detect=bool(values["auto_detect"]),
                language=language,
                settings_hotkey=menu_hotkey,
            ),
            trigger=replace(
                config.trigger,
                fallback_hotkey=scan_hotkey,
                search_region=_resized(config.trigger.search_region, search_w, search_h),
            ),
            options_region=_resized(config.options_region, options_w, options_h),
            updater=replace(config.updater, auto_download=auto_download),
        )
        controller.set_auto_download(auto_download)
        worker.set_show_unknown(values["show_unknown"])
        worker.set_currency_unit(values["currency_unit"])
        worker.set_price_gap(values["price_gap_px"])
        worker.set_auto_detect(values["auto_detect"])
        worker.set_capture_regions(search_w, search_h, options_w, options_h)
        overlay.update_style(font_size=values["font_size"], show_total=show_total)
        if panel.regions_visible():
            on_regions(True)
        if hotkeys_changed:
            hotkeys.rebind(scan_hotkey, menu_hotkey)
        set_language(language)
        if timer_changed:
            _arm_price_timer()
        panel.refresh_status()
        _announce_next_sync()
        log.info("Anzeige-Einstellungen übernommen")

    def on_regions(visible: bool) -> None:
        monitor = state["monitor"]
        if not visible or monitor is None:
            overlay.set_debug_regions(None)
            return
        overlay.set_debug_regions(
            {
                "search": config.trigger.search_region.to_abs(monitor),
                "options": config.options_region.to_abs(monitor),
            }
        )

    worker.tags_changed.connect(on_tags)
    worker.failed.connect(on_failed)
    panel.league_changed.connect(on_league)
    panel.refresh_requested.connect(start_sync)
    panel.display_saved.connect(on_display)
    def on_language(code: str) -> None:
        nonlocal config
        set_language(code)
        try:
            save_config(config_path, {"ui": {"language": code}})
        except Exception:
            log.exception("Sprache konnte nicht gespeichert werden")
            return
        config = replace(config, ui=replace(config.ui, language=code))
        _announce_next_sync()
        worker.poke()

    def on_hotkeys(scan: str, menu: str) -> None:
        nonlocal config
        try:
            save_config(
                config_path,
                {"trigger": {"fallback_hotkey": scan}, "ui": {"settings_hotkey": menu}},
            )
        except Exception:
            log.exception("Hotkeys konnten nicht gespeichert werden")
            return
        config = replace(
            config,
            trigger=replace(config.trigger, fallback_hotkey=scan),
            ui=replace(config.ui, settings_hotkey=menu),
        )
        if not hotkeys.rebind(scan, menu):
            log.warning("Hotkeys %s / %s konnten nicht neu gebunden werden", scan, menu)

    panel.regions_toggled.connect(on_regions)
    panel.manual_scan_requested.connect(manual.pulse)
    panel.quit_requested.connect(app.quit)
    panel.language_changed.connect(on_language)
    panel.hotkeys_changed.connect(on_hotkeys)
    hotkeys.bridge.settings_toggled.connect(panel.toggle)

    from poe2_overlay.capture import ScreenGrabber

    grabber = ScreenGrabber(config.monitor_index)
    try:
        state["monitor"] = dict(grabber.monitor)
        screen = screen_for_monitor(app, grabber.monitor)
        overlay.bind_monitor(grabber.monitor, screen)
        panel.place_on_screen(screen.availableGeometry())
        log.info(
            "Monitor %d, Qt-Screen %s, DPI-Faktor %.2f",
            config.monitor_index,
            screen.name(),
            screen.devicePixelRatio(),
        )
    finally:
        grabber.close()

    schedule = SyncSchedule()
    refresh_timer = QTimer(app)
    refresh_timer.setSingleShot(False)
    state["refresh_timer"] = refresh_timer
    app._price_refresh_timer = refresh_timer

    def _announce_next_sync() -> None:
        if not schedule.timer_active:
            message = tr("sync_off")
            log.info(message)
            panel.set_next_sync(message)
            return
        minutes = max(1, int(round(schedule.interval_ms / 60_000)))
        moment = datetime.now().astimezone() + timedelta(milliseconds=schedule.interval_ms)
        clock = moment.strftime("%H:%M")
        log.info(tr("sync_next_log", minutes=minutes, clock=clock))
        panel.set_next_sync(tr("next_sync", clock=clock))

    def _arm_price_timer() -> None:
        refresh_timer.stop()
        schedule.configure(config.pricing.sync_enabled, config.pricing.refresh_interval_min)
        if not schedule.timer_active:
            _announce_next_sync()
            return
        refresh_timer.setSingleShot(False)
        refresh_timer.setInterval(schedule.interval_ms)
        refresh_timer.start()
        _announce_next_sync()

    def on_refresh_tick() -> None:
        _announce_next_sync()
        start_sync()

    refresh_timer.timeout.connect(on_refresh_tick)

    controller = UpdateController(config.updater, user_root / "updates", APP_VERSION, parent=app)
    controller.status_changed.connect(panel.set_update_status)

    def on_manual_check() -> None:
        try:
            controller.check_now(manual=True)
        except Exception:
            log.exception("Manueller Update-Check abgebrochen")

    def _install_and_restart() -> None:
        try:
            if controller.launch_pending(restart_after=True):
                app.quit()
        except Exception:
            log.exception("Update konnte nicht installiert werden")

    def on_manual_prompt(payload: object) -> None:
        if not isinstance(payload, tuple) or len(payload) != 2:
            return
        kind, report = payload
        version = str(getattr(report, "remote", "") or "")
        notes = str(getattr(report, "notes", "") or "")
        try:
            if kind == "available":
                if panel.confirm_update_download(version, notes):
                    controller.start_manual_download()
                else:
                    log.info("Update-Download auf später verschoben")
                return
            if kind == "ready":
                choice = panel.confirm_update_ready(version, notes)
                log.info("Update-Dialog: %s", choice or "geschlossen")
                if choice == "now":
                    _install_and_restart()
                elif choice == "exit":
                    controller.install_on_exit()
                else:
                    controller.defer_install()
                return
            if kind == "install_now":
                if panel.confirm_install_now(version, notes):
                    _install_and_restart()
                else:
                    log.info("Neustart auf später verschoben, Installation beim Beenden bleibt aktiv")
        except Exception:
            log.exception("Update-Dialog abgebrochen")

    panel.update_check_requested.connect(on_manual_check)
    panel.update_install_requested.connect(_install_and_restart)
    controller.manual_prompt.connect(on_manual_prompt)
    controller.prepare_on_startup()
    if controller.should_schedule():
        QTimer.singleShot(5000, controller.check_now)
        update_timer = QTimer(app)
        update_timer.setInterval(max(1, int(config.updater.check_interval_hours)) * 3_600_000)
        update_timer.timeout.connect(lambda: controller.check_now())
        update_timer.start()
        state["update_timer"] = update_timer

    def shutdown() -> None:
        try:
            controller.launch_pending(restart_after=False)
        except Exception:
            log.exception("Update konnte beim Beenden nicht gestartet werden")
        update_timer = state.get("update_timer")
        if update_timer is not None:
            update_timer.stop()
        hotkeys.stop()
        panel.shutdown()
        refresh_timer.stop()
        worker.request_stop()
        worker.wait(2000)
        thread = state["thread"]
        if thread is not None and thread.isRunning():
            thread.wait(1500)

    app.aboutToQuit.connect(shutdown)
    hotkeys.start()
    worker.start()
    if not config.ui.start_minimized:
        panel.show()
    _arm_price_timer()
    cache_dir = config.pricing.cache_dir or (config.project_root / "data" / "cache")
    needs_sync, sync_reason = cache_needs_sync(
        league_cache_path(cache_dir, league),
        config.pricing.refresh_interval_min,
    )
    if config.pricing.sync_enabled and needs_sync:
        log.info("Initialer Preis-Sync startet: %s", sync_reason)
        QTimer.singleShot(0, start_sync)
    elif config.pricing.sync_enabled:
        log.info("Initialer Preis-Sync übersprungen: %s", sync_reason)
    else:
        log.info("Initialer Preis-Sync übersprungen: sync_enabled ist aus")
    log.info(
        "Overlay läuft. Modus '%s', Scan %s, Panel %s. Beenden über das Tray-Menü oder Strg+C.",
        config.trigger.mode,
        config.trigger.fallback_hotkey,
        config.ui.settings_hotkey,
    )
    return app.exec()


def _sync_once(config) -> int:
    _configure_logging()
    available = None
    if config.pricing.league.casefold() == "auto":
        available = fetch_leagues(list(config.pricing.known_leagues))
    league = resolve_league(config.pricing.league, config.pricing.known_leagues, available)
    cache_dir = config.pricing.cache_dir or (config.project_root / "data" / "cache")
    result = sync_prices(
        league=league,
        out_path=league_cache_path(cache_dir, league),
        seed_path=config.pricing.path,
        api_url=config.pricing.api_url,
        api_urls=list(config.pricing.api_urls),
        categories=list(config.pricing.categories),
        known_leagues=list(config.pricing.known_leagues),
    )
    ok = sum(1 for item in result.categories_status.values() if item.get("ok"))
    bad = sum(1 for item in result.categories_status.values() if not item.get("ok"))
    print(
        f"Liga {result.league} | Einträge {result.total} | "
        f"Kategorien ok {ok} / fehlgeschlagen {bad} | Datei {result.path}"
    )
    for name, item in result.categories_status.items():
        if item.get("ok"):
            print(f"  {name}: {item.get('count', 0)}")
        else:
            print(f"  {name}: FEHLER {item.get('error')}")
    if not result.ok:
        print(result.error or "Sync fehlgeschlagen")
        return 1
    return 0


def _percent_fraction(value, fallback: float) -> float:
    try:
        number = float(value) / 100.0
    except (TypeError, ValueError):
        return float(fallback)
    return min(0.90, max(0.02, number))


def _resized(region: Region, width: float, height: float) -> Region:
    return Region(region.unit, region.x, region.y, width, height)


def _configure_logging() -> None:
    _ensure_stdio()
    handlers: list[logging.Handler] = [logging.StreamHandler()]
    if getattr(sys, "frozen", False):
        try:
            path = log_file_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            handlers.append(logging.FileHandler(path, encoding="utf-8"))
        except OSError:
            pass
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
    )


def acquire_single_instance() -> bool:
    """Windows-Mutex. Derselbe Name steht in Inno Setup als AppMutex."""
    global _MUTEX_HANDLE
    try:
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
        kernel32.CreateMutexW.restype = ctypes.c_void_p
        kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
        kernel32.CloseHandle.restype = ctypes.c_bool
        handle = kernel32.CreateMutexW(None, False, APP_MUTEX_NAME)
    except Exception:
        log.debug("Single-Instance-Mutex nicht verfügbar", exc_info=True)
        return True
    if not handle:
        return True
    if ctypes.get_last_error() == 183:
        kernel32.CloseHandle(handle)
        return False
    _MUTEX_HANDLE = handle
    return True


def _set_app_user_model_id() -> None:
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        log.debug("AppUserModelID konnte nicht gesetzt werden", exc_info=True)


def _apply_window_icon(app: QApplication) -> None:
    path = resource_path("assets", "icon.ico")
    if not path.is_file():
        return
    icon = QIcon(str(path))
    if not icon.isNull():
        app.setWindowIcon(icon)


def _enable_windows_dpi() -> None:
    try:
        # PER_MONITOR_AWARE_V2, bevor Qt startet.
        ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
    except Exception:
        try:
            ctypes.windll.shcore.SetProcessDpiAwareness(2)
        except Exception:
            log.debug("DPI-Awareness konnte nicht gesetzt werden", exc_info=True)


if __name__ == "__main__":
    raise SystemExit(main())
