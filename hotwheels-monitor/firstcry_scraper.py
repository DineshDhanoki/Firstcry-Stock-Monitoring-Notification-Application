#!/usr/bin/env python3
"""
FirstCry HotWheels Product Scraper
Scrapes all HotWheels products from FirstCry website
"""

import requests
from bs4 import BeautifulSoup
import time
import logging
from urllib.parse import urljoin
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
    EMPTY = "empty"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class CatalogSearchResult:
    """Products plus an explicit outcome; failures never masquerade as data."""

    status: CatalogSearchStatus
    products: list[dict] = field(default_factory=list)
    error: str | None = None


CATALOG_UNAVAILABLE_MESSAGE = (
    "FirstCry's catalog is temporarily unavailable. Please try again shortly."
)

class FirstCryScraper:
    def __init__(self):
        self.base_url = "https://www.firstcry.com"
        self.hotwheels_url = "https://www.firstcry.com/hotwheels/5/0/113"
        self.session = requests.Session()
        self.session.headers.update({
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/91.0.4472.124 Safari/537.36'
        })
    
    def search_hotwheels(self, pincode="400001", max_pages=5):
        """Search FirstCry without substituting synthetic products on failure."""
        products = []
        page_failed = False
        
        try:
            # Set pincode cookie
            pincode = validate_pincode(pincode)
            self.session.cookies.set('FC_PINCODE', pincode)
            
            # Use the actual HotWheels category page
            base_url = f"{self.hotwheels_url}?sort=popularity&q=ard-hotwheels&ref2=q_ard_hotwheels&asid=53241"
            
            for page in range(1, max_pages + 1):
                logging.info(f"Scraping HotWheels page {page}...")
                
                # Construct URL with pagination
                if page == 1:
                    url = base_url
                else:
                    url = f"{base_url}&page={page}"
                
                try:
                    response = safe_firstcry_get(
                        self.session, url, require_product=False, timeout=15
                    )
                    response.raise_for_status()
                    
                    soup = BeautifulSoup(response.text, 'html.parser')
                    
                    # Look for product containers - try multiple selectors
                    selectors = [
                        'div[class*="li_cont"]',
                        'div[class*="product"]',
                        'div[class*="item"]',
                        'div[class*="card"]',
                        'div[class*="li_"]',
                        'div[data-testid*="product"]',
                        'div[class*="grid-item"]'
                    ]
                    
                    product_containers = []
                    for selector in selectors:
                        containers = soup.select(selector)
                        if containers and len(containers) > 1:  # More than 1 to avoid single elements
                            product_containers = containers
                            logging.info(f"Found {len(containers)} products with selector: {selector}")
                            break
                    
                    if not product_containers:
                        # Try to find product links directly
                        product_links = soup.find_all('a', href=True)
                        hotwheels_links = []
                        for link in product_links:
                            href = link.get('href', '')
                            text = link.get_text(strip=True).lower()
                            if ('hot' in text and 'wheels' in text) or '/hotwheels/' in href or '/hot-wheels/' in href:
                                hotwheels_links.append(link)
                        
                        if hotwheels_links:
                            logging.info(f"Found {len(hotwheels_links)} HotWheels product links")
                            for i, link in enumerate(hotwheels_links[:20]):  # Limit to 20
                                try:
                                    product_url = validate_firstcry_url(
                                        urljoin(self.base_url, link.get('href', ''))
                                    )
                                    title = normalize_title(
                                        link.get_text(strip=True)
                                        or f"Hot Wheels Product {i+1}"
                                    )
                                except ProductInputError:
                                    continue
                                product = {
                                    'id': f"link_{i}",
                                    'title': title,
                                    'url': product_url,
                                    'price': "Price not available",
                                    'stock_status': StockStatus.UNKNOWN.value,
                                    'image_url': ''
                                }
                                products.append(product)
                    else:
                        for container in product_containers:
                            product = self._extract_product_info(container)
                            if product:
                                products.append(product)
                    
                    # If we found products, break after first page for now
                    if products:
                        logging.info(f"Found {len(products)} products on page {page}")
                        break
                    
                    # Add delay between requests
                    time.sleep(2)
                    
                except Exception as e:
                    logging.warning(f"Error scraping page {page}: {e}")
                    page_failed = True
                    continue

            if products:
                logging.info(f"Found {len(products)} HotWheels products")
                return CatalogSearchResult(CatalogSearchStatus.SUCCESS, products)

            if page_failed:
                logging.error("Catalog search failed without a usable FirstCry response")
                return CatalogSearchResult(
                    CatalogSearchStatus.UNAVAILABLE,
                    error=CATALOG_UNAVAILABLE_MESSAGE,
                )

            logging.info("FirstCry catalog search completed with no products")
            return CatalogSearchResult(CatalogSearchStatus.EMPTY)
            
        except Exception as e:
            logging.error(f"Error searching HotWheels: {e}")
            return CatalogSearchResult(
                CatalogSearchStatus.UNAVAILABLE,
                error=CATALOG_UNAVAILABLE_MESSAGE,
            )
    
    def _extract_product_info(self, container):
        """Extract product information from a product container"""
        try:
            # Try multiple selectors for title
            title_elem = None
            title_selectors = [
                'a[class*="li_title"]',
                'a[class*="title"]',
                'a[class*="product"]',
                'h3 a',
                'h4 a',
                'a[href*="/hotwheels/"]',
                'a[href*="/hot-wheels/"]'
            ]
            
            for selector in title_selectors:
                title_elem = container.select_one(selector)
                if title_elem:
                    break
            
            if not title_elem:
                return None
            
            title = title_elem.get_text(strip=True)
            if not title or len(title) < 5:  # Skip if title is too short
                return None
                
            product_url = title_elem.get('href', '')
            if product_url:
                if product_url.startswith('http'):
                    pass  # Already a full URL
                elif product_url.startswith('/'):
                    product_url = self.base_url + product_url
                else:
                    product_url = self.base_url + '/' + product_url
            else:
                product_url = "#"
            product_url = validate_firstcry_url(product_url)
            title = normalize_title(title)
            
            # Product ID from URL
            product_id = product_url.split('/')[-1] if '/' in product_url else f"prod_{hash(title)}"
            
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
                price_elem = container.select_one(selector)
                if price_elem and price_elem.get_text(strip=True):
                    break
            
            price = price_elem.get_text(strip=True) if price_elem else "Price not available"
            
            # If no price found, try to find any text with ₹ symbol
            if price == "Price not available":
                text_content = container.get_text()
                import re
                price_match = re.search(r'₹\s*[\d,]+', text_content)
                if price_match:
                    price = price_match.group()
            
            # Stock status — classify visible signals conservatively.
            stock_indicators = [
                'span[class*="out_of_stock"]',
                'div[class*="out_of_stock"]',
                'span[class*="sold_out"]',
                'div[class*="sold_out"]',
                'span[class*="unavailable"]',
                'div[class*="unavailable"]'
            ]
            
            stock_text = container.get_text(" ", strip=True)
            for selector in stock_indicators:
                if container.select_one(selector):
                    stock_text += " out of stock"
                    break
            classification = classify_stock_text(stock_text)
            
            # Image URL
            img_elem = container.find('img')
            image_url = ''
            if img_elem:
                image_url = img_elem.get('data-original') or img_elem.get('src') or ''
                if image_url and not image_url.startswith('http'):
                    image_url = self.base_url + image_url
            
            return {
                'id': product_id,
                'title': title,
                'url': product_url,
                'price': price,
                'stock_status': classification.status.value,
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
    result = scraper.search_hotwheels(pincode="400001", max_pages=2)
    products = result.products
    
    if result.status == CatalogSearchStatus.UNAVAILABLE:
        print(f"❌ {result.error}")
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
