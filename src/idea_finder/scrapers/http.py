from collections.abc import Iterator
from contextlib import contextmanager
from time import monotonic, sleep

import httpx


class PublicHTTP:
    """Sequential requests with bounded retry and an interval between attempts."""

    def __init__(self, client: httpx.Client, interval: float = 1) -> None:
        self.client = client
        self.interval = interval
        self.last_request = float("-inf")

    @contextmanager
    def download(self, url: str, etag: str | None, max_bytes: int) -> Iterator[httpx.Response]:
        headers = {"If-None-Match": etag} if etag else {}
        for attempt in range(3):
            sleep(max(0, self.last_request + self.interval - monotonic()))
            self.last_request = monotonic()
            with self.client.stream("GET", url, headers=headers) as response:
                # Respect the publisher's instruction by deferring the scan on 429.
                if response.status_code == 429:
                    raise ValueError("Publisher rate limited the download")
                if response.status_code in {500, 502, 503, 504} and attempt < 2:
                    sleep(2**attempt)
                    continue
                if response.status_code != 304:
                    response.raise_for_status()
                    length = response.headers.get("Content-Length")
                    if length is None or not 0 < int(length) <= max_bytes:
                        raise ValueError("Unexpected publisher download size")
                yield response
                return
