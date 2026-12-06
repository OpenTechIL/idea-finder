import csv
from collections import Counter
from collections.abc import Iterable

from pydantic import HttpUrl

from idea_finder.models import Category, Evidence
from idea_finder.scrapers.http import PublicHTTP

SOURCE = "Tel Aviv-Yafo 106 Plus"
URL = "https://saopendata.blob.core.windows.net/open-data-public-site/PniyotKriyot106.csv"
FIELDS = {
    "new_level1idName",
    "new_level2idName",
    "new_level3idName",
    "Value",
    "year_create",
    "month_create",
    "k_rova",
    "cnt_incidentId",
}
TOPICS: dict[str, tuple[Category, str, str]] = {
    "Road and sidewalk hazards": (
        "Transport & parking",
        "Use district-level reports to prioritize pavement inspections and repair queues.",
        "השתמשו בפניות לפי רובע כדי לתעדף בדיקות מדרכות וכבישים ומשימות תיקון.",
    ),
    "Noise disturbances": (
        "Other",
        "Pilot a routing dashboard for noise reports and compare response times across districts.",
        "נסו לוח ניתוב לפניות רעש והשוו זמני טיפול בין הרבעים.",
    ),
    "Municipal app faults": (
        "Resident services & digital",
        "Connect app fault reports to release monitoring and track whether fixes reduce requests.",
        "קשרו פניות על תקלות ביישומון לניטור גרסאות ובדקו אם תיקונים מפחיתים פניות.",
    ),
}
LABELS = {
    ("בורות/מכסים", "בור בכביש / בדרך עפר"): "Road and sidewalk hazards",
    ("בורות/מכסים", "בור/ מפגע במדרכה"): "Road and sidewalk hazards",
    ("איכות הסביבה", "רעש"): "Noise disturbances",
}


def parse_csv(lines: Iterable[str]) -> list[Evidence]:
    reader = csv.DictReader(lines, delimiter=";", strict=True)
    if reader.fieldnames is None or not FIELDS.issubset(reader.fieldnames):
        raise ValueError("Tel Aviv 106 CSV schema changed")
    totals: Counter[tuple[str, str | None, str]] = Counter()
    for row in reader:
        if None in row or any(row[field] is None for field in FIELDS):
            raise ValueError("Malformed Tel Aviv 106 CSV row")
        if row["Value"] != "קריאת שירות":
            continue
        labels = (row["new_level1idName"], row["new_level2idName"])
        topic = LABELS.get(labels)
        if labels[0] == "אינטרנט ושירותים מקוונים" and row["new_level3idName"] in {
            "אפליקציה- תקלה",
            "אפליקציית חופים - תקלה",
        }:
            topic = "Municipal app faults"
        if topic is None:
            continue
        year, month, count = (
            int(row[field]) for field in ("year_create", "month_create", "cnt_incidentId")
        )
        if not (2000 <= year <= 2100 and 1 <= month <= 12 and count >= 0):
            raise ValueError("Invalid Tel Aviv 106 period or count")
        code = row["k_rova"].strip()
        district = (
            str(int(code))
            if code in {str(n) for n in range(1, 10)} | {f"0{n}" for n in range(1, 10)}
            else None
        )
        totals[(f"{year:04d}-{month:02d}", district, topic)] += count
    if not totals:
        raise ValueError("No reviewed Tel Aviv 106 classifications found")
    output = []
    for (period, district, topic), count in totals.items():
        if count < 5:
            continue
        category, suggestion_en, suggestion_he = TOPICS[topic]
        output.append(
            Evidence(
                key=f"{period}:{district}:{topic}",
                source=SOURCE,
                url=HttpUrl(URL),
                city="תל אביב-יפו",
                area=district,
                period=period,
                topic=topic,
                category=category,
                requests=count,
                suggestion_en=suggestion_en,
                suggestion_he=suggestion_he,
            )
        )
    return output


class TelAviv106:
    name = SOURCE

    def __init__(self, http: PublicHTTP) -> None:
        self.http = http

    def fetch(self, etag: str | None) -> tuple[list[Evidence], str | None] | None:
        with self.http.download(URL, etag, 256_000_000) as response:
            if response.status_code == 304:
                return None
            response.encoding = "utf-16"
            return parse_csv(response.iter_lines()), response.headers.get("ETag")
