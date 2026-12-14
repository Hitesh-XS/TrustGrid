import hashlib
import secrets

API_KEY_PREFIX = "tg_live"


def generate_api_key() -> tuple[str, str, str]:
    """
    Generate a worker API key.

    Returns:
        raw_key: The complete key, shown only once.
        key_prefix: A public lookup identifier.
        key_hash: SHA-256 hash stored in the database.
    """
    key_prefix = secrets.token_hex(6)
    secret = secrets.token_urlsafe(32)

    raw_key = f"{API_KEY_PREFIX}_{key_prefix}.{secret}"
    key_hash = hash_api_key(raw_key)

    return raw_key, key_prefix, key_hash


def hash_api_key(raw_key: str) -> str:
    """Return the SHA-256 digest of an API key."""
    return hashlib.sha256(raw_key.encode("utf-8")).hexdigest()


def extract_key_prefix(raw_key: str) -> str | None:
    """Extract and validate the public prefix from a worker API key."""
    parts = raw_key.split("_", 2)

    if len(parts) != 3:
        return None

    if parts[0] != "tg" or parts[1] != "live":
        return None

    key_parts = parts[2].split(".", 1)

    if len(key_parts) != 2:
        return None

    prefix, secret = key_parts

    if len(prefix) != 12 or not secret:
        return None

    if any(char not in "0123456789abcdef" for char in prefix):
        return None

    return prefix
