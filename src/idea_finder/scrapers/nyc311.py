from datetime import UTC, datetime
from time import sleep
from zoneinfo import ZoneInfo

import httpx
from pydantic import BaseModel, TypeAdapter

from idea_finder.models import Post

ENDPOINT = "https://data.cityofnewyork.us/resource/erm2-nwe9.json"
VIEW = "https://data.cityofnewyork.us/resource/erm2-nwe9.json?unique_key="
FIELDS = "unique_key,created_date,complaint_type,descriptor"


class RequestRow(BaseModel):
    unique_key: str
    created_date: str
    complaint_type: str
    descriptor: str | None = None


class NYC311Source:
    def __init__(self, client: httpx.Client, token: str | None = None) -> None:
        self.client = client
        self.headers = {"X-App-Token": token} if token else {}

    def fetch(self, limit: int) -> list[Post]:
        if not 1 <= limit <= 100:
            raise ValueError("NYC 311 limits must be between 1 and 100.")
        # One bounded query per scan. Pause before each request, including manual reruns.
        sleep(1)
        response = self.client.get(
            ENDPOINT,
            params={
                "$select": FIELDS,
                "$order": "created_date DESC, unique_key DESC",
                "$limit": str(limit),
            },
            headers=self.headers,
        )
        if response.status_code == 429:
            retry = response.headers.get("Retry-After", "unavailable")
            raise ValueError(f"NYC Open Data rate limit reached. Retry-After: {retry}.")
        response.raise_for_status()
        posts = []
        for row in TypeAdapter(list[RequestRow]).validate_json(response.content):
            if not (row.unique_key.isascii() and row.unique_key.isdecimal()):
                raise ValueError("NYC 311 returned an invalid record ID.")
            published = datetime.fromisoformat(row.created_date)
            published = published.replace(tzinfo=ZoneInfo("America/New_York")).astimezone(UTC)
            text = f"Municipal service request in New York City: {row.complaint_type}"
            if row.descriptor:
                text += f" — {row.descriptor}"
            posts.append(
                Post.model_validate(
                    {
                        "source": "NYC 311",
                        "external_id": row.unique_key,
                        "published_at": published,
                        "url": VIEW + row.unique_key,
                        "text": text,
                    }
                )
            )
        return posts
