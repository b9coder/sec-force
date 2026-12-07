"""SQLAlchemy models for application metadata (schema `public`)."""
from datetime import date, datetime, timezone
import uuid

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from secforce_shared.core.db import Base


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------- Domains
class Domain(Base, TimestampMixin):
    __tablename__ = "domains"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    color: Mapped[str] = mapped_column(String(32), default="#2563eb")
    icon: Mapped[str] = mapped_column(String(64), default="shield")
    keywords: Mapped[list] = mapped_column(JSONB, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, default=0)


class DataTable(Base, TimestampMixin):
    """Registry of physical datasets the analytical layer may read (SQL allowlist source)."""

    __tablename__ = "data_tables"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    provider: Mapped[str] = mapped_column(String(64), default="postgres")
    table_name: Mapped[str] = mapped_column(String(200), unique=True)  # schema-qualified
    domain: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kind: Mapped[str] = mapped_column(String(20), default="entity")  # entity | link | history | meta
    description: Mapped[str] = mapped_column(Text, default="")
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


# --------------------------------------------------------------------------- Ontology
class OntologyEntity(Base, TimestampMixin):
    __tablename__ = "ontology_entities"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(100), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(200))
    domain: Mapped[str] = mapped_column(ForeignKey("domains.key"))
    secondary_domains: Mapped[list] = mapped_column(JSONB, default=list)
    description: Mapped[str] = mapped_column(Text, default="")
    business_definition: Mapped[str] = mapped_column(Text, default="")
    synonyms: Mapped[list] = mapped_column(JSONB, default=list)
    provider: Mapped[str] = mapped_column(String(64), default="postgres")
    source_table: Mapped[str] = mapped_column(String(200))
    primary_key: Mapped[str] = mapped_column(String(100))
    display_attribute: Mapped[str | None] = mapped_column(String(100), nullable=True)
    is_custom: Mapped[bool] = mapped_column(Boolean, default=False)
    # Agent Intelligence Studio: semantic governance (independent of the physical source)
    sensitivity: Mapped[str] = mapped_column(String(30), default="internal")  # public | internal | confidential | restricted
    source_systems: Mapped[list] = mapped_column(JSONB, default=list)  # e.g. ["Qualys", "ServiceNow CMDB"]
    data_quality: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"required_attributes": [...], "min_completeness": 0.9, "freshness_hours": 24}
    owner: Mapped[str] = mapped_column(String(200), default="")

    attributes: Mapped[list["OntologyAttribute"]] = relationship(
        back_populates="entity", cascade="all, delete-orphan", order_by="OntologyAttribute.position"
    )


