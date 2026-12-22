"""Versioned configuration schema, loading, migration, and safe writes."""

import copy
from dataclasses import dataclass
import math
from pathlib import Path

from atomic_file import atomic_write_bytes, backup_path
from product_validation import (
    ProductInputError,
    normalize_title,
    validate_firstcry_url,
    validate_pincode,
)


CONFIG_SCHEMA_VERSION = 1
MAX_CONFIG_BYTES = 256_000
MAX_PRODUCTS = 500
MAX_DELAY_SECONDS = 3_600


@dataclass(frozen=True)
class ConfigValidationError(ValueError):
    errors: tuple[str, ...]

    def __str__(self):
        lines = "\n".join(f"  - {error}" for error in self.errors)
        return f"Configuration has {len(self.errors)} error(s):\n{lines}"


def migrate_config(config):
    """Migrate the pre-versioned configuration shape to schema v1 in memory."""
    if not isinstance(config, dict):
        return config, False
    migrated = "schema_version" not in config
    result = copy.deepcopy(config)
    if migrated:
        result["schema_version"] = CONFIG_SCHEMA_VERSION
    return result, migrated


def configuration_errors(config):
    """Return every known semantic error instead of failing on the first."""
    config, _ = migrate_config(config)
    if not isinstance(config, dict):
        return ["root: expected a mapping/object"]

    errors = []
    if (
        type(config.get("schema_version")) is not int
        or config.get("schema_version") != CONFIG_SCHEMA_VERSION
    ):
        errors.append(
            f"schema_version: expected {CONFIG_SCHEMA_VERSION}, got "
            f"{config.get('schema_version')!r}"
        )

    products = config.get("products")
    if not isinstance(products, list):
        errors.append("products: expected a list")
        products = []
    elif len(products) > MAX_PRODUCTS:
        errors.append(f"products: at most {MAX_PRODUCTS} entries are allowed")

    seen_ids = {}
    seen_targets = {}
    for index, product in enumerate(products):
        prefix = f"products[{index}]"
        if not isinstance(product, dict):
            errors.append(f"{prefix}: expected a mapping/object")
            continue

        product_id = product.get("id")
        if not isinstance(product_id, str) or not product_id.strip():
            errors.append(f"{prefix}.id: a non-empty text ID is required")
        else:
            normalized_id = product_id.strip()
            if len(normalized_id) > 128:
                errors.append(f"{prefix}.id: must be at most 128 characters")
            elif normalized_id in seen_ids:
                errors.append(
                    f"{prefix}.id: duplicates products[{seen_ids[normalized_id]}].id"
                )
            else:
                seen_ids[normalized_id] = index

        validators = (
            ("title", normalize_title),
            ("url", validate_firstcry_url),
            ("pincode", validate_pincode),
        )
        normalized = {}
        for field, validator in validators:
            try:
                normalized[field] = validator(product.get(field))
            except ProductInputError as error:
                errors.append(f"{prefix}.{field}: {error}")

        if "url" in normalized and "pincode" in normalized:
            target = (normalized["url"], normalized["pincode"])
            if target in seen_targets:
                errors.append(
                    f"{prefix}: duplicates the URL and pincode in "
                    f"products[{seen_targets[target]}]"
                )
            else:
                seen_targets[target] = index

        state_version = product.get("state_version", 0)
        if (
            isinstance(state_version, bool)
            or not isinstance(state_version, int)
            or state_version < 0
            or state_version > 1_000_000
        ):
            errors.append(
                f"{prefix}.state_version: expected an integer from 0 to 1000000"
            )

    delay = config.get("delay_between_requests", 3)
    if (
        isinstance(delay, bool)
        or not isinstance(delay, (int, float))
        or not math.isfinite(delay)
        or delay < 0
        or delay > MAX_DELAY_SECONDS
    ):
        errors.append(
            f"delay_between_requests: expected a number from 0 to {MAX_DELAY_SECONDS}"
        )

    for section in ("telegram", "smtp", "whatsapp"):
        if section in config and not isinstance(config[section], dict):
            errors.append(f"{section}: expected a mapping/object")
    return errors


