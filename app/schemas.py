from pydantic import BaseModel, ConfigDict, Field


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class Grade(StrictModel):
    relevant_ids: list[str] = Field(max_length=12)
    sufficient: bool
    missing: str = Field(max_length=120)
    reason: str = Field(max_length=120)


class Rewrite(StrictModel):
    query: str = Field(min_length=1, max_length=160)


class Evidence(StrictModel):
    chunk_id: str
    quote: str = Field(min_length=8)


class Selections(StrictModel):
    evidence: list[Evidence] = Field(min_length=1, max_length=4)


class TopicMatch(StrictModel):
    matched_ids: list[str] = Field(max_length=3)
    reason: str = Field(max_length=120)


class Claim(StrictModel):
    claim: str = Field(min_length=1)
    evidence: list[Evidence] = Field(min_length=1)


class Draft(StrictModel):
    claims: list[Claim] = Field(min_length=1, max_length=6)


class Support(StrictModel):
    supported: bool
    reason: str = Field(max_length=160)
