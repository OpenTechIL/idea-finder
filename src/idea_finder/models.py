from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, StringConstraints

Category = Literal[
    "Transport & parking",
    "Sanitation & cleanliness",
    "Education & community",
    "Personal safety",
    "Planning & construction",
    "Resident services & digital",
    "Other",
]
ItemType = Literal["Problem or complaint", "Solution idea", "Existing initiative"]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Solution = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
Count = Annotated[int, Field(ge=0)]


class Post(BaseModel):
    model_config = ConfigDict(extra="forbid")

    source: ShortText
    external_id: ShortText
    url: HttpUrl
    published_at: datetime
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]
    comments: Count | None = None
    likes: Count | None = None


class Insight(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    summary: ShortText
    category: Category
    item_type: ItemType
    city: ShortText | None
    potential: Annotated[int, Field(ge=1, le=5)]
    technology_suggestion: Solution | None


class Analysis(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    insight: Insight | None


class Evidence(BaseModel):
    """A publisher's aggregate of service requests for one period and geography."""

    model_config = ConfigDict(extra="forbid", strict=True)

    key: ShortText
    source: ShortText
    url: HttpUrl
    city: ShortText
    area: ShortText | None = None
    period: Annotated[str, StringConstraints(pattern=r"^[0-9]{4}(-(0[1-9]|1[0-2]))?$")]
    topic: ShortText
    category: Category
    requests: Annotated[int, Field(gt=0)]
    suggestion_en: Solution
    suggestion_he: Solution
