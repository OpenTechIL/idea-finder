import csv
from collections.abc import Iterable
from datetime import UTC, datetime

from pydantic import HttpUrl

from idea_finder.models import Post
from idea_finder.scrapers.http import PublicHTTP
from idea_finder.scrapers.tel_aviv import FIELDS, URL

SOURCE = "Tel Aviv-Yafo 106 Plus · pilot"
# Reviewed publisher taxonomy values describing public services. Free text, routing
# tags, location fields and request identifiers never enter the pilot pipeline.
TOPICS = (
    "אחזקת השירותים בחוף",
    "אחזקת מתקנים",
    "אסבסט ברחוב/מדרכה/כביש",
    "אפליקציה- תקלה",
    "בור / מכשול במדרכה",
    "בור / מפגע בכביש ייחודי - איילון או גשרי איילון",
    "בור / מפגע בכביש סלול",
    "בור בגינה ציבורית",
    "הדברה בגינה/ שטח ירוק",
    "הדברה במוסדות חינוך",
    "הדברה עכברים / חולדות",
    "הדברת יתושים",
    "הדברת מקקים",
    "הדברת עשביה",
    "מדרכת אספלט",
    "מטרד עשן / ריח",
    "מטרד רעש מכבישים",
    "מכסה בריכת מים - תקלה",
    "מכסה כוך ביוב - תקלה",
    "מפגעים בטיילת",
    "מפוח עלים",
    "ניקיון החוף",
    "תקלת חשמל בחוף",
    "תקלת מים / ביוב בחוף",
)


def sample_posts(lines: Iterable[str], limit: int) -> list[Post]:
    reader = csv.DictReader(lines, delimiter=";", strict=True)
    if reader.fieldnames is None or not FIELDS.issubset(reader.fieldnames):
        raise ValueError("Tel Aviv 106 CSV schema changed")
    topics = TOPICS[:limit]
    pending = set(topics)
    posts: dict[str, Post] = {}
    for row in reader:
        topic = row["new_level3idName"]
        if topic not in pending or row["Value"] != "קריאת שירות" or row["cnt_incidentId"] != "1":
            continue
        year, month = (int(row[field]) for field in ("year_create", "month_create"))
        posts[topic] = Post(
            source=SOURCE,
            external_id=f"{year:04d}-{month:02d}:{topic}",
            url=HttpUrl(f"{URL}#row={reader.line_num}"),
            published_at=datetime(year, month, 1, tzinfo=UTC),
            text=f"קריאת שירות למוקד 106, עיריית תל אביב-יפו. תת נושא עירוני: {topic}.",
        )
        pending.remove(topic)
        if not pending:
            break
    if pending:
        raise ValueError(f"Tel Aviv 106 pilot missing {len(pending)} reviewed labels")
    return [posts[topic] for topic in topics]


class TelAviv106Sample:
    def __init__(self, http: PublicHTTP) -> None:
        self.http = http

    def fetch(self, limit: int) -> list[Post]:
        with self.http.download(URL, None, 256_000_000) as response:
            response.encoding = "utf-16"
            return sample_posts(response.iter_lines(), limit)
