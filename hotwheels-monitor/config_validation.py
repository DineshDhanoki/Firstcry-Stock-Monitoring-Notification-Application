"""Aggregate semantic validation for monitor configuration."""

from dataclasses import dataclass

from product_validation import (
    ProductInputError,
    normalize_title,
    validate_firstcry_url,
    validate_pincode,
)


@dataclass(frozen=True)
class ConfigValidationError(ValueError):
    errors: tuple[str, ...]

    def __str__(self):
        lines = "\n".join(f"  - {error}" for error in self.errors)
        return f"Configuration has {len(self.errors)} error(s):\n{lines}"


def configuration_errors(config):
    """Return every known configuration error instead of failing on the first."""
    if not isinstance(config, dict):
        return ["root: expected a mapping/object"]

    errors = []
    products = config.get("products")
    if not isinstance(products, list):
        errors.append("products: expected a list")
        products = []

    for index, product in enumerate(products):
        prefix = f"products[{index}]"
        if not isinstance(product, dict):
            errors.append(f"{prefix}: expected a mapping/object")
            continue

        product_id = product.get("id")
        if not isinstance(product_id, str) or not product_id.strip():
            errors.append(f"{prefix}.id: a non-empty text ID is required")

        validators = (
            ("title", normalize_title),
            ("url", validate_firstcry_url),
            ("pincode", validate_pincode),
        )
        for field, validator in validators:
            try:
                validator(product.get(field))
            except ProductInputError as error:
                errors.append(f"{prefix}.{field}: {error}")

    delay = config.get("delay_between_requests", 3)
    if isinstance(delay, bool) or not isinstance(delay, (int, float)) or delay < 0:
        errors.append("delay_between_requests: expected a non-negative number")

    return errors


def validate_config(config):
    errors = configuration_errors(config)
    if errors:
        raise ConfigValidationError(tuple(errors))
    return config
