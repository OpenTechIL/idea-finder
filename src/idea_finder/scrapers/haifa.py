import re
import subprocess

from pydantic import HttpUrl

from idea_finder.models import Category, Evidence
from idea_finder.scrapers.http import PublicHTTP

SOURCE = "Haifa 106 statistical yearbook"
URL = (
    "https://www.haifa.muni.il/wp-content/uploads/2026/04/"
    "%D7%AA%D7%A9%D7%AA%D7%99%D7%95%D7%AA-%D7%95%D7%A9%D7%99%D7%A8%D7%95%D7%AA"
    "%D7%99%D7%9D-%D7%A2%D7%99%D7%A8%D7%95%D7%A0%D7%99%D7%99%D7%9D-2025.pdf"
)
TOPICS: dict[str, tuple[Category, str, str]] = {
    "Sanitation": (
        "Sanitation & cleanliness",
        "Compare sanitation requests with collection schedules and flag repeated service gaps.",
        "השוו פניות תברואה ללוחות האיסוף והתריעו על פערי שירות חוזרים.",
    ),
    "Maintenance of gardens": (
        "Planning & construction",
        "Link garden maintenance work orders to park assets and track repeat requests.",
        "קשרו משימות תחזוקה לנכסי הגינות ועקבו אחר פניות חוזרות.",
    ),
    "Traffic signs": (
        "Transport & parking",
        "Link inspection queues to an inventory of traffic signs and track closure times.",
        "קשרו את תור הבדיקות למלאי התמרורים ועקבו אחר זמני הסגירה.",
    ),
    "Parking authority": (
        "Transport & parking",
        "Break down parking requests by reason before piloting improvements to guidance.",
        "פלחו פניות חניה לפי סיבה לפני ניסוי בשיפור המידע לציבור.",
    ),
    "Lighting and traffic lights": (
        "Transport & parking",
        "Link outage reports to signal and lighting assets to prioritize repeat faults.",
        "קשרו דיווחי תקלות לנכסי התאורה והרמזורים ותעדפו תקלות חוזרות.",
    ),
    "Maintenance of roads": (
        "Transport & parking",
        "Combine road maintenance requests with inspections in a repair-priority queue.",
        "שלבו פניות תחזוקת דרכים עם בדיקות שטח בתור תיקונים לפי עדיפות.",
    ),
}
YEARS = ("2024", "2023", "2022")


def parse_chart(text: str) -> list[Evidence]:
    chart = re.search(
        r"Distribution Applications by the Responsible Party(.*?)Notes: 1\. Total municipal",
        text,
        re.S,
    )
    if chart is None:
        raise ValueError("Haifa 106 chart not found")
    rows: list[Evidence] = []
    for topic, (category, suggestion_en, suggestion_he) in TOPICS.items():
        pattern = (
            r"^[ \t]*([\d,]+)[ \t]*\n"
            rf"[ \t]*{re.escape(topic)}[ \t]+[^\d\n]*?([\d,]+)[ \t]*\n"
            r"[ \t]*([\d,]+)[ \t]*$"
        )
        match = re.search(pattern, chart[1], re.M)
        if match is None:
            raise ValueError("Haifa 106 chart layout changed")
        for year, count in zip(YEARS, match.groups(), strict=True):
            rows.append(
                Evidence(
                    key=f"{year}:{topic}",
                    source=SOURCE,
                    url=HttpUrl(f"{URL}#page=24"),
                    city="חיפה",
                    period=year,
                    topic=topic,
                    category=category,
                    requests=int(count.replace(",", "")),
                    suggestion_en=suggestion_en,
                    suggestion_he=suggestion_he,
                )
            )
    return sorted(rows, key=lambda row: (row.period, row.requests), reverse=True)


class Haifa106:
    name = SOURCE

    def __init__(self, http: PublicHTTP) -> None:
        self.http = http

    def fetch(self, etag: str | None) -> tuple[list[Evidence], str | None] | None:
        with self.http.download(URL, etag, 12_000_000) as response:
            if response.status_code == 304:
                return None
            data = response.read()
            new_etag = response.headers.get("ETag")
        text = subprocess.run(
            ["pdftotext", "-layout", "-f", "24", "-l", "24", "-", "-"],
            input=data,
            capture_output=True,
            check=True,
            timeout=20,
        ).stdout.decode("utf-8")
        return parse_chart(text), new_etag