class OntologyAttribute(Base):
    __tablename__ = "ontology_attributes"
    __table_args__ = (UniqueConstraint("entity_id", "name"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_id: Mapped[int] = mapped_column(ForeignKey("ontology_entities.id", ondelete="CASCADE"))
    name: Mapped[str] = mapped_column(String(100))
    column_name: Mapped[str] = mapped_column(String(100))
    data_type: Mapped[str] = mapped_column(String(50), default="string")
    description: Mapped[str] = mapped_column(Text, default="")
    synonyms: Mapped[list] = mapped_column(JSONB, default=list)
    is_important: Mapped[bool] = mapped_column(Boolean, default=False)
    is_primary_key: Mapped[bool] = mapped_column(Boolean, default=False)
    position: Mapped[int] = mapped_column(Integer, default=0)

    entity: Mapped[OntologyEntity] = relationship(back_populates="attributes")


class OntologyRelationship(Base, TimestampMixin):
    __tablename__ = "ontology_relationships"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(200), unique=True, index=True)
    name: Mapped[str] = mapped_column(String(100))
    source_entity: Mapped[str] = mapped_column(ForeignKey("ontology_entities.key", ondelete="CASCADE"))
    target_entity: Mapped[str] = mapped_column(ForeignKey("ontology_entities.key", ondelete="CASCADE"))
    description: Mapped[str] = mapped_column(Text, default="")
    cardinality: Mapped[str] = mapped_column(String(20), default="one-to-many")
    domain: Mapped[str] = mapped_column(ForeignKey("domains.key"))
    active: Mapped[bool] = mapped_column(Boolean, default=True)
    is_custom: Mapped[bool] = mapped_column(Boolean, default=False)
    # Agent Intelligence Studio: semantic definition, independent of the SQL implementation
    business_meaning: Mapped[str] = mapped_column(Text, default="")
    directionality: Mapped[str] = mapped_column(String(20), default="directed")  # directed | bidirectional
    retrieval_strategy: Mapped[str] = mapped_column(String(30), default="sql_join")  # sql_join | resolver | query_template | api
    validation_rules: Mapped[list] = mapped_column(JSONB, default=list)  # ["every vulnerability has exactly one application", ...]

    implementations: Mapped[list["RelationshipImplementation"]] = relationship(
        back_populates="relationship", cascade="all, delete-orphan", order_by="RelationshipImplementation.version.desc()"
    )


class RelationshipImplementation(Base, TimestampMixin):
    """Physical retrieval implementation of a semantic relationship.

    Stored separately so the semantic definition stays independent of SQL / provider.
    """

    __tablename__ = "relationship_implementations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    relationship_id: Mapped[int] = mapped_column(ForeignKey("ontology_relationships.id", ondelete="CASCADE"))
    provider: Mapped[str] = mapped_column(String(64), default="postgres")
    implementation_type: Mapped[str] = mapped_column(String(32), default="sql")
    query_template: Mapped[str] = mapped_column(Text)
    source_key: Mapped[str] = mapped_column(String(100))  # output column holding the source entity id
    target_key: Mapped[str] = mapped_column(String(100))  # output column holding the target entity id
    join_keys: Mapped[list] = mapped_column(JSONB, default=list)  # [{"source": "a.application_id", "target": "v.application_id"}]
    version: Mapped[int] = mapped_column(Integer, default=1)
    active: Mapped[bool] = mapped_column(Boolean, default=True)

    relationship: Mapped[OntologyRelationship] = relationship(back_populates="implementations")


# --------------------------------------------------------------------------- Catalog & playbooks
class Capability(Base, TimestampMixin):
    __tablename__ = "capabilities"
    id: Mapped[str] = mapped_column(String(32), primary_key=True)  # e.g. VM-001
    name: Mapped[str] = mapped_column(String(200))
    domain: Mapped[str] = mapped_column(ForeignKey("domains.key"))
    description: Mapped[str] = mapped_column(Text, default="")
    business_objective: Mapped[str] = mapped_column(Text, default="")
    required_entities: Mapped[list] = mapped_column(JSONB, default=list)
    required_relationships: Mapped[list] = mapped_column(JSONB, default=list)
    required_attributes: Mapped[list] = mapped_column(JSONB, default=list)
    methodology: Mapped[str] = mapped_column(Text, default="")
    time_windows: Mapped[list] = mapped_column(JSONB, default=list)
    dimensions: Mapped[list] = mapped_column(JSONB, default=list)
    detection_criteria: Mapped[str] = mapped_column(Text, default="")
    playbook_key: Mapped[str | None] = mapped_column(String(100), nullable=True)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict)  # query + signal config consumed by playbooks
    expected_output: Mapped[dict] = mapped_column(JSONB, default=dict)
    recommended_actions: Mapped[list] = mapped_column(JSONB, default=list)
    keywords: Mapped[list] = mapped_column(JSONB, default=list)
    example_questions: Mapped[list] = mapped_column(JSONB, default=list)
    priority: Mapped[int] = mapped_column(Integer, default=50)  # business priority 0-100 for discovery ranking
    status: Mapped[str] = mapped_column(String(20), default="active")  # draft | active | inactive
    version: Mapped[int] = mapped_column(Integer, default=1)
    last_test_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    last_test_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_test_summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    # Agent Intelligence Studio governance + planning metadata
    category: Mapped[str] = mapped_column(String(30), default="descriptive")  # retrieval | descriptive | comparative | diagnostic | discovery
    required_metrics: Mapped[list] = mapped_column(JSONB, default=list)  # metric registry keys
    python_requirements: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"needed": bool, "libraries": [...], "purpose": ""}
    evidence_requirements: Mapped[list] = mapped_column(JSONB, default=list)
    validation_criteria: Mapped[list] = mapped_column(JSONB, default=list)
    follow_ups: Mapped[list] = mapped_column(JSONB, default=list)  # capability ids worth running next
    output_schema: Mapped[str | None] = mapped_column(String(100), nullable=True)  # output schema registry key
    owner: Mapped[str] = mapped_column(String(200), default="")
    approval_status: Mapped[str] = mapped_column(String(20), default="published")  # draft | in_review | approved | published
    # Analytical perspective: what the capability answers (what happened / why / what is likely / what to do)
    analytics_type: Mapped[str] = mapped_column(String(20), default="descriptive")  # descriptive | diagnostic | predictive | prescriptive
    analytics_perspectives: Mapped[list] = mapped_column(JSONB, default=list)  # every perspective it supports, primary first
    business_questions: Mapped[list] = mapped_column(JSONB, default=list)
    history_requirements: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"min_history_days", "granularity", "windows", "note"}
    limitations: Mapped[list] = mapped_column(JSONB, default=list)
    confidence_requirements: Mapped[list] = mapped_column(JSONB, default=list)


ANALYTICS_TYPES = ("descriptive", "diagnostic", "predictive", "prescriptive")


