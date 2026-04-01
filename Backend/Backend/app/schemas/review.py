from pydantic import BaseModel


class FieldReview(BaseModel):
    field_name: str
    normalized_value: float | None = None
    raw_value: str | None = None
    human_readable: str | None = None
    unit: str | None = None
    period: str | None = None
    status: str = "extracted"


class ReviewRequest(BaseModel):
    fields: list[FieldReview]
