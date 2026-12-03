from flask import Flask, abort, render_template, request

from idea_finder.storage import Result, Store


def create_app(store: Store) -> Flask:
    app = Flask(__name__)

    @app.get("/")
    def dashboard() -> str:
        rows = store.results()
        cities = sorted({row["insight"].city or "" for row in rows} - {""})
        categories = sorted({row["insight"].category for row in rows})
        city = request.args.get("city", "")
        category = request.args.get("category", "")
        query = request.args.get("q", "").strip()
        score = request.args.get("min_score", "1")
        if score not in {"1", "2", "3", "4", "5"}:
            abort(400, "Minimum potential must be between 1 and 5.")
        matches: list[Result] = []
        for row in rows:
            insight = row["insight"]
            if city and insight.city != city:
                continue
            if category and insight.category != category:
                continue
            if insight.potential < int(score):
                continue
            searchable = (insight.summary, insight.technology_suggestion or "", row["source"])
            if query and not any(query.casefold() in field.casefold() for field in searchable):
                continue
            matches.append(row)
        return render_template(
            "dashboard.html",
            rows=matches,
            cities=cities,
            categories=categories,
            city=city,
            category=category,
            query=query,
            score=int(score),
            total=len(rows),
        )

    return app
