"""The one place the app gets the current time.

Everything (tools, seed data, the system prompt) calls clock.now() instead of
datetime.now(), so evals and demos can freeze time and get the same results
every run.

Times are stored in the DB as shop-local wall-clock strings, "YYYY-MM-DDTHH:MM:SS".
"""

from contextlib import contextmanager
from datetime import datetime
from zoneinfo import ZoneInfo

from frontdesk import config

SHOP_TZ = ZoneInfo(config.SHOP_TIMEZONE)

_frozen: datetime | None = None


def _local(dt: datetime) -> datetime:
    """Treat naive datetimes as shop-local; convert aware ones to shop-local."""
    if dt.tzinfo is None:
        return dt.replace(tzinfo=SHOP_TZ)
    return dt.astimezone(SHOP_TZ)


def now() -> datetime:
    """Current shop-local time (timezone-aware), or the frozen time if set."""
    if _frozen is not None:
        return _frozen
    return datetime.now(SHOP_TZ).replace(microsecond=0)


def freeze(dt: datetime | str) -> None:
    global _frozen
    if isinstance(dt, str):
        dt = datetime.fromisoformat(dt)
    _frozen = _local(dt).replace(microsecond=0)


def unfreeze() -> None:
    global _frozen
    _frozen = None


@contextmanager
def frozen(dt: datetime | str):
    """Temporarily freeze the clock, e.g. `with clock.frozen("2026-12-01T10:00"):`."""
    global _frozen
    previous = _frozen
    freeze(dt)
    try:
        yield
    finally:
        _frozen = previous


def to_db(dt: datetime) -> str:
    return _local(dt).strftime("%Y-%m-%dT%H:%M:%S")


def from_db(value: str) -> datetime:
    return datetime.fromisoformat(value).replace(tzinfo=SHOP_TZ)


if config.NOW_OVERRIDE:
    freeze(config.NOW_OVERRIDE)
