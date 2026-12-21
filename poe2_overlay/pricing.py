from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from pathlib import Path

from poe2_overlay.i18n import tr
from poe2_overlay.translations import to_english

_QUANTITY = re.compile(r"^\s*(\d+)\s*[x×]\s+", re.IGNORECASE)
_PREFIX = re.compile(
    r"^\s*(skill|skil1|sk1ll|skil|support|suport|suppport|supprt|runeshape|runeshap|gem|gern)\s*[:;]\s*",
    re.IGNORECASE,
)
_LEVEL = re.compile(r"\(\s*(?:level|lvl|lv\.?)\s*(\d+)\s*\)", re.IGNORECASE)
_PRICE_TEXT = re.compile(
    r"^(?P<tilde>~)?(?P<sign>-?)(?P<num>\d+(?:\.\d+)?)(?P<unit>div|ex|c)$",
    re.IGNORECASE,
)
_KIND = {
    "skill": "skill",
    "skil1": "skill",
    "sk1ll": "skill",
    "skil": "skill",
    "support": "support",
    "suport": "support",
    "suppport": "support",
    "supprt": "support",
    "runeshape": "runeshape",
    "runeshap": "runeshape",
    "gem": "gem",
    "gern": "gem",
}
_PINNED = {"n/a", "na"}
_UNITS = ("div", "ex", "c")


@dataclass(frozen=True)
class ParsedOption:
    raw: str
    name: str
    normalized: str
    quantity: int = 1
    level: int | None = None
    kind: str | None = None


@dataclass
class PriceRecord:
    match: str
    price: str
    normalized: str
    category: str | None = None
    value: float | None = None
    unit: str | None = None
    prices: dict[str, float] = field(default_factory=dict)
    levels: dict[str, dict] = field(default_factory=dict)


def parse_option_line(text: str) -> ParsedOption:
    raw = text or ""
    working = raw.strip()
    quantity = 1
    quantity_match = _QUANTITY.match(working)
    if quantity_match:
        quantity = int(quantity_match.group(1))
        working = working[quantity_match.end() :]
    kind = None
    prefix_match = _PREFIX.match(working)
    if prefix_match:
        kind = _KIND[prefix_match.group(1).casefold()]
        working = working[prefix_match.end() :]
    level = None
    level_match = _LEVEL.search(working)
    if level_match:
        level = int(level_match.group(1))
        working = _LEVEL.sub(" ", working)
    name = re.sub(r"\s+", " ", working).strip(" \t-:")
    return ParsedOption(
        raw=raw,
        quantity=quantity,
        name=name,
        normalized=normalize_name(name),
        level=level,
        kind=kind,
    )


def normalize_label(text: str) -> str:
    return parse_option_line(text).normalized


def normalize_name(name: str) -> str:
    folded = name.casefold().replace("'", "").replace("’", "").replace("`", "")
    cleaned = re.sub(r"[^a-z0-9]+", " ", folded)
    return re.sub(r"\s+", " ", cleaned).strip()


