from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import cv2
import numpy as np

from poe2_overlay.app import SyncSchedule, cache_needs_sync
from poe2_overlay.config import load_config, project_root, save_config
from poe2_overlay.detector import _best_match
from poe2_overlay.models import OverlayFrame, TextLine
from poe2_overlay.ocr_reader import iter_ocr_items, merge_lines, sample_lines
from poe2_overlay.price_sync import build_jobs, resolve_league, sync_prices
from poe2_overlay.pricing import PriceBook, PriceDetail, best_price_indices, format_total, parse_option_line
from poe2_overlay.worker import (
    VisibilityGate,
    _changed,
    _lurk_seconds,
    _signature,
    empty_overlay_frame,
    resolve_scan_lines,
    title_is_poe2,
)


class _FakeOcr:
    def __init__(self) -> None:
        self.txts = ("Runic Monster Marker", "Pack size")
        self.boxes = np.array(
            [
                [[4, 10], [180, 10], [180, 28], [4, 28]],
                [[8, 40], [120, 42], [118, 60], [6, 58]],
            ],
            dtype=np.float32,
        )
        self.scores = (0.91, 0.2)


def run_self_test() -> int:
    root = project_root()
    config = load_config(root / "config.json", root)
    assert config.poll_interval_ms == 400
    assert config.trigger.mode == "template"
    assert config.trigger.fallback_hotkey == "<f5>"
    assert config.trigger.threshold == 0.80
    assert config.trigger.search_region.x == 0.06
    assert config.trigger.search_region.width == 0.19
    assert config.trigger.pixel_probe.color_bgr == (160, 170, 180)
    assert config.options_region.x == 0.105
    assert abs((config.options_region.y + config.options_region.height) - 0.595) < 1e-9
    assert config.pricing.league == "Conquerors of Wraeclast"
    assert config.pricing.currency_unit == "auto"
    assert config.pricing.categories == ("all",)
    assert config.ui.settings_hotkey == "<f6>"
    assert config.ui.language == "de"
    assert config.ui.start_minimized is True
    assert config.ui.show_tray_icon is True
    assert config.ui.auto_detect is True
    assert config.pricing.sync_enabled is True
    assert config.pricing.refresh_interval_min == 30
    assert config.overlay.show_total is True
    assert config.updater.enabled is True
    assert config.updater.auto_download is True
    assert config.updater.check_interval_hours == 6
    assert config.updater.manifest_url == (
        "https://github.com/DIISTRICT/Expedition-Overlay-poe2/releases/latest/download/version.json"
    )
    assert config.trigger.template_path.is_file()
    header = cv2.imread(str(config.trigger.template_path), cv2.IMREAD_GRAYSCALE)
    assert header is not None and header.size > 0
    assert float(header.std()) > 2.0

    monitor = {"left": 100, "top": 50, "width": 2000, "height": 1000}
    box = config.options_region.to_abs(monitor)
    assert box[0] >= monitor["left"]
    assert box[1] >= monitor["top"]
    assert box[2] > 100 and box[3] > 100

    _test_parsing()
    book = PriceBook(config.pricing.path)
    assert book.lookup("Verisium Pile") == "n/a"
    assert book.lookup("3x Verisium Pile") == "n/a"
    assert book.lookup("Warding Rune of Reinforcement") == "–"
    assert book.lookup("völlig unbekanntes Mod") is None

    items = list(iter_ocr_items(_FakeOcr()))
    assert len(items) == 2
    assert list(iter_ocr_items(([[ [[0, 0], [10, 0], [10, 8], [0, 8]], "Logbook", 0.8 ]], 0.01)))[0][1] == "Logbook"
    assert list(iter_ocr_items(None)) == []

    merged = merge_lines(
        [
            TextLine("Runic", 10, 10, 40, 16, 0.9),
            TextLine("Monster Marker", 54, 12, 90, 16, 0.8),
            TextLine("Logbook", 10, 80, 70, 16, 0.95),
        ],
        y_tolerance=14,
    )
    assert len(merged) == 2
    assert merged[0].text == "Runic Monster Marker"
    assert merged[1].text == "Logbook"

    samples = sample_lines((0, 0, 400, 300), book.sample_texts())
    assert len(samples) == 5
    assert book.lookup(samples[0].text) is not None

    haystack = np.zeros((80, 160), dtype=np.uint8)
    needle = np.zeros((16, 24), dtype=np.uint8)
    needle[:, :] = 40
    needle[2:14, 2:8] = 210
    needle[2:14, 16:22] = 245
    needle[7:10, :] = 170
    haystack[20:36, 40:64] = needle
    score = _best_match(haystack, needle, (1.0,))
    assert score > 0.99, score

    with tempfile.TemporaryDirectory() as folder:
        path = Path(folder) / "header.png"
        cv2.imwrite(str(path), needle)
        loaded = cv2.imread(str(path), cv2.IMREAD_GRAYSCALE)
        assert _best_match(haystack, loaded, (1.0,)) > 0.99
        _test_price_book(Path(folder))
        _test_price_sync(Path(folder))
        _test_save_config(Path(folder))
        _test_settings_window(config)

    frame = np.zeros((90, 120, 3), dtype=np.uint8)
    frame[:, :] = (10, 20, 30)
    other = frame.copy()
    other[:, :] = (230, 230, 230)
    sig_a = _signature(frame)
    sig_b = _signature(frame.copy())
    sig_c = _signature(other)
    assert sig_a.shape == (120, 160)
    assert not _changed(sig_a, sig_b)
    assert _changed(sig_a, sig_c)
    parchment = np.full((240, 320, 3), 140, np.uint8)
    text_change = parchment.copy()
    text_change[40:70, 30:200] = 20
    assert _changed(_signature(parchment), _signature(text_change))
    tiny = parchment.copy()
    tiny[0:2, 0:2] = 0
    assert not _changed(_signature(parchment), _signature(tiny))
    quiet = np.full((120, 160), 80, np.uint8)
    few = quiet.copy()
    few[0, 0:40] = 120
    assert not _changed(quiet, few)
    line = quiet.copy()
    line[0:2, 0:60] = 120
    assert _changed(quiet, line)
    assert _lurk_seconds(400) == 0.4
    assert _lurk_seconds(100) == 0.4
    assert _lurk_seconds(900) == 0.6
    assert title_is_poe2("Path of Exile 2")
    assert not title_is_poe2("Path of Exile")
    assert not title_is_poe2("")
    _test_visibility()
    _test_sync_schedule(root)
    _test_updater()

    assert resolve_league(
        "auto",
        ["Standard"],
        ["HC Conquerors of Wraeclast", "Conquerors of Wraeclast", "Standard"],
    ) == "Conquerors of Wraeclast"
    assert resolve_league("auto", ["Standard"], []) == "Standard"
    assert resolve_league("Hardcore", ["Standard"], ["Conquerors of Wraeclast"]) == "Hardcore"
    runes = build_jobs("Conquerors of Wraeclast", ["Runes"])
    assert len(runes) == 1
    assert runes[0].url.startswith("https://poe.ninja/poe2/api/economy/exchange/current/overview?")
    assert "type=Runes" in runes[0].url
    assert "Conquerors" in runes[0].url
    everything = build_jobs("Standard", ["all"])
    assert len(everything) == 24
    jewels = next(job for job in everything if job.category == "UniqueJewels")
    assert "/stash/current/item/overview" in jewels.url
    custom = build_jobs(
        "Standard",
        ["Runes"],
        api_url="https://example.test/single",
        api_urls=["https://example.test/first", "https://example.test/second"],
    )
    assert [job.url for job in custom] == ["https://example.test/first", "https://example.test/second"]

    _test_languages()

    print("self-test ok")
    return 0


