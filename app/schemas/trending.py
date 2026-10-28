from pydantic import BaseModel, ConfigDict


class TrendingTopicOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    topic: str
    genre: str
    """The publisher (older clients show it under the topic)."""
    growth: str
    """The publication date, e.g. 'Oct 21' (older clients show it beside the topic)."""
    description: str | None = None
    source_name: str | None = None
    source_url: str | None = None
    published_at: str | None = None
