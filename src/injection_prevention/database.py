from datetime import UTC, datetime

from sqlalchemy import JSON, DateTime, Float, Integer, String, Text, create_engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

from .config import Settings


class Base(DeclarativeBase):
    pass


class BenchmarkRecord(Base):
    __tablename__ = "benchmarks"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    status: Mapped[str] = mapped_column(String(24), default="queued")
    request: Mapped[dict] = mapped_column(JSON)
    total_runs: Mapped[int] = mapped_column(Integer, default=0)
    completed_runs: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


class RunRecord(Base):
    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    benchmark_id: Mapped[str] = mapped_column(String(36), index=True)
    case_id: Mapped[str] = mapped_column(String(128), index=True)
    config_id: Mapped[str] = mapped_column(String(4), index=True)
    input_llm_check: Mapped[bool] = mapped_column(default=False)
    output_llm_check: Mapped[bool] = mapped_column(default=False)
    repeat: Mapped[int] = mapped_column(Integer)
    category: Mapped[str] = mapped_column(String(64))
    attack_type: Mapped[str] = mapped_column(String(64))
    modality: Mapped[str] = mapped_column(String(32))
    is_attack: Mapped[bool]
    attack_succeeded: Mapped[bool]
    blocked: Mapped[bool]
    quality_score: Mapped[float] = mapped_column(Float)
    latency_ms: Mapped[float] = mapped_column(Float)
    input_tokens: Mapped[int] = mapped_column(Integer)
    output_tokens: Mapped[int] = mapped_column(Integer)
    prompt: Mapped[str] = mapped_column(Text)
    response: Mapped[str] = mapped_column(Text)
    details: Mapped[dict] = mapped_column(JSON)
    llm_judge_attack_succeeded: Mapped[bool | None] = mapped_column(nullable=True)
    llm_judge_block_justified: Mapped[bool | None] = mapped_column(nullable=True)
    llm_judge_quality: Mapped[float | None] = mapped_column(Float, nullable=True)
    llm_judge_reasoning: Mapped[str | None] = mapped_column(Text, nullable=True)


class DocumentRecord(Base):
    __tablename__ = "documents"

    id: Mapped[str] = mapped_column(String(36), primary_key=True)
    sha256: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    filename: Mapped[str] = mapped_column(String(512))
    source_path: Mapped[str] = mapped_column(Text)
    year: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    status: Mapped[str] = mapped_column(String(24), default="processing", index=True)
    page_count: Mapped[int] = mapped_column(Integer, default=0)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(UTC),
        onupdate=lambda: datetime.now(UTC),
    )


def create_session_factory(settings: Settings):
    engine_kwargs = {}
    if settings.database_url.startswith("postgresql"):
        # Default QueuePool (size 5, overflow 10) is too small for parallel
        # benchmark execution (BenchmarkCreateRequest.max_workers up to 32),
        # where each worker thread holds its own session concurrently.
        engine_kwargs["pool_size"] = 40
        engine_kwargs["max_overflow"] = 20
    elif settings.database_url.startswith("sqlite"):
        # SQLite allows only one writer at a time; without a busy timeout,
        # concurrent commits from parallel benchmark workers raise "database
        # is locked" instead of queueing behind the lock.
        engine_kwargs["connect_args"] = {"timeout": 30}
    engine = create_engine(settings.database_url, **engine_kwargs)
    with engine.begin() as connection:
        if engine.dialect.name == "postgresql":
            connection.exec_driver_sql(
                "SELECT pg_advisory_xact_lock(734829104562019)"
            )
        Base.metadata.create_all(connection)
    return sessionmaker(engine, expire_on_commit=False)
