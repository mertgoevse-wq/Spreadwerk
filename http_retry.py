"""Parse server-requested delays for public feeds and provider APIs."""
from email.utils import parsedate_to_datetime
from math import ceil
from time import time


def retry_after_seconds(value, *, now=None):
    if not isinstance(value, str):
        return None
    value = value.strip()
    if value.isascii() and value.isdigit() and len(value) <= 8:
        return int(value)
    try:
        date = parsedate_to_datetime(value)
        if date.tzinfo is not None:
            return max(0, ceil(date.timestamp() - (time() if now is None else now)))
    except (TypeError, ValueError, OverflowError, OSError):
        pass
    return None