class CapabilityVersion(Base):
    __tablename__ = "capability_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    capability_id: Mapped[str] = mapped_column(ForeignKey("capabilities.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSONB)
    change_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class Playbook(Base, TimestampMixin):
    __tablename__ = "playbooks"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    name: Mapped[str] = mapped_column(String(200))
    domain: Mapped[str] = mapped_column(String(64))  # domain key or "shared"
    description: Mapped[str] = mapped_column(Text, default="")
    instructions: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[list] = mapped_column(JSONB, default=list)
    parameters: Mapped[dict] = mapped_column(JSONB, default=dict)  # default execution parameters
    version: Mapped[int] = mapped_column(Integer, default=1)
    is_template: Mapped[bool] = mapped_column(Boolean, default=False)
    owner: Mapped[str] = mapped_column(String(200), default="")
    status: Mapped[str] = mapped_column(String(20), default="published")  # draft | published | inactive


class PlaybookVersion(Base):
    __tablename__ = "playbook_versions"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    playbook_key: Mapped[str] = mapped_column(ForeignKey("playbooks.key", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSONB)
    change_note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- Investigations
class Investigation(Base):
    __tablename__ = "investigations"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("inv"))
    mode: Mapped[str] = mapped_column(String(20))  # interactive | discovery | scheduled | test
    question: Mapped[str] = mapped_column(Text, default="")
    initiated_by: Mapped[str] = mapped_column(String(200), default="user")
    conversation_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    domains: Mapped[list] = mapped_column(JSONB, default=list)
    capabilities: Mapped[list] = mapped_column(JSONB, default=list)
    entities: Mapped[list] = mapped_column(JSONB, default=list)
    relationships: Mapped[list] = mapped_column(JSONB, default=list)
    queries: Mapped[list] = mapped_column(JSONB, default=list)
    plan: Mapped[dict] = mapped_column(JSONB, default=dict)
    summary: Mapped[str] = mapped_column(Text, default="")
    errors: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(30), default="running")
    llm_provider: Mapped[str] = mapped_column(String(40), default="mock")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # one ordered record of the plan, its execution and its output (agents/trail.py), built when the run finishes
    trail: Mapped[dict | None] = mapped_column(JSONB, nullable=True, deferred=True)
    # a drill-down run (mode "drilldown") belongs to a signal's investigation branch and to the analysis it started from
    branch_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    parent_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)

    steps: Mapped[list["InvestigationStep"]] = relationship(
        cascade="all, delete-orphan", order_by="InvestigationStep.seq"
    )


class InvestigationStep(Base):
    __tablename__ = "investigation_steps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    node: Mapped[str] = mapped_column(String(100))
    title: Mapped[str] = mapped_column(String(200))
    summary: Mapped[str] = mapped_column(Text, default="")
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="ok")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)


class Insight(Base):
    __tablename__ = "insights"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("ins"))
    investigation_id: Mapped[str] = mapped_column(ForeignKey("investigations.id", ondelete="CASCADE"), index=True)
    capability_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    domain: Mapped[str] = mapped_column(String(64), index=True)
    title: Mapped[str] = mapped_column(Text)
    summary: Mapped[str] = mapped_column(Text, default="")
    severity: Mapped[str] = mapped_column(String(20))
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    classification: Mapped[str] = mapped_column(String(20), default="potential")  # confirmed | potential | hypothesis
    priority_score: Mapped[float] = mapped_column(Float, default=0.0)
    trend_direction: Mapped[str | None] = mapped_column(String(20), nullable=True)
    payload: Mapped[dict] = mapped_column(JSONB, default=dict)  # full card: metrics, trend, evidence, sql, ...
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    # signals found while investigating another signal: the parent, the branch and the original analysis
    parent_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    branch_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    root_investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)


