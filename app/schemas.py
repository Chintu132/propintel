"""Small shared types. Evidence ids look like ev-<24 hex characters>."""
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


EvidenceId = Annotated[str, Field(pattern=r"^ev-[0-9a-f]{24}$")]


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    question: Annotated[str, Field(min_length=1, max_length=400)]


class EvidenceReference(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)

    evidence_id: EvidenceId
    field: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{0,39}$")]


class Ticket(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    text: Annotated[str, Field(min_length=1, max_length=2000)]


class NewProposal(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    action: Annotated[str, Field(min_length=1, max_length=40)]
    property_id: Annotated[str, Field(min_length=1, max_length=60)]
    month: Annotated[str, Field(pattern=r"^\d{4}-\d{2}$")]


class Decision(BaseModel):
    model_config = ConfigDict(extra="forbid")

    decision: Literal["approved", "rejected"]
