"""Sends a request again when the server was busy or dropped the connection; never after a timeout."""

import time
from collections.abc import Callable
from itertools import count

import httpx

BUSY_STATUS = {429, 502, 503, 504}
RESENDS = 2
BACKOFF_SECONDS = 1.0


def send(request: Callable[[], httpx.Response], accepts: Callable[[int], bool] = lambda status: False) -> tuple[httpx.Response, int]:
    """The final response and the number of tries; the last connection error is raised."""
    for tries in count(1):
        last = tries > RESENDS
        try:
            response = request()
        except (httpx.NetworkError, httpx.ProxyError, httpx.RemoteProtocolError):
            if last:
                raise
        else:
            if last or accepts(response.status_code) or response.status_code not in BUSY_STATUS:
                return response, tries
        time.sleep(BACKOFF_SECONDS * 2 ** (tries - 1))
