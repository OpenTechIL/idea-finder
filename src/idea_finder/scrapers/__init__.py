from collections.abc import Iterable
from typing import Protocol

from idea_finder.models import Post


class Source(Protocol):
    def fetch(self, limit: int) -> Iterable[Post]: ...
