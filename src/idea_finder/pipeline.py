from collections import Counter

from idea_finder.analyzer import Analyzer
from idea_finder.scrapers import Source
from idea_finder.storage import Store


def ingest(source: Source, analyzer: Analyzer, store: Store, limit: int) -> dict[str, int]:
    counts: Counter[str] = Counter({"relevant": 0, "irrelevant": 0, "skipped": 0})
    for post in source.fetch(limit):
        counts[store.record(post, analyzer)] += 1
    return dict(counts)
