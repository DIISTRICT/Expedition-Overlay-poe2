from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class TextLine:
    """Eine per OCR gelesene Zeile in physischen Bildschirmpixeln."""

    text: str
    x: int
    y: int
    width: int
    height: int
    score: float


@dataclass(frozen=True)
class PriceTag:
    """Preis, der rechts neben einer Optionszeile gezeichnet wird."""

    text: str
    price: str
    x: int
    y: int
    height: int
    highlight: bool = False


@dataclass(frozen=True)
class OverlayFrame:
    """Sichtbare Preiszeilen plus optionaler Gesamtpreis. `total` ist None, wenn nichts summiert wird."""

    tags: list[PriceTag]
    total: str | None = None
