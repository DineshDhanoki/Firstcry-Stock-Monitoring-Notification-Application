"""Shared, conservative stock classification for FirstCry pages."""

from __future__ import annotations

import re
from dataclasses import dataclass
from enum import Enum
from html.parser import HTMLParser


class StockStatus(str, Enum):
    IN_STOCK = "in_stock"
    OUT_OF_STOCK = "out_of_stock"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class StockClassification:
    status: StockStatus
    reason: str
    matched_phrase: str | None = None


BLOCK_OR_ERROR_MARKERS = (
    "verify you are human",
    "captcha",
    "access denied",
    "request blocked",
    "unusual traffic",
    "security check",
    "service unavailable",
    "site maintenance",
    "temporarily down",
    "something went wrong",
)

OUT_OF_STOCK_MARKERS = (
    "out of stock",
    "sold out",
    "currently unavailable",
    "notify me when available",
    "notify me",
)

IN_STOCK_MARKERS = (
    "add to cart",
    "buy now",
    "add to bag",
)


def _normalize(text: str) -> str:
    return re.sub(r"\s+", " ", text).strip().lower()


def _first_marker(text: str, markers: tuple[str, ...]) -> str | None:
    return next((marker for marker in markers if marker in text), None)


def classify_stock_text(text: str) -> StockClassification:
    """Classify visible page text without guessing when signals are absent."""
    normalized = _normalize(text)
    if not normalized:
        return StockClassification(StockStatus.UNKNOWN, "empty_page")

    marker = _first_marker(normalized, BLOCK_OR_ERROR_MARKERS)
    if marker:
        return StockClassification(StockStatus.UNKNOWN, "blocked_or_error_page", marker)

    marker = _first_marker(normalized, OUT_OF_STOCK_MARKERS)
    if marker:
        return StockClassification(StockStatus.OUT_OF_STOCK, "out_of_stock_signal", marker)

    marker = _first_marker(normalized, IN_STOCK_MARKERS)
    if marker:
        return StockClassification(StockStatus.IN_STOCK, "in_stock_signal", marker)

    return StockClassification(StockStatus.UNKNOWN, "no_known_stock_signal")


class _VisibleTextParser(HTMLParser):
    """Collect visible-ish text without requiring the scraper dependency stack."""

    HIDDEN_TAGS = {"script", "style", "noscript", "template"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.hidden_depth = 0

    def handle_starttag(self, tag: str, _attrs):
        if tag.lower() in self.HIDDEN_TAGS:
            self.hidden_depth += 1

    def handle_endtag(self, tag: str):
        if tag.lower() in self.HIDDEN_TAGS and self.hidden_depth:
            self.hidden_depth -= 1

    def handle_data(self, data: str):
        if not self.hidden_depth:
            self.parts.append(data)


def classify_stock_html(html: str) -> StockClassification:
    """Extract visible text and classify it; parser errors remain unknown."""
    if not html or not html.strip():
        return StockClassification(StockStatus.UNKNOWN, "empty_page")
    try:
        parser = _VisibleTextParser()
        parser.feed(html)
        parser.close()
        text = " ".join(parser.parts)
    except Exception:
        return StockClassification(StockStatus.UNKNOWN, "html_parse_error")
    return classify_stock_text(text)


def coerce_stock_status(value: object) -> StockStatus:
    try:
        return StockStatus(value)
    except (TypeError, ValueError):
        return StockStatus.UNKNOWN


def stock_label(value: object) -> str:
    return {
        StockStatus.IN_STOCK: "In Stock",
        StockStatus.OUT_OF_STOCK: "Out of Stock",
        StockStatus.UNKNOWN: "Unknown — could not verify",
    }[coerce_stock_status(value)]


def stock_emoji(value: object) -> str:
    return {
        StockStatus.IN_STOCK: "✅",
        StockStatus.OUT_OF_STOCK: "❌",
        StockStatus.UNKNOWN: "❔",
    }[coerce_stock_status(value)]
