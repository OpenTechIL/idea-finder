from datetime import datetime
from zoneinfo import ZoneInfo

from flask import Flask, Response, abort, render_template, request
from pydantic import HttpUrl, ValidationError

from idea_finder.patterns import HEBREW_TOPICS, recurring_reports, trends
from idea_finder.storage import Result, Store

HEBREW = {
    "Municipal Idea Finder": "מגלים צרכים עירוניים",
    "Municipal service requests and community findings": "פניות לשירותים עירוניים ותובנות מהקהילה",
    "Search": "חיפוש",
    "City": "עיר",
    "All cities": "כל הערים",
    "Source": "מקור",
    "All sources": "כל המקורות",
    "Category": "קטגוריה",
    "All categories": "כל הקטגוריות",
    "Minimum potential": "פוטנציאל מזערי",
    "Filter": "סינון",
    "Evidence sources": "מקורות מידע",
    "Service-request trends": "מגמות בפניות לשירות",
    "Official service requests": "פניות רשמיות לשירות",
    "Requests in selected evidence": "פניות בנתונים שנבחרו",
    "Recurring complaint groups": "קבוצות של תלונות חוזרות",
    "Top districts in latest period": "הרבעים עם הכי הרבה פניות בתקופה האחרונה",
    "District": "רובע",
    "Latest period": "התקופה האחרונה",
    "Change from prior period": "שינוי מהתקופה הקודמת",
    "View source": "למקור",
    "Individual findings": "ממצאים בודדים",
    "Potential": "פוטנציאל",
    "of": "מתוך",
    "results": "תוצאות",
    "No matching findings.": "אין ממצאים מתאימים.",
    "Technology pilot": "ניסוי טכנולוגי",
    "Issue to investigate": "נושא לבדיקה",
    "comments": "תגובות",
    "likes": "לייקים",
    "Synthetic sample": "דוגמה מלאכותית",
    "Problem or complaint": "בעיה או תלונה",
    "Solution idea": "רעיון לפתרון",
    "Existing initiative": "יוזמה קיימת",
    "Transport & parking": "תחבורה וחניה",
    "Sanitation & cleanliness": "תברואה וניקיון",
    "Education & community": "חינוך וקהילה",
    "Personal safety": "ביטחון אישי",
    "Planning & construction": "תכנון ובנייה",
    "Resident services & digital": "שירותים לתושב",
    "Other": "אחר",
    "חיפה": "חיפה",
    "תל אביב-יפו": "תל אביב-יפו",
    "Haifa 106 statistical yearbook": "שנתון מוקד 106 חיפה",
    "Tel Aviv-Yafo 106 Plus": "מוקד 106 פלוס תל אביב-יפו",
    "Counts reflect the topics and periods available for each source.": (
        "הספירות משקפות את הנושאים והתקופות הזמינים בכל מקור."
    ),
} | HEBREW_TOPICS
ENGLISH = {
    "חיפה": "Haifa",
    "תל אביב-יפו": "Tel Aviv-Yafo",
    "תל אביב": "Tel Aviv",
    "ירושלים": "Jerusalem",
}


def create_app(store: Store) -> Flask:
    app = Flask(__name__)

    @app.after_request
    def secure_response(response: Response) -> Response:
        response.headers["Content-Security-Policy"] = (
            "default-src 'none'; style-src 'self'; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'"
        )
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.template_filter("source_url")
    def source_url(value: str | HttpUrl) -> str | None:
        # Legacy SQLite rows can bypass the validation used on ingestion.
        try:
            url = HttpUrl(value)
        except ValidationError:
            return None
        return str(url) if url.username is None and url.password is None else None

    @app.get("/")
    def dashboard() -> str:
        city = request.args.get("city", "")
        category = request.args.get("category", "")
        source = request.args.get("source", "")
        query = request.args.get("q", "").strip()
        folded_query = query.casefold()
        score = request.args.get("min_score", "1")
        language = "he" if request.args.get("lang") == "he" else "en"
        labels = HEBREW if language == "he" else ENGLISH
        if score not in {"1", "2", "3", "4", "5"}:
            abort(400, "Minimum potential must be between 1 and 5.")

        rows = store.results()
        current_month = datetime.now(ZoneInfo("Asia/Jerusalem")).strftime("%Y-%m")
        evidence = [row for row in store.evidence() if row.period < current_month]
        cities = sorted(
            ({row["insight"].city or "" for row in rows} | {row.city for row in evidence}) - {""}
        )
        categories = sorted(
            {row["insight"].category for row in rows} | {row.category for row in evidence}
        )
        sources = sorted({row["source"] for row in rows} | {row.source for row in evidence})

        def label(value: str) -> str:
            return labels.get(value, value)

        def matches_filters(
            row_city: str | None, row_category: str, row_source: str, *search: str
        ) -> bool:
            return (
                (not city or city == row_city)
                and (not category or category == row_category)
                and (not source or source == row_source)
                and (
                    not folded_query
                    or any(
                        folded_query in token.casefold()
                        for token in (
                            row_city or "",
                            label(row_city or ""),
                            row_category,
                            label(row_category),
                            row_source,
                            label(row_source),
                            *search,
                        )
                    )
                )
            )

        matches: list[Result] = []
        for row in rows:
            item = row["insight"]
            if item.potential >= int(score) and matches_filters(
                item.city,
                item.category,
                row["source"],
                item.summary,
                item.technology_suggestion or "",
            ):
                matches.append(row)
        selected = [
            row
            for row in evidence
            if matches_filters(
                row.city,
                row.category,
                row.source,
                row.topic,
                label(row.topic),
                row.suggestion_en,
                row.suggestion_he,
            )
        ]
        groups = recurring_reports(matches)
        return render_template(
            "dashboard.html",
            rows=matches,
            cities=cities,
            categories=categories,
            sources=sources,
            city=city,
            category=category,
            source=source,
            query=query,
            score=int(score),
            total=len(rows),
            language=language,
            t=label,
            groups=groups,
            request_count=sum(row.requests for row in selected),
            trends=trends(selected),
            source_count=len({row.source for row in selected} | {row["source"] for row in matches}),
        )

    return app