class SignalEvidence(Base):
    """A signal's evidence package: enough to explain, reproduce and extend the finding without copying raw datasets."""
    __tablename__ = "signal_evidence"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("evp"))
    signal_id: Mapped[str] = mapped_column(ForeignKey("insights.id", ondelete="CASCADE"), unique=True, index=True)
    investigation_id: Mapped[str] = mapped_column(String(40), index=True)
    domain: Mapped[str] = mapped_column(String(64), default="")
    entity_key: Mapped[str] = mapped_column(String(120), default="")  # application | server | vulnerability.component | ...
    entities: Mapped[list] = mapped_column(JSONB, default=list)  # [{id, name, type, metrics}]
    record_ref: Mapped[dict] = mapped_column(JSONB, default=dict)  # how to fetch the supporting records again
    metrics: Mapped[list] = mapped_column(JSONB, default=list)  # observed values with baselines
    time_window: Mapped[dict] = mapped_column(JSONB, default=dict)
    filters: Mapped[dict] = mapped_column(JSONB, default=dict)
    detection: Mapped[dict] = mapped_column(JSONB, default=dict)  # criteria, thresholds, capability, playbook, methodology
    queries: Mapped[list] = mapped_column(JSONB, default=list)  # references: purpose, sql, params, tables, rows
    provenance: Mapped[dict] = mapped_column(JSONB, default=dict)  # data sources, as_of, row counts, how discovered
    versions: Mapped[dict] = mapped_column(JSONB, default=dict)  # capability, playbook, metrics, security context, ontology
    statements: Mapped[dict] = mapped_column(JSONB, default=dict)  # {facts, interpretations, hypotheses}
    sample: Mapped[dict] = mapped_column(JSONB, default=dict)  # capped evidence rows (the full set is re-fetched on demand)
    completeness: Mapped[float] = mapped_column(Float, default=1.0)
    confidence: Mapped[float] = mapped_column(Float, default=0.5)
    fingerprint: Mapped[str] = mapped_column(String(64), default="")
    revalidation: Mapped[dict] = mapped_column(JSONB, default=dict)  # last check: status, at, changes
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InvestigationBranch(Base, TimestampMixin):
    """One signal's line of investigation inside a conversation; runs on other signals never touch it."""
    __tablename__ = "investigation_branches"
    __table_args__ = (UniqueConstraint("conversation_id", "signal_id", name="uq_branch_conversation_signal"),)
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("br"))
    conversation_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    signal_id: Mapped[str] = mapped_column(ForeignKey("insights.id", ondelete="CASCADE"), index=True)
    root_investigation_id: Mapped[str] = mapped_column(String(40), index=True)
    title: Mapped[str] = mapped_column(Text, default="")
    entity_key: Mapped[str] = mapped_column(String(120), default="")
    entity_ids: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(20), default="open")
    turns: Mapped[int] = mapped_column(Integer, default=0)
    last_question: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(200), default="user")


class SignalLink(Base):
    """How two signals relate: child_of (found while investigating the parent), overlaps or associated_with (never causal)."""
    __tablename__ = "signal_links"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    from_signal_id: Mapped[str] = mapped_column(ForeignKey("insights.id", ondelete="CASCADE"), index=True)
    to_signal_id: Mapped[str] = mapped_column(ForeignKey("insights.id", ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(30))
    basis: Mapped[dict] = mapped_column(JSONB, default=dict)
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class InsightFeedback(Base):
    __tablename__ = "insight_feedback"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    insight_id: Mapped[str] = mapped_column(ForeignKey("insights.id", ondelete="CASCADE"), index=True)
    rating: Mapped[str] = mapped_column(String(30))  # useful | not_useful | incorrect | needs_investigation
    comment: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(200), default="user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- Chat
class Conversation(Base, TimestampMixin):
    __tablename__ = "conversations"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("conv"))
    title: Mapped[str] = mapped_column(String(300), default="New conversation")
    domain_hint: Mapped[str | None] = mapped_column(String(64), nullable=True)

    messages: Mapped[list["Message"]] = relationship(cascade="all, delete-orphan", order_by="Message.created_at")


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("msg"))
    conversation_id: Mapped[str] = mapped_column(ForeignKey("conversations.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)  # insights, tables, charts, follow-ups, plan
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


# --------------------------------------------------------------------------- Scheduling
class ScheduledJob(Base, TimestampMixin):
    __tablename__ = "scheduled_jobs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    domain: Mapped[str] = mapped_column(String(64))
    capability_ids: Mapped[list] = mapped_column(JSONB, default=list)  # empty = autonomous discovery
    scope: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"entity_type": "application", "entity_ids": []}
    lookback_days: Mapped[int] = mapped_column(Integer, default=90)
    frequency: Mapped[str] = mapped_column(String(20), default="weekly")  # once|hourly|daily|weekly|monthly
    schedule: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"time": "08:00", "day_of_week": "mon", "day_of_month": 1, "run_at": iso, "minute": 0}
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    recipients: Mapped[list] = mapped_column(JSONB, default=list)
    output_format: Mapped[str] = mapped_column(String(40), default="executive")  # executive | detailed
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_status: Mapped[str | None] = mapped_column(String(20), nullable=True)
    created_by: Mapped[str] = mapped_column(String(200), default="user")


