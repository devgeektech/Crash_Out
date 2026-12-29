"""Retries for requests that never reached the server."""
from __future__ import annotations

import logging
import re
import time
from typing import Callable, TypeVar

import requests
from urllib3.exceptions import ConnectTimeoutError, MaxRetryError, NewConnectionError

logger = logging.getLogger("app.merch.network")

T = TypeVar("T")
DELAYS = (3.0, 8.0)
# After retries run out, other requests fail at once for this long.
COOLDOWN = 30.0
_down_until = 0.0


_RAW = re.compile(r"(?:Printify \w+ \S+ could not be reached: )?HTTPS?ConnectionPool\(host='([^']+)'.*", re.S)
_SERVICES = {"openai": "OpenAI", "printify": "Printify", "shopify": "Shopify", "amazonaws": "storage"}


def readable(message: str) -> str:
    """Replace a raw connection error with a short message."""
    def short(match: "re.Match[str]") -> str:
        host = match.group(1).lower()
        name = next((label for key, label in _SERVICES.items() if key in host), host)
        return f"Could not reach {name}. Check the internet connection and try again."
    return _RAW.sub(short, message or "")


def not_connected(exc: BaseException) -> bool:
    """True when the connection could not be opened, so sending again is safe."""
    if isinstance(exc, requests.exceptions.ConnectTimeout):
        return True
    if not isinstance(exc, requests.exceptions.ConnectionError) or not exc.args:
        return False
    cause = exc.args[0]
    reason = cause.reason if isinstance(cause, MaxRetryError) else cause
    # NameResolutionError is a NewConnectionError.
    return isinstance(reason, (NewConnectionError, ConnectTimeoutError))


def send(call: Callable[[], T], what: str) -> T:
    global _down_until
    delays = () if time.monotonic() < _down_until else DELAYS
    for attempt in range(len(delays) + 1):
        try:
            result = call()
        except requests.exceptions.ConnectionError as exc:
            if not not_connected(exc):
                raise
            if attempt == len(delays):
                if delays:
                    _down_until = time.monotonic() + COOLDOWN
                raise
            logger.warning("Could not connect to %s; retrying in %.0fs", what, delays[attempt])
            time.sleep(delays[attempt])
            continue
        _down_until = 0.0
        return result
    raise AssertionError("unreachable")