def league_slug(league: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", (league or "").casefold()).strip("-")
    return slug or "league"


def league_cache_path(cache_dir: Path, league: str) -> Path:
    return Path(cache_dir) / f"{league_slug(league)}.json"


def format_amount(value: float, unit: str) -> str:
    sign = "-" if value < 0 else ""
    number = abs(float(value))
    if number == 0:
        body = "0"
    elif number >= 100:
        body = f"{number:.0f}"
    elif number >= 10:
        body = f"{number:.1f}".rstrip("0").rstrip(".")
    elif number >= 0.01:
        body = f"{number:.2f}".rstrip("0").rstrip(".")
    else:
        body = f"{number:.4f}".rstrip("0").rstrip(".")
        if body in {"", "0"}:
            body = f"{number:.2g}"
    return f"{sign}{body}{unit}"


def is_pinned_price(price: str) -> bool:
    return str(price or "").strip().casefold() in _PINNED


@dataclass(frozen=True)
class PriceDetail:
    """Strukturiertes Lookup-Ergebnis. `value` ist bereits mit der Menge multipliziert."""

    formatted: str | None
    value: float | None
    unit: str | None
    prices: dict[str, float]
    quantity: int
    is_approx: bool
    is_priced: bool


class PriceBook:
    def __init__(
        self,
        path: Path,
        fuzzy_threshold: float = 0.86,
        auto_reload: bool = True,
        currency_unit: str = "auto",
        fallback_path: Path | None = None,
    ) -> None:
        self.path = Path(path)
        self.fallback_path = Path(fallback_path) if fallback_path is not None else None
        self.fuzzy_threshold = float(fuzzy_threshold)
        self.auto_reload = bool(auto_reload)
        self.currency_unit = (currency_unit or "auto").strip().lower() or "auto"
        self.unknown = "–"
        self.league = ""
        self.updated_at: str | None = None
        self.categories_status: dict = {}
        self.rates: dict[str, float] = {}
        self._records: list[PriceRecord] = []
        self._by_norm: dict[str, PriceRecord] = {}
        self._lookup_cache: dict[tuple[str, str], str | None] = {}
        self._detail_cache: dict[tuple[str, str], PriceDetail] = {}
        self._active_path: Path | None = None
        self._mtime: int | None = None
        self._using_fallback = False
        self._load_current()

    def set_path(self, new_path: Path, fallback_path: Path | None = None) -> None:
        self.path = Path(new_path)
        if fallback_path is not None:
            self.fallback_path = Path(fallback_path)
        self._clear_caches()
        self._load_current()

    def set_currency_unit(self, unit: str) -> None:
        self.currency_unit = (unit or "auto").strip().lower() or "auto"
        self._clear_caches()

    def reload_if_changed(self) -> bool:
        if not self.auto_reload:
            return False
        primary_mtime = _mtime_ns(self.path)
        if primary_mtime is not None:
            if (
                self._using_fallback
                or self._active_path != self.path
                or primary_mtime != self._mtime
            ):
                loaded = _read_json(self.path)
                if loaded is None:
                    return False
                self._apply(loaded, self.path, using_fallback=False)
                self._clear_caches()
                return True
            return False
        if self.fallback_path is None:
            return False
        fallback_mtime = _mtime_ns(self.fallback_path)
        if fallback_mtime is None:
            return False
        if (
            not self._using_fallback
            or self._active_path != self.fallback_path
            or fallback_mtime != self._mtime
        ):
            loaded = _read_json(self.fallback_path)
            if loaded is None:
                return False
            self._apply(loaded, self.fallback_path, using_fallback=True)
            self._clear_caches()
            return True
        return False

    def lookup(self, text: str) -> str | None:
        key = (text or "", self.currency_unit)
        if key in self._lookup_cache:
            return self._lookup_cache[key]
        return self.lookup_detail(text).formatted

    def lookup_detail(self, text: str) -> PriceDetail:
        key = (text or "", self.currency_unit)
        cached = self._detail_cache.get(key)
        if cached is not None:
            return cached
        detail = self._detail_for(to_english(text))
        self._detail_cache[key] = detail
        self._lookup_cache[key] = detail.formatted
        return detail

    def _clear_caches(self) -> None:
        self._lookup_cache.clear()
        self._detail_cache.clear()

    def _detail_for(self, text: str) -> PriceDetail:
        parsed = parse_option_line(text)
        record = self._find(parsed.normalized)
        if record is None:
            return PriceDetail(None, None, None, {}, parsed.quantity, False, False)
        payload, approximate = _select_payload(record, parsed.level)
        formatted, value, unit, prices = self._resolve_amount(payload)
        numeric = value is not None and _numeric_price(formatted)
        is_approx = bool(approximate and numeric)
        if is_approx and numeric and not formatted.startswith("~"):
            formatted = "~" + formatted
        if parsed.quantity > 1 and numeric:
            formatted = _multiply_text(formatted, parsed.quantity)
            value = float(value) * parsed.quantity
            prices = {name: amount * parsed.quantity for name, amount in prices.items()}
        if not numeric:
            return PriceDetail(formatted, None, None, {}, parsed.quantity, False, False)
        return PriceDetail(
            formatted=formatted,
            value=float(value),
            unit=unit,
            prices=prices,
            quantity=parsed.quantity,
            is_approx=is_approx,
            is_priced=True,
        )

    def sample_texts(self, limit: int = 5) -> list[str]:
        seen: list[str] = []
        for record in self._records:
            if record.match in seen:
                continue
            seen.append(record.match)
            if len(seen) >= limit:
                break
        return seen

    def snapshot(self) -> dict:
        ok = 0
        failed = 0
        for item in self.categories_status.values():
            if isinstance(item, dict) and item.get("ok"):
                ok += 1
            elif isinstance(item, dict):
                failed += 1
        return {
            "league": self.league,
            "updated_at": self.updated_at,
            "count": len(self._records),
            "categories_ok": ok,
            "categories_failed": failed,
            "categories_status": dict(self.categories_status),
            "using_fallback": self._using_fallback,
            "path": str(self._active_path) if self._active_path else "",
            "currency_unit": self.currency_unit,
            "primary_path": str(self.path),
        }

    def _load_current(self) -> None:
        primary = _read_json(self.path)
        if primary is not None:
            self._apply(primary, self.path, using_fallback=False)
            return
        fallback = _read_json(self.fallback_path) if self.fallback_path else None
        if fallback is not None:
            self._apply(fallback, self.fallback_path, using_fallback=True)
            return
        self._apply({"entries": [], "unknown": "–"}, None, using_fallback=False)

    def _apply(self, raw: dict, path: Path | None, using_fallback: bool) -> None:
        self.unknown = str(raw.get("unknown", "–"))
        self.league = str(raw.get("league", "") or "")
        updated = raw.get("updated_at")
        self.updated_at = str(updated) if updated else None
        status = raw.get("categories_status")
        self.categories_status = dict(status) if isinstance(status, dict) else {}
        rates = raw.get("rates") if isinstance(raw.get("rates"), dict) else {}
        self.rates = {}
        for unit in _UNITS:
            if unit in rates:
                try:
                    self.rates[unit] = float(rates[unit])
                except (TypeError, ValueError):
                    continue
        if "div" not in self.rates and any(unit in self.rates for unit in _UNITS):
            self.rates.setdefault("div", 1.0)
        records: list[PriceRecord] = []
        by_norm: dict[str, PriceRecord] = {}
        for item in raw.get("entries", []):
            if not isinstance(item, dict):
                continue
            record = _record_from_json(item)
            if record is None:
                continue
            records.append(record)
            by_norm[record.normalized] = record
        self._records = records
        self._by_norm = by_norm
        self._active_path = path
        self._using_fallback = using_fallback and path is not None
        self._mtime = _mtime_ns(path) if path is not None else None

    def _find(self, normalized: str) -> PriceRecord | None:
        if not normalized:
            return None
        exact = self._by_norm.get(normalized)
        if exact is not None:
            return exact
        if len(normalized) >= 4:
            partial = self._substring_match(normalized)
            if partial is not None:
                return partial
            fuzzy = self._fuzzy_match(normalized)
            if fuzzy is not None:
                return fuzzy
        return None

    def _substring_match(self, normalized: str) -> PriceRecord | None:
        best: PriceRecord | None = None
        best_len = 3
        for key, record in self._by_norm.items():
            if len(key) <= best_len or key not in normalized:
                continue
            if re.search(rf"\b{re.escape(key)}\b", normalized):
                best = record
                best_len = len(key)
        return best

    def _fuzzy_match(self, normalized: str) -> PriceRecord | None:
        best: PriceRecord | None = None
        best_ratio = 0.0
        best_len = 0
        query_len = len(normalized)
        for key, record in self._by_norm.items():
            key_len = len(key)
            if key_len < 4:
                continue
            ceiling = (2 * min(query_len, key_len)) / (query_len + key_len)
            if ceiling < self.fuzzy_threshold:
                continue
            ratio = SequenceMatcher(None, normalized, key).ratio()
            if ratio > best_ratio or (ratio == best_ratio and key_len > best_len):
                best = record
                best_ratio = ratio
                best_len = key_len
        if best is not None and best_ratio >= self.fuzzy_threshold:
            return best
        return None

    def _resolve_amount(self, payload: dict) -> tuple[str, float | None, str | None, dict[str, float]]:
        raw_prices = payload.get("prices") if isinstance(payload.get("prices"), dict) else {}
        numeric: dict[str, float] = {}
        for unit in _UNITS:
            if unit in raw_prices:
                try:
                    numeric[unit] = float(raw_prices[unit])
                except (TypeError, ValueError):
                    continue
        requested = self.currency_unit if self.currency_unit in {"auto", *_UNITS} else "auto"
        chosen = _auto_unit(numeric) if requested == "auto" else requested
        if chosen in numeric:
            return format_amount(numeric[chosen], chosen), numeric[chosen], chosen, numeric
        value = payload.get("value")
        source = payload.get("unit")
        if isinstance(value, (int, float)) and source in _UNITS and chosen in _UNITS:
            converted = _convert(float(value), source, chosen, self.rates)
            if converted is not None:
                return format_amount(converted, chosen), converted, chosen, numeric
        raw = str(payload.get("price") or "").strip()
        return raw or self.unknown, None, None, numeric


def _select_payload(record: PriceRecord, level: int | None) -> tuple[dict, bool]:
    base = {
        "price": record.price,
        "value": record.value,
        "unit": record.unit,
        "prices": record.prices,
    }
    if level is None or not record.levels:
        return base, False
    exact = record.levels.get(str(level))
    if isinstance(exact, dict):
        return exact, False
    ranked: list[tuple[int, dict]] = []
    for raw_level, payload in record.levels.items():
        if not isinstance(payload, dict):
            continue
        try:
            ranked.append((int(raw_level), payload))
        except ValueError:
            continue
    if not ranked:
        return base, False
    ranked.sort(key=lambda item: (abs(item[0] - level), item[0]))
    return ranked[0][1], True


def _auto_unit(prices: dict[str, float]) -> str | None:
    divine = prices.get("div")
    exalted = prices.get("ex")
    chaos = prices.get("c")
    if divine is not None and divine >= 1:
        return "div"
    # Exalted ist in PoE2 die Basiswährung. Erst darunter auf Chaos ausweichen.
    if exalted is not None and exalted >= 0.1:
        return "ex"
    if chaos is not None and chaos >= 0.01:
        return "c"
    if exalted is not None and exalted > 0:
        return "ex"
    if chaos is not None and chaos > 0:
        return "c"
    if divine is not None:
        return "div"
    return None


def best_price_indices(
    details: list[PriceDetail],
    rates: dict[str, float] | None = None,
) -> tuple[int, ...]:
    """Indizes der teuersten gültigen Preise. Leer, wenn kein vergleichbarer Wert existiert.

    Gleichstand liefert jeden Index mit demselben Maximum, in der ursprünglichen Reihenfolge.
    Verglichen wird nur, wenn jede bezifferte Zeile in dieselbe Einheit fällt
    (Divine, sonst Exalted, sonst Chaos).
    """
    table = dict(rates or {})
    candidates = [
        index
        for index, item in enumerate(details or [])
        if item.is_priced and item.value is not None and item.unit in _UNITS
    ]
    if not candidates:
        return ()
    unit = _comparison_unit(details, candidates, table)
    if unit is None:
        return ()
    scored: list[tuple[int, float]] = []
    for index in candidates:
        amount = _detail_amount(details[index], unit, table)
        if amount is None:
            continue
        scored.append((index, float(amount)))
    if not scored:
        return ()
    best = max(amount for _, amount in scored)
    return tuple(
        index
        for index, amount in scored
        if math.isclose(amount, best, rel_tol=1e-6, abs_tol=1e-6)
    )


def _comparison_unit(
    details: list[PriceDetail],
    candidates: list[int],
    rates: dict[str, float],
) -> str | None:
    for unit in _UNITS:
        if all(_detail_amount(details[index], unit, rates) is not None for index in candidates):
            return unit
    own = {details[index].unit for index in candidates}
    if len(own) == 1:
        unit = next(iter(own))
        return unit if unit in _UNITS else None
    return None


def format_total(
    details: list[PriceDetail],
    rates: dict[str, float] | None,
    currency_unit: str,
) -> str | None:
    """Summe erst ab zwei bezifferten Zeilen. `n/a` und `–` zählen nicht mit."""
    shown = list(details or [])
    priced = [
        item
        for item in shown
        if item.is_priced and item.value is not None and item.unit in _UNITS
    ]
    if len(priced) < 2:
        return None
    unit_name = (currency_unit or "auto").strip().lower() or "auto"
    unified = _unified_total(priced, dict(rates or {}), unit_name)
    body = format_amount(unified[0], unified[1]) if unified is not None else _split_total(priced)
    if not body:
        return None
    label = tr("total")
    tilde = "~" if any(item.is_approx for item in priced) else ""
    return f"{label}: {tilde}{body}"


def _unified_total(
    priced: list[PriceDetail],
    rates: dict[str, float],
    currency_unit: str,
) -> tuple[float, str] | None:
    if currency_unit in _UNITS:
        ok, total = _sum_in_unit(priced, currency_unit, rates)
        return (total, currency_unit) if ok else None
    ok_div, total_div = _sum_in_unit(priced, "div", rates)
    if ok_div and total_div >= 1:
        return total_div, "div"
    ok_ex, total_ex = _sum_in_unit(priced, "ex", rates)
    if ok_ex:
        return total_ex, "ex"
    ok_c, total_c = _sum_in_unit(priced, "c", rates)
    if ok_c:
        return total_c, "c"
    if ok_div:
        return total_div, "div"
    return None


def _sum_in_unit(priced: list[PriceDetail], unit: str, rates: dict[str, float]) -> tuple[bool, float]:
    total = 0.0
    for item in priced:
        amount = _detail_amount(item, unit, rates)
        if amount is None:
            return False, 0.0
        total += amount
    return True, total


def _detail_amount(detail: PriceDetail, unit: str, rates: dict[str, float]) -> float | None:
    if unit in detail.prices:
        try:
            return float(detail.prices[unit])
        except (TypeError, ValueError):
            return None
    if detail.value is None or detail.unit not in _UNITS:
        return None
    return _convert(float(detail.value), detail.unit, unit, rates)


def _split_total(priced: list[PriceDetail]) -> str:
    buckets: dict[str, float] = {}
    for item in priced:
        if item.unit not in _UNITS or item.value is None:
            continue
        buckets[item.unit] = buckets.get(item.unit, 0.0) + float(item.value)
    return " + ".join(format_amount(buckets[unit], unit) for unit in _UNITS if unit in buckets)


def _convert(value: float, source: str, target: str, rates: dict[str, float]) -> float | None:
    if source == target:
        return value
    source_per_div = 1.0 if source == "div" else rates.get(source)
    target_per_div = 1.0 if target == "div" else rates.get(target)
    if not source_per_div or target_per_div is None:
        return None
    return (value / source_per_div) * target_per_div


def _numeric_price(text: str) -> bool:
    return _PRICE_TEXT.match((text or "").strip()) is not None


def _multiply_text(text: str, quantity: int) -> str:
    match = _PRICE_TEXT.match(text.strip())
    if match is None:
        return text
    number = float(match.group("num")) * quantity
    if match.group("sign") == "-":
        number = -number
    formatted = format_amount(number, match.group("unit").lower())
    if match.group("tilde"):
        formatted = "~" + formatted
    return f"{formatted} (×{quantity})"


def _record_from_json(item: dict) -> PriceRecord | None:
    match = str(item.get("match", "")).strip()
    if not match:
        return None
    prices = _clean_prices(item.get("prices"))
    value = _float_or_none(item.get("value"))
    unit = item.get("unit") if item.get("unit") in _UNITS else None
    levels: dict[str, dict] = {}
    raw_levels = item.get("levels")
    if isinstance(raw_levels, dict):
        for level, payload in raw_levels.items():
            if isinstance(payload, dict):
                levels[str(level)] = payload
    category = item.get("category")
    return PriceRecord(
        match=match,
        price=str(item.get("price", "")).strip(),
        normalized=normalize_name(match),
        category=str(category) if category else None,
        value=value,
        unit=unit,
        prices=prices,
        levels=levels,
    )


def _clean_prices(raw) -> dict[str, float]:
    if not isinstance(raw, dict):
        return {}
    prices: dict[str, float] = {}
    for unit in _UNITS:
        if unit in raw:
            number = _float_or_none(raw.get(unit))
            if number is not None:
                prices[unit] = number
    return prices


def _float_or_none(value) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _read_json(path: Path | None) -> dict | None:
    if path is None:
        return None
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeError):
        return None
    if not isinstance(raw, dict):
        return None
    return raw


def _mtime_ns(path: Path | None) -> int | None:
    if path is None:
        return None
    try:
        return path.stat().st_mtime_ns
    except OSError:
        return None