class JobRun(Base):
    __tablename__ = "job_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(ForeignKey("scheduled_jobs.id", ondelete="CASCADE"), index=True)
    trigger: Mapped[str] = mapped_column(String(20), default="schedule")  # schedule | manual | retry
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued|running|succeeded|failed
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    email_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    signals_found: Mapped[int] = mapped_column(Integer, default=0)
    logs: Mapped[list] = mapped_column(JSONB, default=list)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    retry_of: Mapped[int | None] = mapped_column(Integer, nullable=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


# --------------------------------------------------------------------------- External data sources
class ExternalDataSource(Base, TimestampMixin):
    """An external intelligence feed the platform ingests (CISA KEV, FIRST EPSS, ...): its configuration and sync state.
    Ingested records live in `secdata.threat_intel_*`, where analytical agents read them through the governed allowlist."""

    __tablename__ = "external_data_sources"
    key: Mapped[str] = mapped_column(String(64), primary_key=True)  # cisa_kev | first_epss
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(String(200), default="")
    url: Mapped[str] = mapped_column(String(500), default="")  # the official endpoint read by the sync
    homepage: Mapped[str] = mapped_column(String(500), default="")
    data_elements: Mapped[list] = mapped_column(JSONB, default=list)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    interval_hours: Mapped[int] = mapped_column(Integer, default=24)
    run_at: Mapped[str | None] = mapped_column(String(5), nullable=True)  # "HH:MM" UTC anchor of the schedule
    stale_after_hours: Mapped[int] = mapped_column(Integer, default=48)
    full_sync_every_days: Mapped[int] = mapped_column(Integer, default=7)  # periodic reconciliation against the full dataset
    settings: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | syncing | failed | disabled
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_attempt_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_full_sync_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_counts: Mapped[dict] = mapped_column(JSONB, default=dict)  # retrieved, inserted, updated, unchanged
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_version: Mapped[str | None] = mapped_column(String(100), nullable=True)  # KEV catalogVersion, EPSS score date
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    updated_by: Mapped[str] = mapped_column(String(200), default="system")


class ExternalSourceRun(Base):
    """One synchronization of an external source, scheduled or manual."""

    __tablename__ = "external_source_runs"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_key: Mapped[str] = mapped_column(ForeignKey("external_data_sources.key", ondelete="CASCADE"), index=True)
    trigger: Mapped[str] = mapped_column(String(20), default="scheduled")  # scheduled | manual | bootstrap | snapshot
    mode: Mapped[str] = mapped_column(String(20), default="incremental")  # incremental | full | snapshot
    status: Mapped[str] = mapped_column(String(20), default="queued")  # queued | running | succeeded | failed | skipped
    triggered_by: Mapped[str] = mapped_column(String(200), default="scheduler")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retrieved: Mapped[int] = mapped_column(Integer, default=0)
    inserted: Mapped[int] = mapped_column(Integer, default=0)
    updated: Mapped[int] = mapped_column(Integer, default=0)
    unchanged: Mapped[int] = mapped_column(Integer, default=0)
    removed: Mapped[int] = mapped_column(Integer, default=0)
    attempts: Mapped[int] = mapped_column(Integer, default=0)  # HTTP requests retried
    source_version: Mapped[str | None] = mapped_column(String(100), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    logs: Mapped[list] = mapped_column(JSONB, default=list)  # [{at, message}] progress and retries


# --------------------------------------------------------------------------- Email
class EmailMessage(Base):
    __tablename__ = "email_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    run_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    subject: Mapped[str] = mapped_column(String(500))
    recipients: Mapped[list] = mapped_column(JSONB, default=list)
    html_body: Mapped[str] = mapped_column(Text)
    text_body: Mapped[str] = mapped_column(Text, default="")
    mode: Mapped[str] = mapped_column(String(20), default="dev")
    status: Mapped[str] = mapped_column(String(20), default="logged")  # logged | sent | failed
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    is_test: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# --------------------------------------------------------------------------- Settings
class AppSetting(Base):
    __tablename__ = "app_settings"
    key: Mapped[str] = mapped_column(String(100), primary_key=True)
    value: Mapped[dict] = mapped_column(JSONB)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------- Agent Intelligence Studio
class StudioArtifact(Base, TimestampMixin):
    """One version of an SME-managed registry item (glossary term, metric, query template, data source,
    policy, output schema, evaluation case, or a governed revision of a capability / playbook).

    Each (kind, key) has a linear version history. At most one version is `published`; agents read only
    published versions. Drafts never change agent behaviour until they are validated, approved and published.
    """

    __tablename__ = "studio_artifacts"
    __table_args__ = (UniqueConstraint("kind", "key", "version"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)
    key: Mapped[str] = mapped_column(String(150), index=True)
    version: Mapped[int] = mapped_column(Integer, default=1)
    name: Mapped[str] = mapped_column(String(300))
    domain: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    spec: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft | in_review | approved | published | superseded | inactive | retired | rejected
    owner: Mapped[str] = mapped_column(String(200), default="")
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    change_note: Mapped[str] = mapped_column(Text, default="")
    validation: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"ok": bool, "errors": [], "warnings": [], "at": iso}
    last_test: Mapped[dict] = mapped_column(JSONB, default=dict)
    approved_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # validity window: a published version outside it is not used by agents (security context, policies)
    effective_from: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_to: Mapped[date | None] = mapped_column(Date, nullable=True)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    retired_by: Mapped[str | None] = mapped_column(String(200), nullable=True)


class StudioAudit(Base):
    """Append-only governance and execution audit trail."""

    __tablename__ = "studio_audit"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)
    actor: Mapped[str] = mapped_column(String(200), default="system")
    role: Mapped[str] = mapped_column(String(50), default="system")
    action: Mapped[str] = mapped_column(String(60), index=True)  # create | update | validate | test | submit | approve | publish | deactivate | policy_block | execute ...
    kind: Mapped[str] = mapped_column(String(40), index=True)
    key: Mapped[str] = mapped_column(String(150), index=True)
    version: Mapped[int | None] = mapped_column(Integer, nullable=True)
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)


