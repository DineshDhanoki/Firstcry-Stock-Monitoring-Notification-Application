"""Security boundary for watchlist inputs and FirstCry HTTP requests."""

from dataclasses import dataclass
import re
import unicodedata
from urllib.parse import urljoin, urlsplit, urlunsplit

CANONICAL_HOST = "www.firstcry.com"
MAX_TITLE_LENGTH = 120
MAX_URL_LENGTH = 2048
MAX_REDIRECTS = 3
PRODUCT_PATH = re.compile(r"^/.+/[0-9]+/product-detail/?$")
REDIRECT_STATUSES = {301, 302, 303, 307, 308}


class ProductInputError(ValueError):
    """Raised when untrusted watchlist data violates the security policy."""


@dataclass(frozen=True)
class ValidatedProduct:
    title: str
    url: str
    pincode: str


def _reject_controls(value, field):
    if any(unicodedata.category(character).startswith("C") for character in value):
        raise ProductInputError(f"{field} must not contain control characters.")


def normalize_title(value):
    if not isinstance(value, str):
        raise ProductInputError("Title must be text.")
    _reject_controls(value, "Title")
    title = " ".join(value.split())
    if not title:
        raise ProductInputError("Title is required.")
    if len(title) > MAX_TITLE_LENGTH:
        raise ProductInputError(f"Title must be at most {MAX_TITLE_LENGTH} characters.")
    return title


def validate_pincode(value):
    pincode = str(value) if value is not None else ""
    if len(pincode) != 6 or not pincode.isascii() or not pincode.isdigit():
        raise ProductInputError("Pincode must contain exactly 6 ASCII digits.")
    return pincode


def validate_firstcry_url(value, *, require_product=True):
    """Return a canonical HTTPS FirstCry URL or fail closed."""
    if not isinstance(value, str):
        raise ProductInputError("URL must be text.")
    url = value.strip()
    if not url or len(url) > MAX_URL_LENGTH:
        raise ProductInputError(f"URL must be between 1 and {MAX_URL_LENGTH} characters.")
    _reject_controls(url, "URL")
    if any(character.isspace() for character in url) or "\\" in url or "%" in url:
        raise ProductInputError("URL contains unsafe or non-canonical characters.")
    try:
        parsed = urlsplit(url)
        port = parsed.port
    except ValueError as error:
        raise ProductInputError("URL is malformed.") from error
    if parsed.scheme != "https":
        raise ProductInputError("URL must use HTTPS.")
    if parsed.username is not None or parsed.password is not None:
        raise ProductInputError("URL must not contain credentials.")
    if parsed.hostname != CANONICAL_HOST:
        raise ProductInputError(f"URL host must be exactly {CANONICAL_HOST}.")
    if port is not None:
        raise ProductInputError("URL must not specify a custom port.")
    if parsed.fragment:
        raise ProductInputError("URL must not contain a fragment.")
    if not parsed.path.startswith("/") or parsed.path.startswith("//"):
        raise ProductInputError("URL path is malformed.")
    if "//" in parsed.path or any(part in {".", ".."} for part in parsed.path.split("/")):
        raise ProductInputError("URL path is not canonical.")
    if require_product and not PRODUCT_PATH.fullmatch(parsed.path):
        raise ProductInputError("URL must be a FirstCry product-detail page.")
    path = parsed.path[:-1] if require_product and parsed.path.endswith("/") else parsed.path
    query = "" if require_product else parsed.query
    return urlunsplit(("https", CANONICAL_HOST, path, query, ""))


def validate_product_reference(url, pincode):
    return validate_firstcry_url(url), validate_pincode(pincode)


def validate_product(title, url, pincode):
    return ValidatedProduct(
        title=normalize_title(title),
        url=validate_firstcry_url(url),
        pincode=validate_pincode(pincode),
    )


def safe_firstcry_get(client, url, *, require_product=True, max_redirects=MAX_REDIRECTS, **kwargs):
    """GET a validated URL without allowing a redirect to escape FirstCry."""
    current_url = validate_firstcry_url(url, require_product=require_product)
    for redirect_count in range(max_redirects + 1):
        response = client.get(current_url, allow_redirects=False, **kwargs)
        status = getattr(response, "status_code", 200)
        if status not in REDIRECT_STATUSES:
            return response
        if redirect_count == max_redirects:
            raise ProductInputError("FirstCry redirect limit exceeded.")
        location = getattr(response, "headers", {}).get("Location")
        if not location:
            raise ProductInputError("FirstCry redirect did not include a destination.")
        current_url = validate_firstcry_url(
            urljoin(current_url, location), require_product=require_product
        )
    raise ProductInputError("FirstCry redirect validation failed.")
