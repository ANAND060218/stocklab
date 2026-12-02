"""Persistence for the single-operator Algoverse AI workspace."""

from datetime import datetime, timezone
from sqlalchemy import Boolean, Column, DateTime, Float, Integer, JSON, String, Text

from .models_base import Base


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class AISettings(Base):
    __tablename__ = "sl_ai_settings"

    id = Column(Integer, primary_key=True, default=1)
    provider_base_url = Column(String(500), nullable=False, default="http://localhost:11434/v1")
    model = Column(String(200), nullable=False, default="")
    encrypted_api_key = Column(Text, nullable=True)
    temperature = Column(Float, nullable=False, default=0.2)
    max_tokens = Column(Integer, nullable=False, default=2048)
    timeout_seconds = Column(Integer, nullable=False, default=120)
    streaming_enabled = Column(Boolean, nullable=False, default=True)
    tool_calling_enabled = Column(Boolean, nullable=False, default=True)
    tool_probe_passed = Column(Boolean, nullable=False, default=False)
    custom_instructions = Column(Text, nullable=False, default="")
    permissions = Column(JSON, nullable=False, default=dict)
    updated_at = Column(DateTime(timezone=True), default=_utc_now, onupdate=_utc_now)


class AIConversation(Base):
    __tablename__ = "sl_ai_conversations"

    id = Column(String(36), primary_key=True)
    title = Column(String(200), nullable=False, default="New conversation")
    context = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=_utc_now)
    updated_at = Column(DateTime(timezone=True), default=_utc_now, onupdate=_utc_now)


class AIMessage(Base):
    __tablename__ = "sl_ai_messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String(36), nullable=False, index=True)
    role = Column(String(30), nullable=False)
    content = Column(Text, nullable=False, default="")
    payload = Column(JSON, nullable=False, default=dict)
    created_at = Column(DateTime(timezone=True), default=_utc_now)


class AIToolAudit(Base):
    __tablename__ = "sl_ai_tool_audit"

    id = Column(Integer, primary_key=True, autoincrement=True)
    conversation_id = Column(String(36), nullable=False, index=True)
    tool_name = Column(String(120), nullable=False)
    status = Column(String(20), nullable=False)
    arguments = Column(JSON, nullable=False, default=dict)
    result_summary = Column(Text, nullable=False, default="")
    created_at = Column(DateTime(timezone=True), default=_utc_now)


class AIResearchJob(Base):
    __tablename__ = "sl_ai_research_jobs"

    id = Column(String(36), primary_key=True)
    conversation_id = Column(String(36), nullable=False, index=True)
    job_type = Column(String(40), nullable=False)
    status = Column(String(20), nullable=False, default="pending")
    progress = Column(Integer, nullable=False, default=0)
    request = Column(JSON, nullable=False, default=dict)
    result = Column(JSON, nullable=True)
    error = Column(Text, nullable=True)
    created_at = Column(DateTime(timezone=True), default=_utc_now)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class AIStrategyDraft(Base):
    __tablename__ = "sl_ai_strategy_drafts"

    id = Column(String(36), primary_key=True)
    conversation_id = Column(String(36), nullable=False, index=True)
    name = Column(String(200), nullable=False)
    config = Column(JSON, nullable=False)
    status = Column(String(20), nullable=False, default="draft")
    created_at = Column(DateTime(timezone=True), default=_utc_now)


class AIApproval(Base):
    __tablename__ = "sl_ai_approvals"

    id = Column(String(36), primary_key=True)
    conversation_id = Column(String(36), nullable=False, index=True)
    action = Column(String(100), nullable=False)
    payload = Column(JSON, nullable=False, default=dict)
    status = Column(String(20), nullable=False, default="pending")
    created_at = Column(DateTime(timezone=True), default=_utc_now)
    resolved_at = Column(DateTime(timezone=True), nullable=True)
