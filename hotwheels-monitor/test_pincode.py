#!/usr/bin/env python3
"""
Test script to verify pincode functionality
"""

from firstcry_scraper import CatalogSearchStatus, FirstCryScraper
from stock_status import stock_emoji, stock_label

def test_pincode():
    scraper = FirstCryScraper()
    
    print("🔍 Testing pincode 401209...")
    result = scraper.search_hotwheels(pincode="401209", max_pages=1)
    products = result.products
    
    if result.status == CatalogSearchStatus.UNAVAILABLE:
        print(f"❌ {result.error}")
    elif products:
        print(f"✅ Found {len(products)} products for pincode 401209:")
        for i, product in enumerate(products[:3], 1):  # Show first 3
            stock_status = f"{stock_emoji(product.get('stock_status'))} {stock_label(product.get('stock_status'))}"
            print(f"{i}. {product['title']}")
            print(f"   Price: {product['price']}")
            print(f"   Status: {stock_status}")
            print()
    else:
        print("❌ No products found for pincode 401209")

if __name__ == "__main__":
    test_pincode()