class AnalysisPlan(Base, TimestampMixin):
    """A persisted, structured analysis plan (Layer 6). Revisions link to their parent."""

    __tablename__ = "analysis_plans"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("plan"))
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    parent_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, default=1)
    question: Mapped[str] = mapped_column(Text, default="")
    category: Mapped[str] = mapped_column(String(30))  # retrieval | descriptive | diagnostic | discovery | unsupported
    complexity: Mapped[str] = mapped_column(String(20), default="low")
    status: Mapped[str] = mapped_column(String(30), default="draft", index=True)  # draft | awaiting_approval | approved | running | completed | failed | cancelled
    objective: Mapped[str] = mapped_column(Text, default="")
    spec: Mapped[dict] = mapped_column(JSONB, default=dict)  # scope, terms, entities, relationships, metrics, capabilities, playbooks, expected outputs, validation
    versions: Mapped[dict] = mapped_column(JSONB, default=dict)  # exact versions of capabilities / playbooks / metrics / queries / policies / ontology used
    policy: Mapped[dict] = mapped_column(JSONB, default=dict)  # effective policy and decisions
    requires_approval: Mapped[bool] = mapped_column(Boolean, default=False)
    approved_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    history: Mapped[list] = mapped_column(JSONB, default=list)  # lifecycle transitions [{at, from, to, actor, note}]
    lineage: Mapped[dict] = mapped_column(JSONB, default=dict)  # evidence lineage: finding -> steps -> queries -> sources

    steps: Mapped[list["PlanStep"]] = relationship(cascade="all, delete-orphan", order_by="PlanStep.seq")


class PlanStep(Base):
    __tablename__ = "plan_steps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[str] = mapped_column(ForeignKey("analysis_plans.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    step_id: Mapped[str] = mapped_column(String(100))
    kind: Mapped[str] = mapped_column(String(30))  # query | metric | capability | relationship | python | llm | validate
    title: Mapped[str] = mapped_column(String(300))
    ref: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"kind": "metric", "key": "...", "version": n, "params": {...}}
    depends_on: Mapped[list] = mapped_column(JSONB, default=list)
    condition: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="pending")  # pending | running | completed | failed | skipped | cancelled
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    output: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    duration_ms: Mapped[int | None] = mapped_column(Integer, nullable=True)


class SandboxExecution(Base):
    """Audit record of every secure Python execution."""

    __tablename__ = "sandbox_executions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("py"))
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    plan_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    purpose: Mapped[str] = mapped_column(Text, default="")
    code_origin: Mapped[str] = mapped_column(String(30), default="registered")  # registered | llm_generated | sme_test
    code: Mapped[str] = mapped_column(Text)
    code_sha256: Mapped[str] = mapped_column(String(64))
    backend: Mapped[str] = mapped_column(String(20), default="subprocess")
    limits: Mapped[dict] = mapped_column(JSONB, default=dict)
    input_summary: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20))  # ok | rejected | error | timeout
    result: Mapped[dict] = mapped_column(JSONB, default=dict)
    stdout: Mapped[str] = mapped_column(Text, default="")
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    duration_ms: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class CapabilityGap(Base, TimestampMixin):
    """A question the agent could not answer with registered knowledge: a candidate for SME review."""

    __tablename__ = "capability_gaps"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    question: Mapped[str] = mapped_column(Text)
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    category: Mapped[str] = mapped_column(String(30), default="unsupported")
    missing: Mapped[dict] = mapped_column(JSONB, default=dict)  # {"terms": [...], "metrics": [...], "entities": [...], "reason": ""}
    resolution: Mapped[str] = mapped_column(String(30), default="explained_limitation")  # explained_limitation | general_purpose_path
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | accepted | rejected | resolved
    review_note: Mapped[str] = mapped_column(Text, default="")
    occurrences: Mapped[int] = mapped_column(Integer, default=1)


class AgentObservation(Base):
    """Evaluation and feedback observations about agent behaviour, reviewed by SMEs (never auto-applied)."""

    __tablename__ = "agent_observations"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String(40), index=True)  # wrong_capability | missed_relationship | incorrect_metric | bad_plan | invalid_python | unsupported_explanation | human_feedback
    source: Mapped[str] = mapped_column(String(30), default="evaluation")  # evaluation | human | validator
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    eval_run_id: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    target_kind: Mapped[str | None] = mapped_column(String(40), nullable=True)
    target_key: Mapped[str | None] = mapped_column(String(150), nullable=True)
    details: Mapped[dict] = mapped_column(JSONB, default=dict)
    status: Mapped[str] = mapped_column(String(20), default="open")  # open | reviewed | actioned | dismissed
    review_note: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class EvalRun(Base):
    __tablename__ = "eval_runs"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("eval"))
    label: Mapped[str] = mapped_column(String(300), default="")
    case_keys: Mapped[list] = mapped_column(JSONB, default=list)
    status: Mapped[str] = mapped_column(String(20), default="running")
    summary: Mapped[dict] = mapped_column(JSONB, default=dict)  # pass rate, latency, queries, versions snapshot
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    results: Mapped[list["EvalResult"]] = relationship(cascade="all, delete-orphan", order_by="EvalResult.id")