def _test_parsing() -> None:
    skill = parse_option_line("Skil1: Rain of Blades")
    assert skill.kind == "skill" and skill.normalized == "rain of blades" and skill.quantity == 1
    support = parse_option_line("Suport: Runic Infusion")
    assert support.kind == "support" and support.normalized == "runic infusion"
    stacked = parse_option_line("3x Skill: Explosive Transmutation")
    assert stacked.quantity == 3 and stacked.kind == "skill"
    assert stacked.normalized == "explosive transmutation"
    times = parse_option_line("10× Greater Ward Rune")
    assert times.quantity == 10 and times.normalized == "greater ward rune" and times.level is None
    level = parse_option_line("1x Thaumaturgic Flux (Level 17)")
    assert level.quantity == 1 and level.level == 17 and level.normalized == "thaumaturgic flux"
    assert parse_option_line("Animus Splinters (Lvl 20)").level == 20
    assert parse_option_line("Hollow Shell (Lv. 5)").level == 5
    plain = parse_option_line("Warding Rune of Reinforcement")
    assert plain.kind is None and plain.level is None and plain.quantity == 1
    assert plain.normalized == "warding rune of reinforcement"
    assert parse_option_line("Runeshape: Fist Of Kalguur").kind == "runeshape"


def _test_price_book(folder: Path) -> None:
    path = folder / "book.json"
    path.write_text(
        json.dumps(
            {
                "unknown": "–",
                "league": "Conquerors of Wraeclast",
                "updated_at": "2026-12-19T12:00:00Z",
                "rates": {"div": 1, "ex": 100, "c": 20},
                "entries": [
                    {"match": "Orb", "price": "1c", "prices": {"c": 1}, "value": 1, "unit": "c"},
                    {
                        "match": "Greater Ward Rune",
                        "price": "4ex",
                        "prices": {"ex": 4},
                        "value": 4,
                        "unit": "ex",
                    },
                    {"match": "Ward Rune", "price": "1ex", "prices": {"ex": 1}, "value": 1, "unit": "ex"},
                    {
                        "match": "Greater Charging Rune",
                        "price": "1div",
                        "value": 1,
                        "unit": "div",
                        "prices": {"div": 1, "ex": 100, "c": 20},
                    },
                    {"match": "Verisium Pile", "price": "n/a"},
                    {
                        "match": "Thaumaturgic Flux",
                        "price": "5ex",
                        "value": 5,
                        "unit": "ex",
                        "prices": {"ex": 5},
                        "levels": {
                            "17": {"price": "5ex", "value": 5, "unit": "ex", "prices": {"ex": 5}},
                            "20": {"price": "12ex", "value": 12, "unit": "ex", "prices": {"ex": 12}},
                        },
                    },
                ],
            }
        ),
        encoding="utf-8",
    )
    book = PriceBook(path, currency_unit="auto")
    assert book.lookup("fully absorbed relic") is None
    assert book.lookup("Orb") == "1c"
    assert book.lookup("see greater ward rune please") == "4ex"
    assert book.lookup("greater chargin rune") == "1div"
    assert ("greater chargin rune", "auto") in book._lookup_cache
    book.set_currency_unit("ex")
    assert book._lookup_cache == {}
    assert book.lookup("greater chargin rune") == "100ex"
    book.set_currency_unit("auto")
    assert book.lookup("1x Thaumaturgic Flux (Level 17)") == "5ex"
    assert book.lookup("3x Thaumaturgic Flux (Level 17)") == "15ex (×3)"
    stacked = book.lookup_detail("3x Thaumaturgic Flux (Level 17)")
    assert stacked.value == 15 and stacked.unit == "ex" and stacked.quantity == 3
    assert stacked.is_priced and not stacked.is_approx and stacked.prices["ex"] == 15
    assert book.lookup("Thaumaturgic Flux (Level 19)") == "~12ex"
    assert book.lookup("Thaumaturgic Flux (Level 18)") == "~5ex"
    approx = book.lookup_detail("Thaumaturgic Flux (Level 19)")
    assert approx.is_approx and approx.is_priced and approx.formatted == "~12ex"
    pinned = book.lookup_detail("3x Verisium Pile")
    assert pinned.formatted == "n/a" and not pinned.is_priced and pinned.value is None
    assert book.lookup_detail("völlig unbekannt").formatted is None
    _test_totals(book)
    assert book.lookup("3x Verisium Pile") == "n/a"
    path.write_text(path.read_text(encoding="utf-8").replace('"4ex"', '"9ex"').replace('"ex": 4', '"ex": 9'), encoding="utf-8")
    os.utime(path, (time_now() + 5, time_now() + 5))
    assert book.reload_if_changed() is True
    assert book.lookup("Greater Ward Rune") == "9ex"
    path.write_text("{", encoding="utf-8")
    os.utime(path, (time_now() + 10, time_now() + 10))
    assert book.reload_if_changed() is False
    assert book.lookup("Greater Ward Rune") == "9ex"

    seed = folder / "seed.json"
    seed.write_text(
        json.dumps({"unknown": "–", "entries": [{"match": "Verisium Pile", "price": "n/a"}]}),
        encoding="utf-8",
    )
    missing = folder / "absent.json"
    fallback_book = PriceBook(missing, fallback_path=seed)
    assert fallback_book.lookup("Verisium Pile") == "n/a"
    assert fallback_book.snapshot()["using_fallback"] is True
    appeared = folder / "appeared.json"
    appeared.write_text(
        json.dumps({"entries": [{"match": "Rain of Blades", "price": "2ex", "prices": {"ex": 2}}]}),
        encoding="utf-8",
    )
    os.utime(appeared, (time_now() + 15, time_now() + 15))
    fallback_book.set_path(appeared, seed)
    assert fallback_book.lookup("Rain of Blades") == "2ex"
    fallback_book.set_path(folder / "still-missing.json", seed)
    assert fallback_book.lookup("Verisium Pile") == "n/a"
    assert fallback_book.lookup("Rain of Blades") is None


