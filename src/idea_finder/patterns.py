import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass

from idea_finder.models import Evidence
from idea_finder.storage import Result

# Specific issue concepts shared across Hebrew and English. Order gives precedence
# to more specific patterns when a summary describes several related symptoms.
CONCEPTS = {
    "Pedestrian crossings": r"מעבר[י]? חצ[יי]ה|מעבר[י]? החצ[יי]ה|crosswalk|pedestrian crossing",
    "Road and sidewalk hazards": r"בורות?|מהמור|מכשול במדרכה|pothole|broken sidewalk",
    "Waste collection": r"פינוי (אשפה|פסולת)|איסוף (אשפה|פסולת)|garbage pickup|waste collection",
    "Street lighting": r"תאורת רחוב|תאורה ברחוב|פנסי? רחוב|street.?light",
    "Noise disturbances": r"מטרד[י]? רעש|רעש חזק|noise (complaint|disturbance|nuisance)",
}
HEBREW_TOPICS = {
    "Pedestrian crossings": "מעברי חצייה",
    "Road and sidewalk hazards": "מפגעים בכבישים ובמדרכות",
    "Waste collection": "איסוף אשפה",
    "Street lighting": "תאורת רחוב",
    "Noise disturbances": "מטרדי רעש",
    "Municipal app faults": "תקלות ביישומונים עירוניים",
    "Sanitation": "תברואה",
    "Maintenance of gardens": "תחזוקת גינות",
    "Traffic signs": "תמרורים",
    "Parking authority": "רשות החניה",
    "Lighting and traffic lights": "תאורה ורמזורים",
    "Maintenance of roads": "תחזוקת דרכים",
}


@dataclass
class Trend:
    latest: Evidence
    points: list[tuple[str, int]]
    areas: list[tuple[str, int]]
    delta: int | None
    peak: int


def trends(rows: list[Evidence]) -> list[Trend]:
    grouped: dict[tuple[str, str, str], list[Evidence]] = defaultdict(list)
    for row in rows:
        grouped[row.source, row.city, row.topic].append(row)

    result = []
    for items in grouped.values():
        periods: Counter[str] = Counter()
        for item in items:
            periods[item.period] += item.requests
        points = sorted(periods.items())[-12:]
        latest = max(items, key=lambda item: item.period)
        areas = sorted(
            (
                (item.area, item.requests)
                for item in items
                if item.period == latest.period and item.area is not None
            ),
            key=lambda area: (-area[1], area[0]),
        )
        delta = None
        if len(points) > 1:
            previous, current = points[-2], points[-1]
            if _period_index(current[0]) - _period_index(previous[0]) == 1:
                delta = current[1] - previous[1]
        result.append(Trend(latest, points, areas, delta, max(count for _, count in points)))
    return sorted(
        result, key=lambda trend: (trend.latest.city, trend.latest.source, -trend.points[-1][1])
    )


def _period_index(period: str) -> int:
    if len(period) == 4:
        return int(period)
    return int(period[:4]) * 12 + int(period[-2:])


def recurring_reports(rows: list[Result]) -> list[tuple[str, list[Result]]]:
    groups: dict[tuple[str, str, str], list[Result]] = defaultdict(list)
    seen: set[str] = set()
    for row in rows:
        item = row["insight"]
        if item.item_type != "Problem or complaint" or not item.city or row["url"] in seen:
            continue
        seen.add(row["url"])
        summary = unicodedata.normalize("NFKC", item.summary).casefold()
        summary = "".join(char for char in summary if not unicodedata.combining(char))
        topic = next(
            (label for label, pattern in CONCEPTS.items() if re.search(pattern, summary)),
            " ".join(re.findall(r"[^\W_]+", summary)),
        )
        groups[item.city, item.category, topic].append(row)
    return sorted(
        [(topic, reports) for (_, _, topic), reports in groups.items() if len(reports) >= 2],
        key=lambda group: (-len(group[1]), group[0]),
    )
