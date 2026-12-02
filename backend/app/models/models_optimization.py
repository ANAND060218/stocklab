"""Compact persistence for bounded optimization batches."""

from sqlalchemy import (
    Column,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    JSON,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)

from .models_base import Base, utc_now


class OptimizationBatch(Base):
    __tablename__ = "sl_optimization_batches"

    id = Column(String(36), primary_key=True)
    spec_version = Column(Integer, nullable=False)
    base_strategy = Column(JSON, nullable=False)
    variant_space = Column(JSON, nullable=False)
    execution_mode = Column(String(24), nullable=False)
    sample_seed = Column(Integer, nullable=True)
    sample_count = Column(Integer, nullable=True)
    from_date = Column(String(10), nullable=False)
    to_date = Column(String(10), nullable=False)
    underlying_archive_hash = Column(String(64), nullable=False)
    metadata_snapshot_hash = Column(String(64), nullable=True)
    data_fingerprint = Column(String(64), nullable=False)
    variant_count = Column(Integer, nullable=False)
    runtime_seconds = Column(Float, nullable=False)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)


class OptimizationVariantResult(Base):
    __tablename__ = "sl_optimization_variant_results"

    batch_id = Column(
        String(36),
        ForeignKey("sl_optimization_batches.id", ondelete="CASCADE"),
        primary_key=True,
    )
    variant_id = Column(String(64), primary_key=True)
    fingerprint = Column(String(64), nullable=False)
    overrides = Column(JSON, nullable=False)
    metrics = Column(JSON, nullable=False)
    cost_basis = Column(String(64), nullable=False)
    provenance_summary = Column(JSON, nullable=False)
    trade_list_ref = Column(String(200), nullable=False)
    compressed_strategy_config = Column(LargeBinary, nullable=False)
    compressed_trades = Column(LargeBinary, nullable=False)


class OptimizationJob(Base):
    __tablename__ = "sl_optimization_jobs"

    id = Column(String(36), primary_key=True)
    strategy_id = Column(String(100), nullable=True)
    strategy_version = Column(String(64), nullable=False)
    request = Column(JSON, nullable=False)
    search_method = Column(String(32), nullable=False)
    seed = Column(Integer, nullable=True)
    objectives = Column(JSON, nullable=False, default=dict)
    split_config = Column(JSON, nullable=False, default=dict)
    limits = Column(JSON, nullable=False, default=dict)
    status = Column(String(20), nullable=False, default="queued")
    total_trials = Column(Integer, nullable=False)
    completed_trials = Column(Integer, nullable=False, default=0)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
    updated_at = Column(DateTime(timezone=True), default=utc_now, onupdate=utc_now)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    error = Column(Text, nullable=True)


class OptimizationTrial(Base):
    __tablename__ = "sl_optimization_trials"

    job_id = Column(
        String(36),
        ForeignKey("sl_optimization_jobs.id", ondelete="CASCADE"),
        primary_key=True,
    )
    variant_id = Column(String(64), primary_key=True)
    fingerprint = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False)
    overrides = Column(JSON, nullable=False)
    metrics_by_segment = Column(JSON, nullable=False, default=dict)
    cost_basis = Column(String(64), nullable=False)
    provenance_summary = Column(JSON, nullable=False, default=dict)
    data_fingerprint = Column(String(64), nullable=False)
    snapshot_fingerprint = Column(String(64), nullable=True)
    duration_seconds = Column(Float, nullable=False)
    rejection_reason = Column(Text, nullable=True)
    compressed_strategy_config = Column(LargeBinary, nullable=False)
    compressed_trades = Column(LargeBinary, nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class StrategyVersion(Base):
    """Append-only immutable strategy configuration lineage."""

    __tablename__ = "sl_strategy_versions"
    __table_args__ = (
        UniqueConstraint(
            "strategy_id",
            "version_number",
            name="uq_strategy_versions_strategy_number",
        ),
        UniqueConstraint(
            "source_job_id",
            "source_trial_id",
            name="uq_strategy_versions_source_trial",
        ),
    )

    id = Column(String(36), primary_key=True)
    strategy_id = Column(String(100), nullable=False, index=True)
    version_number = Column(Integer, nullable=False)
    parent_version = Column(String(64), nullable=False)
    fingerprint = Column(String(64), nullable=False, unique=True)
    name = Column(String(100), nullable=False)
    strategy_config = Column(JSON, nullable=False)
    original_request = Column(JSON, nullable=False)
    source_job_id = Column(
        String(36),
        ForeignKey("sl_optimization_jobs.id", ondelete="RESTRICT"),
        nullable=True,
    )
    source_trial_id = Column(String(64), nullable=True)
    source_kind = Column(String(40), nullable=False, default="optimization_candidate")
    source_strategy_config_id = Column(String(40), nullable=True, index=True)
    created_at = Column(DateTime(timezone=True), default=utc_now, nullable=False)
