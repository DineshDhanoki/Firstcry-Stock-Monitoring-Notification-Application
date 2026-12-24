#!/usr/bin/env python3
"""
FirstCry HotWheels Product Scraper
Samples one FirstCry HotWheels category URL with incomplete coverage
"""

import requests
from bs4 import BeautifulSoup
import time
import logging
import math
import threading
from decimal import Decimal, InvalidOperation
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from urllib.parse import urljoin, urlsplit, urlunsplit
from dataclasses import dataclass, field
from enum import Enum
from stock_status import (
    StockStatus,
    classify_stock_html,
    classify_stock_text,
    stock_emoji,
    stock_label,
)
from product_validation import (
    ProductInputError,
    normalize_title,
    safe_firstcry_get,
    validate_firstcry_url,
    validate_pincode,
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")


class CatalogSearchStatus(str, Enum):
    """Outcome of a FirstCry catalog search."""

    SUCCESS = "success"
    PARTIAL = "partial"
    EMPTY = "empty"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class CatalogSearchResult:
    """Products plus an explicit outcome; failures never masquerade as data."""

    status: CatalogSearchStatus
    products: list[dict] = field(default_factory=list)
    error: str | None = None
    pages_scanned: int = 0
    stop_reason: str | None = None
    failed_page: int | None = None
    skipped_candidates: bool = False


CATALOG_UNAVAILABLE_MESSAGE = (
    "FirstCry's catalog could not be verified. Please try again shortly."
)
CATALOG_PARTIAL_MESSAGE = "Catalog coverage is incomplete; more products may exist."
MAX_CATALOG_PAGES = 1
CATALOG_ATTEMPTS = 2
CATALOG_BACKOFF_SECONDS = 0.5
CATALOG_BACKOFF_MAX_SECONDS = 10
RETRYABLE_CATALOG_STATUSES = {429, 500, 502, 503, 504}
TRANSIENT_CATALOG_ERRORS = (
    TimeoutError, ConnectionError,
    getattr(getattr(requests, "exceptions", None), "Timeout", TimeoutError),
    getattr(getattr(requests, "exceptions", None), "ConnectionError", ConnectionError),
)


def canonical_product_id(url):
    """Use the numeric product segment of a validated FirstCry detail URL."""
    path = urlsplit(validate_firstcry_url(url)).path
    return path.rstrip("/").split("/")[-2]


def catalog_retry_after_seconds(value, now=None):
    """Parse a server minimum wait without shortening it to the local cap."""
    if value is None:
        return None
    try:
        numeric = Decimal(str(value))
    except (InvalidOperation, ValueError):
        try:
            target = parsedate_to_datetime(str(value))
            if target.tzinfo is None:
                target = target.replace(tzinfo=timezone.utc)
            seconds = (target - (now or datetime.now(timezone.utc))).total_seconds()
        except (TypeError, ValueError, IndexError):
            return None
    else:
        if not numeric.is_finite():
            return None
        try:
            seconds = float(numeric)
        except OverflowError:
            seconds = math.inf
        if math.isinf(seconds):
            return math.inf  # Valid enormous delay: block later calls on this instance.
        if Decimal.from_float(seconds) < numeric:
            seconds = math.nextafter(seconds, math.inf)
    return max(0.0, seconds) if math.isfinite(seconds) else None


def safe_catalog_image_url(raw, base_url):
    """Resolve an image URL only when it remains HTTPS on FirstCry's domain."""
    if not isinstance(raw, str) or not raw or len(raw) > 2048:
        return ""
    if any(ord(character) < 32 or ord(character) == 127 or character.isspace()
           for character in raw) or "\\" in raw:
        return ""
    try:
        parsed = urlsplit(urljoin(base_url, raw))
        host = parsed.hostname
        if (parsed.scheme != "https" or not host or
                not (host == "firstcry.com" or host.endswith(".firstcry.com")) or
                parsed.username is not None or parsed.password is not None or
                parsed.port is not None):
            return ""
    except ValueError:
        return ""
    return urlunsplit(("https", parsed.netloc, parsed.path, parsed.query, ""))


def _is_visible(element):
    """Reject explicit hidden markup; external CSS cannot be resolved here."""
    for node in (element, *element.parents):
        if getattr(node, "attrs", None) is None:
            continue
        style = str(node.get("style", "")).lower().replace(" ", "")
        if (node.has_attr("hidden") or node.get("aria-hidden") == "true"
                or "display:none" in style or "visibility:hidden" in style):
            return False
    return True

class FirstCryScraper:
    def __init__(self):
        self.base_url = "https://www.firstcry.com"
        self.hotwheels_url = "https://www.firstcry.com/hotwheels/5/0/113"
        self._catalog_retry_not_before = 0.0
        self._catalog_backoff_lock = threading.Lock()
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })

    def search_hotwheels(self, pincode="400001", max_pages=1):
        """Sample only the initial category URL; coverage is never complete."""
        products = []
        seen_ids = set()
        pages_scanned = 0
        skipped_candidates = False
        try:
            if isinstance(max_pages, bool) or not isinstance(max_pages, int) or max_pages < 1:
                raise ValueError("max_pages must be a positive integer")
            max_pages = min(max_pages, MAX_CATALOG_PAGES)
            pincode = validate_pincode(pincode)
            base_url = f"{self.hotwheels_url}?sort=popularity&q=ard-hotwheels&ref2=q_ard_hotwheels&asid=53241"
        except Exception as error:
            logging.warning("Catalog search setup failed: %s", error)
            return CatalogSearchResult(CatalogSearchStatus.UNAVAILABLE, error=CATALOG_UNAVAILABLE_MESSAGE)

        for page in range(1, max_pages + 1):
            url = base_url
            try:
                for attempt in range(CATALOG_ATTEMPTS):
                    with self._catalog_backoff_lock:
                        if time.monotonic() < self._catalog_retry_not_before:
                            return CatalogSearchResult(
                                CatalogSearchStatus.UNAVAILABLE,
                                error=CATALOG_UNAVAILABLE_MESSAGE,
                                stop_reason="server_backoff",
                            )
                    try:
                        response = safe_firstcry_get(
                            self.session, url, require_product=False, timeout=5,
                            cookies={'FC_PINCODE': pincode},
                        )
                    except TRANSIENT_CATALOG_ERRORS:
                        if attempt + 1 == CATALOG_ATTEMPTS:
                            raise
                        time.sleep(CATALOG_BACKOFF_SECONDS * (2 ** attempt))
                        continue
                    status = getattr(response, "status_code", 200)
                    if status in RETRYABLE_CATALOG_STATUSES:
                        requested_wait = catalog_retry_after_seconds(
                            getattr(response, "headers", {}).get("Retry-After")
                        )
                        if requested_wait is not None:
                            with self._catalog_backoff_lock:
                                self._catalog_retry_not_before = max(
                                    self._catalog_retry_not_before,
                                    time.monotonic() + requested_wait,
                                )
                        if (requested_wait is not None and
                                requested_wait > CATALOG_BACKOFF_MAX_SECONDS):
                            return CatalogSearchResult(
                                CatalogSearchStatus.UNAVAILABLE,
                                error=CATALOG_UNAVAILABLE_MESSAGE,
                                stop_reason="server_backoff",
                            )
                        if attempt + 1 == CATALOG_ATTEMPTS:
                            raise RuntimeError(f"Catalog HTTP {status} retries exhausted")
                        delay = max(CATALOG_BACKOFF_SECONDS * (2 ** attempt),
                                    requested_wait or 0)
                        time.sleep(delay)
                        continue
                    if status >= 400:
                        raise RuntimeError(f"Permanent catalog HTTP {status}")
                    response.raise_for_status()
                    break
                soup = BeautifulSoup(response.text, 'html.parser')
                page_text = soup.get_text(" ", strip=True).lower()
                page_products, page_skipped = self._extract_catalog_page(soup)
            except Exception as error:
                logging.warning("Catalog sample failed: %s", error)
                status = CatalogSearchStatus.PARTIAL if pages_scanned else CatalogSearchStatus.UNAVAILABLE
                return CatalogSearchResult(
                    status, products, CATALOG_PARTIAL_MESSAGE if pages_scanned else CATALOG_UNAVAILABLE_MESSAGE,
                    pages_scanned, "page_failed", page, skipped_candidates,
                )

            if classify_stock_text(page_text).reason == "blocked_or_error_page":
                return CatalogSearchResult(
                    CatalogSearchStatus.PARTIAL if products else CatalogSearchStatus.UNAVAILABLE,
                    products, CATALOG_PARTIAL_MESSAGE if products else CATALOG_UNAVAILABLE_MESSAGE,
                    pages_scanned, "unrecognized_page", page, skipped_candidates,
                )
            pages_scanned += 1
            skipped_candidates |= page_skipped
            if not page_products:
                if "no products found" in page_text:
                    return CatalogSearchResult(
                        CatalogSearchStatus.PARTIAL, products, CATALOG_PARTIAL_MESSAGE,
                        pages_scanned, "reported_empty_page", None, skipped_candidates,
                    )
                return CatalogSearchResult(
                    CatalogSearchStatus.PARTIAL if skipped_candidates else CatalogSearchStatus.UNAVAILABLE,
                    products, CATALOG_PARTIAL_MESSAGE if skipped_candidates else CATALOG_UNAVAILABLE_MESSAGE,
                    pages_scanned, "unparseable_candidates" if skipped_candidates else "unrecognized_page",
                    page, skipped_candidates,
                )
            for product in page_products:
                product_id = canonical_product_id(product['url'])
                if product_id not in seen_ids:
                    seen_ids.add(product_id)
                    product['id'] = product_id
                    products.append(product)
        return CatalogSearchResult(
            CatalogSearchStatus.PARTIAL, products, CATALOG_PARTIAL_MESSAGE,
            pages_scanned, "page_limit", None, skipped_candidates,
        )

    def _extract_catalog_page(self, soup):
        """Return parsed products and whether plausible candidates were skipped."""
        selectors = [
            'div.li_inner_block', 'div[class*="li_cont"]',
            'div[class*="product"]',
            'div[class*="item"]', 'div[class*="card"]',
            'div[data-testid*="product"]',
            'div[class*="grid-item"]',
        ]
        products = []
        skipped = False
        seen_containers = set()
        for selector in selectors:
            for container in soup.select(selector):
                identity = id(container)
                if identity in seen_containers:
                    continue
                seen_containers.add(identity)
                product = self._extract_product_info(container)
                if product:
                    products.append(product)
                else:
                    skipped = True
        if products:
            return products, skipped

        for link in soup.find_all('a', href=True):
            if not _is_visible(link):
                continue
            href = link.get('href', '')
            title = link.get_text(strip=True)
            if not (('/hotwheels/' in href or '/hot-wheels/' in href)
                    or ('hot' in title.lower() and 'wheels' in title.lower())):
                continue
            try:
                product_url = validate_firstcry_url(urljoin(self.base_url, href))
                title = normalize_title(title)
            except ProductInputError:
                skipped = True
                continue
            products.append({
                'id': canonical_product_id(product_url), 'title': title,
                'url': product_url, 'price': "Price not available",
                'stock_status': StockStatus.UNKNOWN.value, 'image_url': '',
            })
        return products, skipped

    def _extract_product_info(self, container):
        """Extract product information from a product container"""
        try:
            # Prefer the visible title anchor over image-only or hidden links.
            title_selectors = [
                '.li_txt1 a',
                'a[class*="li_title"]',
                'a[class*="title"]',
                'a[class*="product"]',
                'h3 a',
                'h4 a',
                'a[href*="/hotwheels/"]',
                'a[href*="/hot-wheels/"]'
            ]
            
            title = None
            product_url = None
            for selector in title_selectors:
                for link in container.select(selector):
                    if not _is_visible(link):
                        continue
                    candidate = link.get_text(" ", strip=True)
                    if len(candidate) < 5 or candidate.lower() == "added to cart":
                        continue
                    try:
                        candidate_url = validate_firstcry_url(
                            urljoin(self.base_url, link.get('href', ''))
                        )
                        title = normalize_title(candidate)
                    except ProductInputError:
                        continue
                    product_url = candidate_url
                    break
                if product_url:
                    break
            if not product_url:
                return None
            
            # Product ID from the validated detail URL.
            product_id = canonical_product_id(product_url)
            
            # Try multiple selectors for price
            price_elem = None
            price_selectors = [
                'span[class*="price"]',
                'div[class*="price"]',
                'span[class*="cost"]',
                'div[class*="cost"]',
                'span[class*="amount"]',
                'div[class*="amount"]',
                '.price',
                '.cost',
                '.amount'
            ]
            
            for selector in price_selectors:
                for candidate in container.select(selector):
                    if _is_visible(candidate) and candidate.get_text(strip=True):
                        price_elem = candidate
                        break
                if price_elem:
                    break
            
            price = price_elem.get_text(strip=True) if price_elem else "Price not available"
            
            # Listing markup does not establish reliable availability.
            
            # Image URL
            img_elem = container.find('img')
            image_url = ''
            if img_elem:
                image_url = safe_catalog_image_url(
                    img_elem.get('data-original') or img_elem.get('src') or '',
                    self.base_url,
                )
            
            return {
                'id': product_id,
                'title': title,
                'url': product_url,
                'price': price,
                'stock_status': StockStatus.UNKNOWN.value,
                'image_url': image_url
            }
            
        except Exception as e:
            logging.warning(f"Error extracting product info: {e}")
            return None
    
    def get_product_details(self, product_url, pincode="400001"):
        """Get detailed information about a specific product"""
        try:
            pincode = validate_pincode(pincode)
            self.session.cookies.set('FC_PINCODE', pincode)
            response = safe_firstcry_get(self.session, product_url, timeout=15)
            response.raise_for_status()
            
            soup = BeautifulSoup(response.text, 'html.parser')
            page_text = soup.get_text(" ", strip=True).lower()
            classification = classify_stock_html(response.text)
            
            return {
                'stock_status': classification.status.value,
                'stock_reason': classification.reason,
                'page_text': page_text[:200] + "..." if len(page_text) > 200 else page_text
            }
            
        except Exception as e:
            logging.error(f"Error getting product details: {e}")
            return {
                'stock_status': StockStatus.UNKNOWN.value,
                'stock_reason': 'request_failed',
                'page_text': 'Error loading product',
            }

def main():
    """Test the scraper"""
    scraper = FirstCryScraper()
    
    print("🔍 Searching for HotWheels products on FirstCry...")
    result = scraper.search_hotwheels(pincode="400001")
    products = result.products
    
    if result.status == CatalogSearchStatus.UNAVAILABLE:
        print(f"❌ {result.error}")
    elif result.status == CatalogSearchStatus.PARTIAL:
        print(f"⚠️ {result.error} Showing {len(products)} products from one sample.")
    elif products:
        print(f"\n✅ Found {len(products)} products:")
        for i, product in enumerate(products[:10], 1):  # Show first 10
            stock_status = f"{stock_emoji(product.get('stock_status'))} {stock_label(product.get('stock_status'))}"
            print(f"{i}. {product['title']}")
            print(f"   Price: {product['price']}")
            print(f"   Status: {stock_status}")
            print(f"   URL: {product['url']}")
            print()
    else:
        print("❌ No products found")

if __name__ == "__main__":
    main()