class EvalResult(Base):
    __tablename__ = "eval_results"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[str] = mapped_column(ForeignKey("eval_runs.id", ondelete="CASCADE"), index=True)
    case_key: Mapped[str] = mapped_column(String(150))
    case_version: Mapped[int] = mapped_column(Integer, default=1)
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    passed: Mapped[bool] = mapped_column(Boolean, default=False)
    checks: Mapped[list] = mapped_column(JSONB, default=list)  # [{"check": "...", "passed": bool, "expected": .., "actual": ..}]
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    query_count: Mapped[int] = mapped_column(Integer, default=0)
    llm_calls: Mapped[int] = mapped_column(Integer, default=0)
    versions: Mapped[dict] = mapped_column(JSONB, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


# --------------------------------------------------------------------------- Prompt Library
class Prompt(Base, TimestampMixin):
    """A reusable, governed starting instruction for the agent (shown on the new-conversation landing page).

    A prompt is only an entry point: executing it sends its (variable-resolved) text through the normal chat workflow,
    where the agent still interprets, plans and applies policy. It references capabilities and domains but never
    replaces them. Lifecycle: draft -> published -> archived. Each content change bumps `version` and is snapshotted in
    prompt_versions, so usage records keep pointing at the exact wording that ran.
    """

    __tablename__ = "prompts"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("prm"))
    key: Mapped[str] = mapped_column(String(120), unique=True, index=True)  # stable slug (seed identity)
    title: Mapped[str] = mapped_column(String(200))
    text: Mapped[str] = mapped_column(Text)
    description: Mapped[str] = mapped_column(Text, default="")
    domain: Mapped[str] = mapped_column(String(64), default="cross_domain", index=True)  # a domains.key or "cross_domain"
    category: Mapped[str] = mapped_column(String(80), default="General", index=True)
    tags: Mapped[list] = mapped_column(JSONB, default=list)
    icon: Mapped[str | None] = mapped_column(String(40), nullable=True)
    # publication and visibility
    status: Mapped[str] = mapped_column(String(20), default="draft", index=True)  # draft | published | archived
    visibility: Mapped[str] = mapped_column(String(20), default="organization")  # organization | roles
    audience_roles: Mapped[list] = mapped_column(JSONB, default=list)
    is_featured: Mapped[bool] = mapped_column(Boolean, default=False)
    featured_order: Mapped[int] = mapped_column(Integer, default=0)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # behaviour hints (the agent still classifies and plans on its own)
    execution_type: Mapped[str] = mapped_column(String(30), default="descriptive")  # retrieval | descriptive | diagnostic | discovery
    default_time_window: Mapped[str | None] = mapped_column(String(20), nullable=True)  # e.g. "90d"
    default_filters: Mapped[dict] = mapped_column(JSONB, default=dict)
    expected_outcome: Mapped[str] = mapped_column(Text, default="")
    variables: Mapped[list] = mapped_column(JSONB, default=list)  # [{"name","label","type","required","default","options","description"}]
    capability_ids: Mapped[list] = mapped_column(JSONB, default=list)  # optional references into the analytical catalog
    # governance
    version: Mapped[int] = mapped_column(Integer, default=1)
    owner: Mapped[str] = mapped_column(String(200), default="")
    approval_status: Mapped[str] = mapped_column(String(20), default="none")  # none | pending | approved | rejected
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    updated_by: Mapped[str] = mapped_column(String(200), default="system")


