
from datetime import date
import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


Slug = Annotated[str, Field(min_length=1, max_length=48, pattern=r"^[a-z0-9][a-z0-9-]*$")]
MetricName = Literal["get_occupancy", "get_delinquency", "get_renewals", "get_make_ready"]


class MetricFilters(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    as_of: date
    property_id: Slug | None = None
    region: Slug | None = None

    @field_validator("property_id", "region", mode="before")
    @classmethod
    def normalize_scope_case(cls, value):
        return value.lower() if isinstance(value, str) and value.isascii() else value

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


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: Annotated[str, Field(min_length=1, max_length=400)]


class EvidenceSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    evidence_id: Annotated[str, Field(pattern=r"^ev-[0-9a-f]{24}$")]
    field: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]


class Claim(EvidenceSelection):
    value: int | float | None
    unit: str | None = None


class AnswerDraft(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["answered", "insufficient_data"]
    claims: list[EvidenceSelection] = Field(max_length=16)

    @model_validator(mode="after")
    def claims_match_status(self):
        if bool(self.claims) != (self.status == "answered"):
            raise ValueError("Claims are required only for an answer")
        return self


class Answer(BaseModel):
    status: Literal["answered", "insufficient_data", "model_unavailable", "trace_unavailable"]
    reason: str | None = None
    clarification: str | None = None
    run_id: UUID | None = None
    claims: list[Claim] = Field(default_factory=list)
    evidence: list[MetricResult] = Field(default_factory=list)
    usage: list[dict[str, int | str | None]] = Field(default_factory=list)
