from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel


class ApiModel(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, from_attributes=True
    )


class ApprovalRequestCreate(ApiModel):
    source_type: Literal["publication", "scenario", "edit", "external"]
    source_id: str = Field(min_length=1, max_length=255)
    title: str = Field(min_length=1, max_length=500)
    description: str | None = Field(default=None, max_length=5000)
    reviewer_user_ids: list[str] = Field(min_length=1, max_length=50)


class ApproveBody(ApiModel):
    comment: str | None = Field(default=None, max_length=2000)


class RejectBody(ApiModel):
    reason: str = Field(min_length=1, max_length=2000)


class CancelBody(ApiModel):
    reason: str = Field(min_length=1, max_length=2000)


class ApprovalRequestOut(ApiModel):
    id: str
    workspace_id: str
    source_type: str
    source_id: str
    title: str
    description: str | None
    reviewer_user_ids: list[str]
    status: str
    created_by: str
    decided_by: str | None
    decision_comment: str | None
    decision_reason: str | None
    created_at: datetime
    updated_at: datetime


class ApprovalRequestListOut(ApiModel):
    items: list[ApprovalRequestOut]
    total: int
    limit: int
    offset: int
