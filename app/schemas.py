
from datetime import date
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


Slug = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[a-z0-9][a-z0-9-]*$")]
MetricName = Literal["get_occupancy", "get_delinquency", "get_renewals", "get_make_ready"]


class MetricFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    as_of: date
    property_id: Slug | None = None
    region: Slug | None = None

    @field_validator("as_of", mode="before")
    @classmethod
    def require_calendar_date(cls, value):
        if type(value) is date or (isinstance(value, str) and re.fullmatch(r"\d{4}-\d{2}-\d{2}", value)):
            return value
        raise ValueError("Expected YYYY-MM-DD")


class RenewalFilters(MetricFilters):
    window_days: Annotated[int, Field(strict=True, ge=1, le=90)] = 30


class MetricResult(BaseModel):
    metric: MetricName
    dataset: str
    filters: dict[str, str | int | None]
    status: Literal["observed", "unknown"]
    reason: Literal["unknown_scope", "missing_snapshot"] | None = None
    values: dict[str, int | float | None]
    units: dict[str, str]
    evidence_id: str