def validate_config(config):
    migrated, _ = migrate_config(config)
    errors = configuration_errors(migrated)
    if errors:
        raise ConfigValidationError(tuple(errors))
    return migrated


def _load_yaml_with_unique_keys(text):
    import yaml

    if not hasattr(yaml, "SafeLoader") or not hasattr(yaml, "load"):
        return yaml.safe_load(text)

    class UniqueKeyLoader(yaml.SafeLoader):
        pass

    def construct_mapping(loader, node, deep=False):
        mapping = {}
        for key_node, value_node in node.value:
            key = loader.construct_object(key_node, deep=deep)
            try:
                duplicate = key in mapping
            except TypeError as error:
                raise ConfigValidationError(("YAML mapping keys must be scalar",)) from error
            if duplicate:
                raise ConfigValidationError((f"duplicate YAML key: {key!r}",))
            mapping[key] = loader.construct_object(value_node, deep=deep)
        return mapping

    UniqueKeyLoader.add_constructor(
        yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, construct_mapping
    )
    try:
        return yaml.load(text, Loader=UniqueKeyLoader)
    except ConfigValidationError:
        raise
    except yaml.YAMLError as error:
        raise ConfigValidationError((f"YAML syntax: {error}",)) from error


def parse_config_bytes(raw):
    if len(raw) > MAX_CONFIG_BYTES:
        raise ConfigValidationError(
            (f"file exceeds the {MAX_CONFIG_BYTES}-byte safety limit",)
        )
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError as error:
        raise ConfigValidationError(("file is not valid UTF-8",)) from error
    parsed = _load_yaml_with_unique_keys(text)
    migrated, was_migrated = migrate_config(parsed)
    return validate_config(migrated), was_migrated


def load_config_file(path, *, with_metadata=False):
    path = Path(path)
    try:
        if path.stat().st_size > MAX_CONFIG_BYTES:
            raise ConfigValidationError(
                (f"file exceeds the {MAX_CONFIG_BYTES}-byte safety limit",)
            )
        raw = path.read_bytes()
    except ConfigValidationError:
        raise
    except OSError as error:
        raise ConfigValidationError((f"cannot read {path}: {error.strerror}",)) from error
    config, migrated = parse_config_bytes(raw)
    return (config, migrated) if with_metadata else config


def serialize_config(config):
    import yaml

    validated = validate_config(config)
    encoded = yaml.safe_dump(validated, sort_keys=False).encode("utf-8")
    if len(encoded) > MAX_CONFIG_BYTES:
        raise ConfigValidationError(
            (f"serialized file exceeds the {MAX_CONFIG_BYTES}-byte safety limit",)
        )
    return encoded


def save_config_file(config, path):
    path = Path(path)
    preserve_previous = False
    if path.exists():
        try:
            load_config_file(path)
            preserve_previous = True
        except (OSError, ConfigValidationError):
            preserve_previous = False
    atomic_write_bytes(
        path,
        serialize_config(config),
        preserve_previous=preserve_previous,
    )


def restore_config_backup(path):
    path = Path(path)
    backup = backup_path(path)
    try:
        if backup.stat().st_size > MAX_CONFIG_BYTES:
            raise ConfigValidationError(
                (f"recovery backup exceeds the {MAX_CONFIG_BYTES}-byte safety limit",)
            )
        raw = backup.read_bytes()
    except ConfigValidationError:
        raise
    except OSError as error:
        raise ConfigValidationError(
            (f"cannot read recovery backup {backup}: {error.strerror}",)
        ) from error
    config, _ = parse_config_bytes(raw)
    atomic_write_bytes(path, serialize_config(config), preserve_previous=False)
    return config
