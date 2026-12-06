import csv
import logging
import sqlite3
import subprocess
from collections.abc import Callable, Iterable
from typing import Protocol

import httpx

from idea_finder.models import Evidence
from idea_finder.scrapers.haifa import Haifa106
from idea_finder.scrapers.http import PublicHTTP
from idea_finder.scrapers.tel_aviv import TelAviv106
from idea_finder.storage import Store

log = logging.getLogger(__name__)


class EvidenceSource(Protocol):
    name: str

    def fetch(self, etag: str | None) -> tuple[list[Evidence], str | None] | None: ...


SOURCES: dict[str, Callable[[PublicHTTP], EvidenceSource]] = {
    "haifa106": Haifa106,
    "telaviv106": TelAviv106,
}


def collect(store: Store, sources: Iterable[EvidenceSource]) -> bool:
    succeeded = True
    for source in sources:
        try:
            etag, generation = store.snapshot(source.name)
            snapshot = source.fetch(etag)
            if snapshot is None:
                log.info("%s unchanged", source.name)
                continue
            rows, new_etag = snapshot
            if store.replace_evidence(source.name, generation, new_etag, rows):
                log.info("%s stored %d aggregate records", source.name, len(rows))
            else:
                log.info("%s already refreshed by another collector", source.name)
        except (
            csv.Error,
            httpx.HTTPError,
            OSError,
            ValueError,
            sqlite3.Error,
            subprocess.SubprocessError,
        ) as exc:
            # Avoid logging untrusted payloads, request contents or credentials.
            log.error("%s failed (%s)", source.name, type(exc).__name__)
            succeeded = False
    return succeeded
