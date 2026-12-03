from pathlib import Path

from pydantic import TypeAdapter

from idea_finder.models import Post


class SampleSource:
    def __init__(self, path: Path | None = None) -> None:
        self.path = path or Path(__file__).with_name("sample.json")

    def fetch(self, limit: int) -> list[Post]:
        posts = TypeAdapter(list[Post]).validate_json(self.path.read_bytes())
        return posts[:limit]