def _test_price_sync(folder: Path) -> None:
    import logging

    logging.getLogger("poe2_overlay.price_sync").setLevel(logging.ERROR)
    seed = folder / "prices.json"
    seed.write_text(
        json.dumps(
            {
                "unknown": "–",
                "entries": [
                    {"match": "Verisium Pile", "price": "n/a", "category": "expedition"},
                    {"match": "Greater Charging Rune", "price": "–", "category": "runes"},
                    {"match": "Only Manual", "price": "3ex"},
                ],
            }
        ),
        encoding="utf-8",
    )
    exchange = {
        "core": {"primary": "divine", "secondary": "chaos", "rates": {"exalted": 100, "chaos": 10}},
        "items": [
            {"id": "greater-charging-rune", "name": "Greater Charging Rune", "category": "Runes"},
            {"id": "verisium-pile", "name": "Verisium Pile", "category": "Verisium"},
        ],
        "lines": [
            {"id": "greater-charging-rune", "primaryValue": 0.02, "volumePrimaryValue": 12},
            {"id": "verisium-pile", "primaryValue": 1.5, "volumePrimaryValue": 4},
        ],
    }
    stash = {
        "core": {"primary": "divine", "rates": {"exalted": 100, "chaos": 10}},
        "lines": [
            {"id": 1, "name": "Hollow Shell", "primaryValue": 10, "listingCount": 5, "corrupted": False},
            {"id": 2, "name": "Hollow Shell", "primaryValue": 10.4, "listingCount": 4, "corrupted": False},
            {"id": 3, "name": "Hollow Shell", "primaryValue": 11, "listingCount": 3, "corrupted": False},
            {"id": 4, "name": "Hollow Shell", "primaryValue": 80, "listingCount": 50, "corrupted": False},
            {
                "id": 5,
                "name": "Thaumaturgic Flux",
                "primaryValue": 0.05,
                "gemLevel": 17,
                "listingCount": 20,
                "corrupted": False,
            },
            {
                "id": 6,
                "name": "Thaumaturgic Flux",
                "primaryValue": 0.2,
                "gemLevel": 17,
                "listingCount": 2,
                "corrupted": True,
            },
            {
                "id": 7,
                "name": "Thaumaturgic Flux",
                "primaryValue": 0.08,
                "gemLevel": 20,
                "listingCount": 4,
                "corrupted": False,
            },
        ],
    }

    def fetcher(url: str):
        if "Broken" in url:
            raise RuntimeError("HTTP 503")
        if "type=Runes" in url:
            return exchange
        return stash

    out = folder / "cache.json"
    result = sync_prices(
        league="Conquerors of Wraeclast",
        out_path=out,
        seed_path=seed,
        api_urls=[
            "https://example.test/overview?type=Runes",
            "https://example.test/overview?type=Broken",
            "https://example.test/stash?type=ExpeditionItems",
        ],
        fetcher=fetcher,
        sleeper=lambda _seconds: None,
    )
    assert result.ok is True
    assert result.categories_status["Runes"]["ok"] is True
    assert result.categories_status["Broken"]["ok"] is False
    assert out.is_file()
    assert not out.with_name(out.name + ".tmp").exists()
    payload = json.loads(out.read_text(encoding="utf-8"))
    by_name = {item["match"]: item for item in payload["entries"]}
    assert by_name["Verisium Pile"]["price"] == "n/a"
    assert by_name["Greater Charging Rune"]["price"] == "2ex"
    assert by_name["Only Manual"]["price"] == "3ex"
    assert by_name["Hollow Shell"]["price"] == "10div"
    flux = by_name["Thaumaturgic Flux"]
    assert flux["levels"]["17"]["price"] == "5ex"
    assert flux["levels"]["20"]["price"] == "8ex"
    assert payload["rates"]["ex"] == 100

    replaced = folder / "replaced.json"
    replaced_result = sync_prices(
        league="Conquerors of Wraeclast",
        out_path=replaced,
        seed_path=seed,
        api_urls=["https://example.test/overview?type=Runes"],
        replace=True,
        fetcher=fetcher,
        sleeper=lambda _seconds: None,
    )
    assert replaced_result.ok
    replaced_names = {item["match"]: item for item in json.loads(replaced.read_text(encoding="utf-8"))["entries"]}
    assert "Only Manual" not in replaced_names
    assert replaced_names["Verisium Pile"]["price"] == "1.5div"

    untouched = folder / "untouched.json"
    failed = sync_prices(
        league="Conquerors of Wraeclast",
        out_path=untouched,
        seed_path=seed,
        api_urls=["https://example.test/overview?type=Broken"],
        fetcher=fetcher,
        sleeper=lambda _seconds: None,
    )
    assert failed.ok is False
    assert not untouched.exists()


