"""Country of a client address from the bundled file. Addresses are never stored."""

from functools import cache

import maxminddb

from app.constants import COUNTRY_DATABASE_PATH, REGION_COUNTRIES
from app.settings import Settings


@cache
def _reader() -> maxminddb.Reader:
    return maxminddb.open_database(COUNTRY_DATABASE_PATH)


def country_of(address: str) -> str | None:
    """Two-letter country code, or None for private, invalid or unlisted addresses."""
    try:
        found = _reader().get(address)
    except ValueError:
        return None
    return found.get("country_code") if found else None


def region_blocked(settings: Settings, address: str) -> bool:
    """True when the address is in a blocked region and the free tier applies."""
    blocked = settings.ai_blocked_regions
    if not blocked or settings.gemini_tier == "paid":
        return False
    country = country_of(address)
    if country is None:
        return "unknown" in blocked
    return any(
        country in REGION_COUNTRIES.get(name.upper(), [name.upper()])
        for name in blocked
    )
