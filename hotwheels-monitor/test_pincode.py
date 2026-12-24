#!/usr/bin/env python3
"""
Test script to verify pincode functionality
"""

from firstcry_scraper import CatalogSearchStatus, FirstCryScraper
from stock_status import stock_emoji, stock_label

def test_pincode():
    scraper = FirstCryScraper()
    
    print("🔍 Testing pincode 401209...")
    result = scraper.search_hotwheels(pincode="401209")
    products = result.products
    
    if result.status == CatalogSearchStatus.UNAVAILABLE:
        print(f"❌ {result.error}")
    elif products:
        print(f"⚠️ {len(products)} products sampled for pincode 401209; catalog coverage is partial:")
        for i, product in enumerate(products[:3], 1):  # Show first 3
            stock_status = f"{stock_emoji(product.get('stock_status'))} {stock_label(product.get('stock_status'))}"
            print(f"{i}. {product['title']}")
            print(f"   Price: {product['price']}")
            print(f"   Status: {stock_status}")
            print()
    else:
        print("⚠️ No products confirmed in this one sample; catalog coverage is partial.")

if __name__ == "__main__":
    test_pincode()
