"""
Simple, safe Redis caching helpers for Too Fresh To Waste (TFTW).

Why this module exists:
  - Speeds up public read-heavy endpoints (listings, restaurants, stats).
  - Uses versioned keys so invalidating filtered lists works cleanly on BOTH
    Redis and Django's local-memory fallback without scanning keys.
  - Wraps cache calls in try/except so the app keeps serving from the database
    if Redis is temporarily unreachable (never turns a cache hiccup into a 500).
  - Never caches private user data (bookings, pickup codes, emails, admin lists).
"""

import hashlib
import json
import logging
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)

# Namespaces for versioned keys
NS_LISTINGS = "listings"
NS_RESTAURANTS = "restaurants"
STATS_CACHE_KEY = "tftw:public_stats"


def _ttl(setting_name: str, fallback: int) -> int:
    return int(getattr(settings, setting_name, fallback))


def safe_cache_get(key: str, default=None):
    """Read from cache without crashing if Redis is down."""
    try:
        value = cache.get(key, default)
        return value
    except Exception as exc:
        logger.warning("Cache GET failed for %s: %s", key, exc)
        return default


def safe_cache_set(key: str, value, timeout: int | None = None) -> bool:
    """Write to cache without crashing if Redis is down."""
    try:
        cache.set(key, value, timeout=timeout)
        return True
    except Exception as exc:
        logger.warning("Cache SET failed for %s: %s", key, exc)
        return False


def safe_cache_delete(key: str) -> None:
    """Delete a cache key without crashing if Redis is down."""
    try:
        cache.delete(key)
    except Exception as exc:
        logger.warning("Cache DELETE failed for %s: %s", key, exc)


def get_cache_version(namespace: str) -> int:
    """Return the current integer version for a cache namespace (starts at 1)."""
    ver_key = f"tftw:ver:{namespace}"
    version = safe_cache_get(ver_key)
    if version is None:
        safe_cache_set(ver_key, 1, timeout=None)
        return 1
    return int(version)


def bump_cache_version(namespace: str) -> None:
    """
    Invalidate all cached entries in a namespace in O(1) time
    by incrementing its version number.
    """
    ver_key = f"tftw:ver:{namespace}"
    try:
        cache.incr(ver_key)
    except ValueError:
        # Key didn't exist yet
        safe_cache_set(ver_key, 2, timeout=None)
    except Exception as exc:
        logger.warning("Cache INCR failed for %s: %s", ver_key, exc)


def make_cache_key(namespace: str, params: dict) -> str:
    """Build a short, Redis-safe deterministic cache key including version."""
    version = get_cache_version(namespace)
    canonical = json.dumps(params, sort_keys=True, default=str)
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:16]
    return f"tftw:{namespace}:v{version}:{digest}"


# ─── Invalidation helpers ─────────────────────────────────────────────────────

def invalidate_stats_cache() -> None:
    safe_cache_delete(STATS_CACHE_KEY)


def invalidate_listings_cache(listing_id: int | None = None) -> None:
    """Call whenever a listing is created, updated, expired, deleted, or booked."""
    bump_cache_version(NS_LISTINGS)
    if listing_id is not None:
        safe_cache_delete(f"tftw:listing:{listing_id}")
    invalidate_stats_cache()


def invalidate_restaurants_cache(restaurant_id: int | None = None) -> None:
    """Call whenever a restaurant is created, edited, approved, or suspended."""
    bump_cache_version(NS_RESTAURANTS)
    # Listings embed restaurant name/city/status, so refresh listings too
    bump_cache_version(NS_LISTINGS)
    if restaurant_id is not None:
        safe_cache_delete(f"tftw:restaurant:{restaurant_id}")
    invalidate_stats_cache()


def listings_ttl() -> int:
    return _ttl("LISTINGS_CACHE_TTL", 60)


def restaurants_ttl() -> int:
    return _ttl("RESTAURANTS_CACHE_TTL", 120)


def stats_ttl() -> int:
    return _ttl("STATS_CACHE_TTL", 60)
