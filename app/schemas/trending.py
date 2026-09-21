from pydantic import BaseModel, ConfigDict


class TrendingTopicOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    topic: str
    genre: str
    growth: str
