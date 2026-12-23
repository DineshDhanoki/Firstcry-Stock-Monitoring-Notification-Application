"""Stable watchlist identity and monitor-state key helpers."""

import hashlib
import uuid


def new_product_id():
    return f"prod_{uuid.uuid4().hex[:16]}"


def management_token(product_id):
    if not isinstance(product_id, str) or not product_id:
        return None
    return hashlib.sha256(product_id.encode("utf-8")).hexdigest()[:16]


def resolve_management_token(products, token):
    matches = [
        product
        for product in products
        if management_token(product.get("id")) == token
    ]
    return matches[0] if len(matches) == 1 else None


def product_state_key(product):
    product_id = product["id"]
    pincode = str(product["pincode"])
    state_version = product.get("state_version", 0)
    if state_version == 0:
        return f"{product_id}_{pincode}"
    return f"{product_id}_{pincode}_v{state_version}"


def active_state_keys(products):
    return {product_state_key(product) for product in products}