class PromptVersion(Base):
    __tablename__ = "prompt_versions"
    __table_args__ = (UniqueConstraint("prompt_id", "version"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prompt_id: Mapped[str] = mapped_column(ForeignKey("prompts.id", ondelete="CASCADE"), index=True)
    version: Mapped[int] = mapped_column(Integer)
    snapshot: Mapped[dict] = mapped_column(JSONB)
    change_note: Mapped[str] = mapped_column(Text, default="")
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PromptFavorite(Base):
    __tablename__ = "prompt_favorites"
    __table_args__ = (UniqueConstraint("user_id", "prompt_id", name="uq_prompt_favorites_user_prompt"),)
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    user_id: Mapped[str] = mapped_column(String(200), index=True)
    prompt_id: Mapped[str] = mapped_column(ForeignKey("prompts.id", ondelete="CASCADE"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PromptUsage(Base):
    """One execution of a prompt. Stores references, not the resolved text or variable values."""

    __tablename__ = "prompt_usage"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    prompt_id: Mapped[str] = mapped_column(ForeignKey("prompts.id", ondelete="CASCADE"), index=True)
    prompt_version: Mapped[int] = mapped_column(Integer)
    user_id: Mapped[str] = mapped_column(String(200), index=True)
    conversation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    investigation_id: Mapped[str | None] = mapped_column(String(40), nullable=True)
    domain: Mapped[str] = mapped_column(String(64), index=True)
    outcome: Mapped[str] = mapped_column(String(30), default="running")  # running | completed | completed_with_errors | awaiting_approval | failed | error
    executed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


# --------------------------------------------------------------------------- Security Knowledge Manager
class KmSession(Base, TimestampMixin):
    """A conversation in the AI Knowledge Manager workspace (one per topic; history and working state persist)."""

    __tablename__ = "km_sessions"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("kms"))
    title: Mapped[str] = mapped_column(String(300), default="New knowledge session")
    owner: Mapped[str] = mapped_column(String(200), index=True)
    domain: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="active")  # active | archived
    state: Mapped[dict] = mapped_column(JSONB, default=dict)  # working memory: pending questions, facts, active change set

    messages: Mapped[list["KmMessage"]] = relationship(cascade="all, delete-orphan", order_by="KmMessage.created_at")


class KmMessage(Base):
    __tablename__ = "km_messages"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("kmm"))
    session_id: Mapped[str] = mapped_column(ForeignKey("km_sessions.id", ondelete="CASCADE"), index=True)
    role: Mapped[str] = mapped_column(String(20))  # user | assistant
    content: Mapped[str] = mapped_column(Text, default="")
    meta: Mapped[dict] = mapped_column(JSONB, default=dict)  # intent, discoveries, questions, suggestions, change set ref, trace
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class KmChangeSet(Base, TimestampMixin):
    """One multi-component change proposed by the Knowledge Manager, tracked and governed as a unit.

    proposed -> drafted -> (validated | invalid) -> submitted -> approved -> published | partially_published
    plus discarded and failed. Items point at real registry versions once drafted; nothing here is a second source of
    truth for knowledge: the registry rows (and the ontology tables, for staged ontology items) are.
    """

    __tablename__ = "km_change_sets"
    id: Mapped[str] = mapped_column(String(40), primary_key=True, default=lambda: new_id("cs"))
    session_id: Mapped[str | None] = mapped_column(ForeignKey("km_sessions.id", ondelete="SET NULL"), nullable=True, index=True)
    title: Mapped[str] = mapped_column(String(300))
    objective: Mapped[str] = mapped_column(Text, default="")
    domain: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="proposed", index=True)
    created_by: Mapped[str] = mapped_column(String(200), default="system")
    submitted_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    approved_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    published_by: Mapped[str | None] = mapped_column(String(200), nullable=True)
    validation: Mapped[dict] = mapped_column(JSONB, default=dict)  # summary: counts per dimension and severity, at
    history: Mapped[list] = mapped_column(JSONB, default=list)  # [{at, actor, role, action, from, to, note}]

    items: Mapped[list["KmChangeItem"]] = relationship(cascade="all, delete-orphan", order_by="KmChangeItem.seq")


class KmChangeItem(Base, TimestampMixin):
    __tablename__ = "km_change_items"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    change_set_id: Mapped[str] = mapped_column(ForeignKey("km_change_sets.id", ondelete="CASCADE"), index=True)
    seq: Mapped[int] = mapped_column(Integer, default=0)
    component: Mapped[str] = mapped_column(String(40))  # security_context | ontology | metrics | analytical_catalog | playbooks | data_access | policies
    target_kind: Mapped[str] = mapped_column(String(40))  # registry kind, or ontology_entity | ontology_attribute | ontology_relationship
    target_key: Mapped[str] = mapped_column(String(200))
    action: Mapped[str] = mapped_column(String(20))  # create | update | reuse | retire | verify
    status: Mapped[str] = mapped_column(String(20), default="planned")  # planned | drafted | valid | invalid | submitted | approved | published | failed | skipped | reused | verified
    title: Mapped[str] = mapped_column(String(300), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    depends_on: Mapped[list] = mapped_column(JSONB, default=list)  # target keys of items in the same change set
    proposed: Mapped[dict] = mapped_column(JSONB, default=dict)  # {name, domain, description, spec}
    provenance: Mapped[dict] = mapped_column(JSONB, default=dict)  # field -> user | existing | agent (+ notes)
    base_version: Mapped[int | None] = mapped_column(Integer, nullable=True)  # published version an update starts from
    artifact_version: Mapped[int | None] = mapped_column(Integer, nullable=True)  # registry version holding the draft
    validation: Mapped[dict] = mapped_column(JSONB, default=dict)  # {ok, findings: [...], at}
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