def _test_save_config(folder: Path) -> None:
    path = folder / "config.json"
    path.write_text(
        json.dumps(
            {
                "pricing": {"path": "data/prices.json", "league": "Old", "extra": {"keep": 1}},
                "custom_top": {"note": "bleibt"},
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    save_config(path, {"pricing": {"league": "Standard"}, "ui": {"auto_detect": False}})
    raw = json.loads(path.read_text(encoding="utf-8"))
    assert raw["pricing"]["path"] == "data/prices.json"
    assert raw["pricing"]["extra"]["keep"] == 1
    assert raw["pricing"]["league"] == "Standard"
    assert raw["custom_top"]["note"] == "bleibt"
    assert raw["ui"]["auto_detect"] is False
    assert not path.with_name("config.json.tmp").exists()


def _test_settings_window(config) -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import Qt
    from PyQt6.QtWidgets import QApplication

    from poe2_overlay.i18n import set_language
    from poe2_overlay.settings_window import SettingsWindow
    from poe2_overlay.version import APP_VERSION

    app = QApplication.instance() or QApplication(["poe2-selftest"])
    window = SettingsWindow(
        config,
        lambda: {"count": 2, "selected_league": config.pricing.league, "using_fallback": True},
        show_tray=False,
    )
    assert window.windowFlags() & Qt.WindowType.WindowStaysOnTopHint
    assert not (window.windowFlags() & Qt.WindowType.WindowTransparentForInput)
    window.refresh_status()
    assert "Conquerors of Wraeclast" in window._league_label.text()
    window.set_next_sync("Nächster Auto-Preis-Sync in 30 Min (um 21:56)")
    assert "21:56" in window._next_sync_label.text()
    saved = []
    window.display_saved.connect(saved.append)
    window._emit_display()
    assert saved and "forced" not in saved[0]
    assert saved[0]["auto_detect"] is True
    assert saved[0]["sync_enabled"] is True
    assert saved[0]["refresh_interval_min"] == 30
    assert saved[0]["show_total"] is True
    assert saved[0]["auto_download"] is True
    assert saved[0]["language"] == "de"
    assert saved[0]["scan_hotkey"] == "<f5>"
    assert saved[0]["settings_hotkey"] == "<f6>"
    assert f"v{APP_VERSION}" in window._version_label.text()
    assert window._tabs.tabText(0) == "Allgemein"
    assert window._tabs.tabText(1) == "Darstellung"
    assert window._tabs.tabText(2) == "System"
    assert window._check_button.text() == "Jetzt prüfen"
    assert window._check_button.cursor().shape() == Qt.CursorShape.PointingHandCursor
    sheet = window.styleSheet()
    assert "QPushButton:hover" in sheet
    assert "QPushButton:pressed" in sheet
    assert "QPushButton:disabled" in sheet
    assert "QTabBar::tab:hover" in sheet
    assert "QCheckBox::indicator:hover" in sheet
    assert "QComboBox:hover" in sheet
    assert "QLineEdit:hover" in sheet
    assert "F5" in window._scan_button.text()
    assert "F6" in window._menu_button.text()
    window._set_language("en")
    assert window._save_button.text() == "Save"
    assert window._check_button.text() == "Check now"
    window._set_language("de")
    assert window._save_button.text() == "Speichern"
    set_language("de")
    assert abs(saved[0]["search_width_pct"] - 19.0) < 0.05
    assert abs(saved[0]["search_height_pct"] - 8.0) < 0.05
    assert abs(saved[0]["options_width_pct"] - 18.5) < 0.05
    assert abs(saved[0]["options_height_pct"] - 46.0) < 0.05
    window.refresh_status()
    assert "Einträge" not in window._count_label.text()
    window.deleteLater()
    app.processEvents()


def _test_visibility() -> None:
    gate = VisibilityGate(2)
    assert gate.observe(True) == "opened"
    assert gate.signature is None
    gate.signature = np.zeros((120, 160), dtype=np.uint8)
    assert gate.observe(False) is None
    assert gate.stable_open is True
    assert gate.observe(False) == "closed"
    assert gate.stable_open is False
    assert gate.signature is None
    assert gate.wants_hide() is True
    hidden = empty_overlay_frame()
    assert isinstance(hidden, OverlayFrame)
    assert list(hidden.tags) == [] and hidden.total is None
    gate.signature = np.ones((120, 160), dtype=np.uint8)
    assert gate.observe(True) == "opened"
    assert gate.signature is None

    saved = VisibilityGate(2)
    saved.apply_settings_save()
    assert saved.forced is False
    assert saved.signature is None
    assert saved.toggle_forced() is True
    saved.apply_settings_save()
    assert saved.forced is True
    assert saved.toggle_forced() is False
    assert saved.wants_hide() is True

    sample = [TextLine("Fake Rune", 0, 0, 40, 16, 1.0)]
    assert resolve_scan_lines([], False, sample) == ([], "OCR")
    demo_lines, demo_source = resolve_scan_lines([], True, sample)
    assert demo_lines == sample and demo_source == "Beispielpreise"
    real = [TextLine("Rain of Blades", 0, 0, 80, 16, 0.9)]
    assert resolve_scan_lines(real, False, sample)[0] == real


def _test_sync_schedule(root: Path) -> None:
    from datetime import datetime, timezone

    schedule = SyncSchedule()
    assert schedule.configure(True, 30) == 1_800_000
    assert schedule.timer_active is True
    assert schedule.request() == "start"
    assert schedule.request() == "busy"
    assert schedule.finish(False) == "restart"
    assert schedule.timer_active is True
    assert schedule.request() == "start"
    assert schedule.finish(False) == "keep-timer"
    assert schedule.timer_active is True
    assert schedule.busy is False
    assert schedule.configure(False, 30) == 1_800_000
    assert schedule.timer_active is False

    now = datetime(2026, 12, 19, 20, 5, tzinfo=timezone.utc)
    folder = root / "data"
    missing = folder / "does-not-exist-cache.json"
    needs, reason = cache_needs_sync(missing, 30, now)
    assert needs and "fehlt" in reason
    with tempfile.TemporaryDirectory() as temp:
        path = Path(temp) / "league.json"
        path.write_text('{"updated_at": ""}', encoding="utf-8")
        needs, reason = cache_needs_sync(path, 30, now)
        assert needs and "leer" in reason
        path.write_text('{"updated_at": "nope"}', encoding="utf-8")
        needs, reason = cache_needs_sync(path, 30, now)
        assert needs and "ungültig" in reason
        path.write_text('{"updated_at": "2026-12-19T21:00:00+01:00"}', encoding="utf-8")
        needs, reason = cache_needs_sync(path, 30, now)
        assert needs is False and "UTC" in reason
        path.write_text('{"updated_at": "2026-12-19T19:00:00Z"}', encoding="utf-8")
        needs, reason = cache_needs_sync(path, 30, now)
        assert needs is True and "UTC" in reason


def _detail(
    value: float | None,
    unit: str | None,
    prices: dict[str, float],
    *,
    priced: bool = True,
    approx: bool = False,
    formatted: str = "x",
) -> PriceDetail:
    return PriceDetail(formatted, value, unit, prices, 1, approx, priced and value is not None)


def _test_totals(book: PriceBook) -> None:
    assert format_total([book.lookup_detail("Greater Ward Rune")], book.rates, "ex") is None
    rune = book.lookup_detail("Greater Ward Rune")
    stacked = book.lookup_detail("3x Thaumaturgic Flux (Level 17)")
    combined = format_total([rune, stacked], book.rates, "ex")
    assert combined == "Gesamt: 19ex", combined
    assert format_total([rune, stacked], {}, "auto") == "Gesamt: 19ex"
    approx = book.lookup_detail("Thaumaturgic Flux (Level 19)")
    exact = book.lookup_detail("1x Thaumaturgic Flux (Level 17)")
    approx_sum = format_total([approx, exact], book.rates, "ex")
    assert approx_sum == "Gesamt: ~17ex", approx_sum
    pinned = book.lookup_detail("Verisium Pile")
    unknown = PriceDetail("–", None, None, {}, 1, False, False)
    partial = format_total([rune, stacked, pinned, unknown], book.rates, "ex")
    assert partial == "Gesamt: 19ex", partial
    assert format_total([pinned, unknown], book.rates, "auto") is None

    low = [
        _detail(0.4, "div", {"div": 0.4, "ex": 40}),
        _detail(0.4, "div", {"div": 0.4, "ex": 40}),
    ]
    assert format_total(low, {"div": 1, "ex": 100, "c": 20}, "auto") == "Gesamt: 80ex"
    high = [
        _detail(0.6, "div", {"div": 0.6, "ex": 60}),
        _detail(0.6, "div", {"div": 0.6, "ex": 60}),
    ]
    assert format_total(high, {"div": 1, "ex": 100}, "auto") == "Gesamt: 1.2div"
    mixed = [
        _detail(1.2, "div", {"div": 1.2}),
        _detail(55, "ex", {"ex": 55}),
    ]
    assert format_total(mixed, {}, "auto") == "Gesamt: 1.2div + 55ex"
    converted = format_total(mixed, {"div": 1, "ex": 100, "c": 20}, "div")
    assert converted == "Gesamt: 1.75div", converted
    many = [_detail(0.3, "div", {"div": 0.3}) for _ in range(8)]
    many.append(_detail(None, None, {}, priced=False, formatted="n/a"))
    many.append(unknown)
    counted = format_total(many, {"div": 1}, "div")
    assert counted == "Gesamt: 2.4div", counted
    tilted = [
        _detail(1.0, "div", {"div": 1.0}, approx=True),
        _detail(1.4, "div", {"div": 1.4}),
    ]
    assert format_total(tilted, {"div": 1}, "div") == "Gesamt: ~2.4div"
    _test_best_prices()


def _test_best_prices() -> None:
    unknown = PriceDetail("–", None, None, {}, 1, False, False)
    pinned = _detail(None, None, {}, priced=False, formatted="n/a")
    assert best_price_indices([unknown, pinned], {"div": 1}) == ()
    cheap = _detail(4, "ex", {"div": 0.04, "ex": 4})
    rich = _detail(1.2, "div", {"div": 1.2, "ex": 120})
    same = _detail(1.2, "div", {"div": 1.2, "ex": 120})
    rates = {"div": 1, "ex": 100, "c": 20}
    assert best_price_indices([unknown, cheap, rich], rates) == (2,)
    assert best_price_indices([rich, same, cheap], rates) == (0, 1)
    assert best_price_indices([unknown, cheap], rates) == (1,)
    only_ex = _detail(200, "ex", {"ex": 200})
    only_div = _detail(1.2, "div", {"div": 1.2})
    assert best_price_indices([only_div, only_ex], {}) == ()
    assert best_price_indices([only_div, only_ex], rates) == (1,)


def _test_updater() -> None:
    import hashlib

    from packaging.version import Version

    from poe2_overlay.config import migrate_legacy_data
    from poe2_overlay.updater import (
        build_delay_command,
        cleanup_old_installers,
        commit_verified_file,
        is_newer,
        manual_followup,
        sha256_matches,
        should_auto_check,
    )

    assert Version("1.10.0") > Version("1.9.0")
    assert is_newer("1.10.0", "1.9.0")
    assert not is_newer("1.9.0", "1.10.0")
    assert not is_newer("1.0.0", "1.0.0")
    assert should_auto_check(enabled=True, manifest_url="", frozen=True) is False
    assert should_auto_check(enabled=True, manifest_url="   ", frozen=True) is False
    assert should_auto_check(enabled=True, manifest_url="https://example/version.json", frozen=False) is False
    assert should_auto_check(enabled=False, manifest_url="https://example/version.json", frozen=True) is False
    assert should_auto_check(enabled=True, manifest_url="https://example/version.json", frozen=True) is True

    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        payload = b"poe2-overlay-setup"
        good = hashlib.sha256(payload).hexdigest()
        sample = root / "sha-sample.bin"
        sample.write_bytes(payload)
        assert sha256_matches(sample, good)
        assert not sha256_matches(sample, "ab" * 32)
        updates = root / "updates"
        part = updates / "PoE2Overlay-Setup-1.2.0.exe.part"
        part.parent.mkdir(parents=True, exist_ok=True)
        part.write_bytes(payload)
        final = commit_verified_file(part, updates / "PoE2Overlay-Setup-1.2.0.exe", good)
        assert final.is_file() and not part.exists()
        bad = updates / "tampered.part"
        bad.write_bytes(b"tampered")
        try:
            commit_verified_file(bad, updates / "PoE2Overlay-Setup-9.9.9.exe", good)
        except ValueError:
            pass
        else:
            raise AssertionError("manipulierte SHA-256 muss abgelehnt werden")
        assert not bad.exists()
        assert not (updates / "PoE2Overlay-Setup-9.9.9.exe").exists()

        (updates / "PoE2Overlay-Setup-0.9.0.exe").write_bytes(b"old")
        (updates / "PoE2Overlay-Setup-1.0.0.exe").write_bytes(b"same")
        (updates / "PoE2Overlay-Setup-1.2.0.exe").write_bytes(b"new")
        (updates / "notes.txt").write_text("keep", encoding="utf-8")
        removed = cleanup_old_installers(updates, "1.0.0")
        assert sorted(path.name for path in removed) == [
            "PoE2Overlay-Setup-0.9.0.exe",
            "PoE2Overlay-Setup-1.0.0.exe",
        ]
        assert not (updates / "PoE2Overlay-Setup-0.9.0.exe").exists()
        assert not (updates / "PoE2Overlay-Setup-1.0.0.exe").exists()
        assert (updates / "PoE2Overlay-Setup-1.2.0.exe").is_file()
        assert (updates / "notes.txt").is_file()

        command = build_delay_command(Path(r"C:\updates\PoE2Overlay-Setup-1.2.0.exe"), restart_after=False)
        assert "ping 127.0.0.1 -n 3 > nul &" in command
        for flag in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"):
            assert flag in command
        assert "/RESTARTAPP" not in command
        assert "start " not in command
        restart = build_delay_command(
            Path(r"C:\updates\PoE2Overlay-Setup-1.2.0.exe"),
            restart_after=True,
            app_exe=Path(r"C:\Program Files\PoE2ExpeditionOverlay\PoE2Overlay.exe"),
        )
        assert "ping 127.0.0.1 -n 3 > nul &" in restart
        for flag in ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART", "/CLOSEAPPLICATIONS"):
            assert flag in restart
        assert "/RESTARTAPP" not in restart
        assert 'if not errorlevel 1 start "" /D' in restart
        assert "PoE2Overlay.exe" in restart
        assert manual_followup("current", after_download=False) == "none"
        assert manual_followup("error", after_download=True) == "none"
        assert manual_followup("available", after_download=False) == "available"
        assert manual_followup("ready", after_download=False) == "ready"
        assert manual_followup("ready", after_download=True) == "install_now"
        _test_update_thread_released()

        source = root / "legacy"
        dest = root / "migrated"
        (source / "data" / "cache").mkdir(parents=True)
        (source / "data" / "cache" / "league.json").write_text("{}", encoding="utf-8")
        (source / "assets" / "templates").mkdir(parents=True)
        (source / "assets" / "templates" / "remnant_header.png").write_bytes(b"png")
        (source / "config.json").write_text('{"poll_interval_ms": 400}', encoding="utf-8")
        migrate_legacy_data(dest, source)
        assert (dest / "config.json").is_file()
        assert (dest / "data" / "cache" / "league.json").is_file()
        assert (dest / "assets" / "templates" / "remnant_header.png").read_bytes() == b"png"
        (dest / "config.json").write_text('{"keep": true}', encoding="utf-8")
        (source / "config.json").write_text('{"poll_interval_ms": 1}', encoding="utf-8")
        migrate_legacy_data(dest, source)
        assert json.loads((dest / "config.json").read_text(encoding="utf-8"))["keep"] is True


def _test_update_thread_released() -> None:
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PyQt6.QtCore import QEventLoop, QTimer
    from PyQt6.QtWidgets import QApplication

    from poe2_overlay.config import UpdaterConfig
    from poe2_overlay.updater import UpdateController, _CheckThread

    app = QApplication.instance() or QApplication(["poe2-selftest"])
    controller = UpdateController(
        UpdaterConfig(enabled=True, manifest_url="", auto_download=False),
        Path("."),
        "1.1.0",
    )
    worker = _CheckThread("", "1.1.0", Path("."), False)
    controller._worker = worker
    worker.deleteLater()
    loop = QEventLoop()
    QTimer.singleShot(0, loop.quit)
    loop.exec()
    assert controller._worker_running() is False
    assert controller._worker is None
    controller.check_now(manual=True)


def _test_languages() -> None:
    import json
    import tempfile
    from pathlib import Path

    from poe2_overlay.hotkeys import compose_hotkey, describe_hotkey
    from poe2_overlay.i18n import get_language, set_language, tr
    from poe2_overlay.pricing import PriceBook
    from poe2_overlay.translations import title_matches, to_english

    previous = get_language()
    try:
        assert to_english("Sphäre des Erschaffers") == "Artificer's Orb"
        assert to_english("3x Sphäre des Erschaffers") == "3x Artificer's Orb"
        assert to_english("Adaptive Rune") == "Adaptive Rune"
        assert to_english("Orbe de l'artificier") == "Artificer's Orb"
        assert title_matches("Runeshape Combinations")
        assert title_matches("Runenform-Kombinationen")
        assert title_matches("Combinaisons de formes de runes")
        assert title_matches("Combinaciones de formas runicas")
        assert title_matches("Комбинации рунических знаков")
        assert not title_matches("Stash")
        assert compose_hotkey("<f5>", set()) == "<f5>"
        assert compose_hotkey("<f5>", {"<ctrl>", "<shift>"}) == "<ctrl>+<shift>+<f5>"
        assert compose_hotkey("<esc>", set()) == ""
        assert compose_hotkey("<alt>", set()) is None
        assert describe_hotkey("<f6>") == "F6"
        assert describe_hotkey("<ctrl>+<f5>") == "Ctrl+F5"
        from poe2_overlay import i18n

        expected_keys = set(i18n._EN)
        for code, table in i18n._TABLES.items():
            assert set(table) == expected_keys, code
        for code, word, install, later in (
            ("en", "Save", "Install now and restart", "Later"),
            ("de", "Speichern", "Jetzt installieren & neu starten", "Später"),
            ("fr", "Enregistrer", "Installer et redémarrer", "Plus tard"),
            ("es", "Guardar", "Instalar y reiniciar", "Más tarde"),
            ("ru", "Сохранить", "Установить и перезапустить", "Позже"),
        ):
            set_language(code)
            assert tr("save") == word, (code, tr("save"))
            assert tr("install_now") == install, (code, tr("install_now"))
            assert tr("later") == later
            assert tr("download_update") != "download_update"
            assert "9" in tr("install_now_body", version="9")
            assert get_language() == code
        set_language("de")
        assert tr("total") == "Gesamt"
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "prices.json"
            path.write_text(
                json.dumps({"entries": [{"match": "Artificer's Orb", "price": "5ex"}]}),
                encoding="utf-8",
            )
            book = PriceBook(path, auto_reload=False)
            assert book.lookup("Sphäre des Erschaffers") == "5ex"
            assert book.lookup("Orbe del artífice") == "5ex"
    finally:
        set_language(previous or "de")


def time_now() -> float:
    import time

    return time.time()
