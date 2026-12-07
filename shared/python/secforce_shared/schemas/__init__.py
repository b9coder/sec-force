"""Request schemas (responses are plain dicts produced by *_to_dict helpers)."""
from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, EmailStr, Field, field_validator


class AttributeIn(BaseModel):
    name: str
    column_name: str | None = None
    data_type: str = "string"
    description: str = ""
    synonyms: list[str] = []
    is_important: bool = False


class EntityIn(BaseModel):
    key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{1,60}$")
    name: str = Field(min_length=2, max_length=200)
    domain: str
    secondary_domains: list[str] = []
    description: str = ""
    business_definition: str = ""
    synonyms: list[str] = []
    provider: str = "postgres"
    source_table: str
    primary_key: str
    display_attribute: str | None = None
    attributes: list[AttributeIn] | None = None
    # governance metadata; None keeps the current value (older clients do not send these)
    sensitivity: Literal["public", "internal", "confidential", "restricted"] | None = None
    source_systems: list[str] | None = None
    data_quality: dict[str, Any] | None = None
    owner: str | None = None


class ImplementationIn(BaseModel):
    provider: str = "postgres"
    query_template: str = Field(min_length=10)
    source_key: str
    target_key: str
    join_keys: list[dict[str, str]] = []


class RelationshipIn(BaseModel):
    name: str = Field(pattern=r"^[A-Z][A-Z0-9_]{1,60}$")
    source_entity: str
    target_entity: str
    description: str = ""
    cardinality: Literal["one-to-one", "one-to-many", "many-to-one", "many-to-many"] = "one-to-many"
    domain: str
    active: bool = True
    implementation: ImplementationIn | None = None
    business_meaning: str | None = None
    directionality: Literal["directed", "bidirectional"] | None = None
    retrieval_strategy: Literal["sql_join", "resolver", "query_template", "api"] | None = None
    validation_rules: list[str] | None = None


class RelationshipExecuteIn(BaseModel):
    source_ids: list[str] | None = None
    limit: int = Field(default=100, ge=1, le=1000)


class SQLIn(BaseModel):
    sql: str
    limit: int = Field(default=200, ge=1, le=1000)


class CapabilityIn(BaseModel):
    id: str | None = Field(default=None, pattern=r"^[A-Z]{2,5}-\d{3}$")
    name: str
    domain: str
    description: str = ""
    business_objective: str = ""
    required_entities: list[str] = []
    required_relationships: list[str] = []
    required_attributes: list[str] = []
    methodology: str = ""
    time_windows: list[int] = []
    dimensions: list[str] = []
    detection_criteria: str = ""
    playbook_key: str | None = None
    parameters: dict[str, Any] = {}
    expected_output: dict[str, Any] = {}
    recommended_actions: list[str] = []
    keywords: list[str] = []
    example_questions: list[str] = []
    priority: int = Field(default=50, ge=0, le=100)
    status: Literal["draft", "active", "inactive"] = "draft"
    change_note: str = ""
    # Agent Intelligence fields (None keeps the current value)
    category: Literal["retrieval", "descriptive", "comparative", "diagnostic", "discovery"] | None = None
    required_metrics: list[str] | None = None
    python_requirements: dict[str, Any] | None = None
    evidence_requirements: list[str] | None = None
    validation_criteria: list[str] | None = None
    follow_ups: list[str] | None = None
    output_schema: str | None = None
    owner: str | None = None
    analytics_type: Literal["descriptive", "diagnostic", "predictive", "prescriptive"] | None = None
    analytics_perspectives: list[Literal["descriptive", "diagnostic", "predictive", "prescriptive"]] | None = None
    business_questions: list[str] | None = None
    history_requirements: dict[str, Any] | None = None
    limitations: list[str] | None = None
    confidence_requirements: list[str] | None = None


class CapabilityTestIn(BaseModel):
    lookback_days: int | None = Field(default=None, ge=1, le=1000)
    parameters: dict[str, Any] = {}


class PlaybookIn(BaseModel):
    key: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9_]{2,80}$")
    name: str
    domain: str = "shared"
    description: str = ""
    instructions: str = ""
    steps: list[dict[str, Any]] = []
    parameters: dict[str, Any] = {}
    is_template: bool = False


class ConversationIn(BaseModel):
    title: str | None = None
    domain_hint: str | None = None


class ChatIn(BaseModel):
    content: str = Field(min_length=1, max_length=4000)
    domain: str | None = None
    fresh: bool = False  # ignore the previous answer's focus / working set
    signal_id: str | None = None  # "Investigate further" on a signal: the follow-up is about this signal


class DiscoveryIn(BaseModel):
    domain: str = "vulnerability"
    lookback_days: int | None = Field(default=None, ge=7, le=730)
    prompt: str | None = None
    conversation_id: str | None = None


class ApprovalIn(BaseModel):
    approved: bool
    plan_id: str | None = None  # approve a revised plan instead of the original
    note: str | None = None


class FeedbackIn(BaseModel):
    rating: Literal["useful", "not_useful", "incorrect", "needs_investigation"]
    comment: str = ""


class JobIn(BaseModel):
    name: str = Field(min_length=3, max_length=200)
    description: str = ""
    domain: str
    capability_ids: list[str] = []
    scope: dict[str, Any] = {}
    lookback_days: int = Field(default=90, ge=1, le=730)
    frequency: Literal["once", "hourly", "daily", "weekly", "monthly"] = "weekly"
    schedule: dict[str, Any] = {}
    timezone: str = "UTC"
    recipients: list[EmailStr] = []
    output_format: str = "executive"
    enabled: bool = True

    @field_validator("timezone")
    @classmethod
    def tz_valid(cls, v: str) -> str:
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(v)
        except (KeyError, ValueError):  # ZoneInfoNotFoundError subclasses KeyError
            raise ValueError(f"Unknown time zone '{v}'") from None
        return v


class TestEmailIn(BaseModel):
    recipients: list[EmailStr]


class SettingsIn(BaseModel):
    values: dict[str, Any]
