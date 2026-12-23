"""Pure watchlist mutations shared by local and remote writers."""

from dataclasses import dataclass

from watchlist_identity import new_product_id


@dataclass(frozen=True)
class WatchlistMutationResult:
    status: str
    product: dict | None = None
    previous: dict | None = None


def add_product(config, title, url, pincode):
    products = config["products"]
    duplicate = next(
        (
            product
            for product in products
            if product.get("url") == url
            and str(product.get("pincode")) == str(pincode)
        ),
        None,
    )
    if duplicate is not None:
        return WatchlistMutationResult("duplicate", product=duplicate)

    product = {
        "id": new_product_id(product.get("id") for product in products),
        "title": title,
        "url": url,
        "pincode": str(pincode),
    }
    products.append(product)
    return WatchlistMutationResult("added", product=product)


def remove_product_by_id(config, product_id):
    products = config["products"]
    removed = next(
        (product for product in products if product.get("id") == product_id),
        None,
    )
    if removed is None:
        return WatchlistMutationResult("missing")
    config["products"] = [
        product for product in products if product.get("id") != product_id
    ]
    return WatchlistMutationResult("removed", previous=removed)


def remove_product_by_target(config, url, pincode):
    products = config["products"]
    removed = next(
        (
            product
            for product in products
            if product.get("url") == url
            and str(product.get("pincode")) == str(pincode)
        ),
        None,
    )
    if removed is None:
        return WatchlistMutationResult("missing")
    config["products"] = [
        product
        for product in products
        if not (
            product.get("url") == url
            and str(product.get("pincode")) == str(pincode)
        )
    ]
    return WatchlistMutationResult("removed", previous=removed)


def change_product_pincode(config, product_id, pincode):
    products = config["products"]
    product = next(
        (candidate for candidate in products if candidate.get("id") == product_id),
        None,
    )
    if product is None:
        return WatchlistMutationResult("missing")
    pincode = str(pincode)
    if str(product.get("pincode")) == pincode:
        return WatchlistMutationResult("unchanged", product=product)
    duplicate = any(
        candidate.get("id") != product_id
        and candidate.get("url") == product.get("url")
        and str(candidate.get("pincode")) == pincode
        for candidate in products
    )
    if duplicate:
        return WatchlistMutationResult("duplicate", product=product)

    previous = dict(product)
    updated = dict(product)
    updated["pincode"] = pincode
    updated["state_version"] = product.get("state_version", 0) + 1
    config["products"] = [
        updated if candidate.get("id") == product_id else candidate
        for candidate in products
    ]
    return WatchlistMutationResult("changed", product=updated, previous=previous)
