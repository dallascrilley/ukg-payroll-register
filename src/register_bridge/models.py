"""SQLAlchemy ORM models and database helpers for the UKG <-> Toast bridge."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import (
    Boolean,
    DateTime,
    Engine,
    ForeignKey,
    Integer,
    String,
    Text,
    TypeDecorator,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, Session, mapped_column, sessionmaker


def utc_now() -> datetime:
    """Return a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc)


class DecimalText(TypeDecorator[Decimal]):
    """Store exact Decimal values as fixed-precision text for zero-drift SQLite/Postgres parity."""

    impl = String(32)
    cache_ok = True

    def __init__(self, scale: int = 2) -> None:
        super().__init__()
        self._quantizer = Decimal(10) ** (-scale)

    def process_bind_param(self, value: Decimal | int | float | str | None, dialect: object) -> str | None:
        if value is None:
            return None
        dec = value if isinstance(value, Decimal) else Decimal(str(value))
        return str(dec.quantize(self._quantizer))

    def process_result_value(self, value: str | None, dialect: object) -> Decimal | None:
        if value is None:
            return None
        return Decimal(value)


class Base(DeclarativeBase):
    """Declarative base for all bridge tables."""


class Store(Base):
    """Multi-brand hospitality store directory."""

    __tablename__ = "stores"

    store_code: Mapped[str] = mapped_column(String(32), primary_key=True)
    store_name: Mapped[str] = mapped_column(String(128), nullable=False)
    concept_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    region: Mapped[str] = mapped_column(String(64), nullable=False)
    target_labor_pct: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class IngestionBatch(Base):
    """Content-hash tracked batch ingestion audit log."""

    __tablename__ = "ingestion_batches"

    batch_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    source_system: Mapped[str] = mapped_column(String(32), nullable=False)
    source_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    file_name: Mapped[str] = mapped_column(String(256), nullable=False)
    content_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    created_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    updated_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unchanged_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    quarantined_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    loaded_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class QuarantinedRecord(Base):
    """Malformed rows rejected during multi-source ingestion without failing valid rows."""

    __tablename__ = "quarantined_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    batch_id: Mapped[str] = mapped_column(String(64), ForeignKey("ingestion_batches.batch_id"), nullable=False, index=True)
    source_type: Mapped[str] = mapped_column(String(64), nullable=False)
    row_number: Mapped[int] = mapped_column(Integer, nullable=False)
    raw_payload_json: Mapped[str] = mapped_column(Text, nullable=False)
    error_reason: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class UkgEmployee(Base):
    """Latest UKG HR roster state per employee (tracks hire, termination, and rehire state)."""

    __tablename__ = "ukg_employees"

    ukg_employee_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    payroll_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    first_name: Mapped[str] = mapped_column(String(64), nullable=False)
    last_name: Mapped[str] = mapped_column(String(64), nullable=False)
    email: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    home_store_code: Mapped[str] = mapped_column(String(32), ForeignKey("stores.store_code"), nullable=False, index=True)
    job_code: Mapped[str] = mapped_column(String(64), nullable=False)
    pay_rate: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False)
    hire_date: Mapped[str] = mapped_column(String(10), nullable=False)
    termination_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    rehire_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    is_rehire: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    snapshot_period: Mapped[str] = mapped_column(String(10), nullable=False)
    batch_id: Mapped[str] = mapped_column(String(64), ForeignKey("ingestion_batches.batch_id"), nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class UkgPayrollLine(Base):
    """UKG payroll register earning lines keyed idempotently by employee, earning code, period, and org unit."""

    __tablename__ = "ukg_payroll_lines"

    line_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    ukg_employee_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    pay_group: Mapped[str] = mapped_column(String(32), nullable=False)
    earning_code: Mapped[str] = mapped_column(String(32), nullable=False)
    hours: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    amount: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    effective_rate: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    period_end: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    home_store_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    batch_id: Mapped[str] = mapped_column(String(64), ForeignKey("ingestion_batches.batch_id"), nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ToastPunch(Base):
    """Toast POS timeclock punches across stores."""

    __tablename__ = "toast_punches"

    toast_punch_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    toast_employee_guid: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    payroll_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    employee_name: Mapped[str] = mapped_column(String(128), nullable=False)
    employee_email: Mapped[str | None] = mapped_column(String(128), nullable=True)
    work_store_code: Mapped[str] = mapped_column(String(32), ForeignKey("stores.store_code"), nullable=False, index=True)
    toast_job_code: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    business_date: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    period_end: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    in_time: Mapped[str] = mapped_column(String(32), nullable=False)
    out_time: Mapped[str] = mapped_column(String(32), nullable=False)
    regular_hours: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    overtime_hours: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    hourly_rate: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    declared_tips: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    batch_id: Mapped[str] = mapped_column(String(64), ForeignKey("ingestion_batches.batch_id"), nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class ToastDailySale(Base):
    """Daily Toast POS net sales by store and daypart."""

    __tablename__ = "toast_daily_sales"

    sales_key: Mapped[str] = mapped_column(String(96), primary_key=True)
    store_code: Mapped[str] = mapped_column(String(32), ForeignKey("stores.store_code"), nullable=False, index=True)
    business_date: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    period_end: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    daypart: Mapped[str] = mapped_column(String(32), nullable=False)
    net_sales: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    gross_sales: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    check_count: Mapped[int] = mapped_column(Integer, nullable=False)
    guest_count: Mapped[int] = mapped_column(Integer, nullable=False)
    batch_id: Mapped[str] = mapped_column(String(64), ForeignKey("ingestion_batches.batch_id"), nullable=False)
    row_hash: Mapped[str] = mapped_column(String(64), nullable=False)


class JobCodeCrosswalk(Base):
    """Toast job code to UKG job code mapping table."""

    __tablename__ = "job_code_crosswalk"

    toast_job_code: Mapped[str] = mapped_column(String(64), primary_key=True)
    ukg_job_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    job_title: Mapped[str] = mapped_column(String(128), nullable=False)
    department: Mapped[str] = mapped_column(String(32), nullable=False)
    match_method: Mapped[str] = mapped_column(String(32), nullable=False)
    is_mapped: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class EmployeeCrosswalk(Base):
    """Resolved Toast employee GUID to UKG employee ID crosswalk with confidence tier."""

    __tablename__ = "employee_crosswalk"

    toast_employee_guid: Mapped[str] = mapped_column(String(64), primary_key=True)
    ukg_employee_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    observed_name: Mapped[str] = mapped_column(String(128), nullable=False)
    observed_email: Mapped[str | None] = mapped_column(String(128), nullable=True)
    observed_payroll_id: Mapped[str | None] = mapped_column(String(32), nullable=True)
    observed_store_code: Mapped[str] = mapped_column(String(32), nullable=False)
    match_method: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence_tier: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    confidence_score: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    status: Mapped[str] = mapped_column(String(24), nullable=False)
    resolved_by: Mapped[str] = mapped_column(String(64), nullable=False, default="system")
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class CrosswalkOverride(Base):
    """Operator-authored manual overrides for employee or job-code crosswalks."""

    __tablename__ = "crosswalk_overrides"
    __table_args__ = (UniqueConstraint("entity_type", "source_key", name="uq_override_entity_source"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_key: Mapped[str] = mapped_column(String(64), nullable=False)
    target_key: Mapped[str] = mapped_column(String(64), nullable=False)
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class AuditTrail(Base):
    """Immutable operator and resolver audit log."""

    __tablename__ = "audit_trail"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    event_type: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    entity_type: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_key: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(64), nullable=False)
    before_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    after_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class BorrowedLaborAllocation(Base):
    """Balanced inter-store borrowed-labor journal legs (DEBIT working store, CREDIT home store)."""

    __tablename__ = "borrowed_labor_allocations"

    allocation_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    journal_group_id: Mapped[str] = mapped_column(String(128), nullable=False, index=True)
    period_end: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    business_date: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    ukg_employee_id: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    home_store_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    work_store_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    entry_side: Mapped[str] = mapped_column(String(16), nullable=False)
    store_code: Mapped[str] = mapped_column(String(32), ForeignKey("stores.store_code"), nullable=False, index=True)
    signed_hours: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    signed_amount: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    rate_used: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


class ReconciliationException(Base):
    """Actionable payroll and timeclock reconciliation exceptions for operator triage."""

    __tablename__ = "reconciliation_exceptions"

    exception_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    period_end: Mapped[str] = mapped_column(String(10), nullable=False, index=True)
    store_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    concept_name: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    category: Mapped[str] = mapped_column(String(48), nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(24), nullable=False, default="OPEN", index=True)
    ukg_employee_id: Mapped[str | None] = mapped_column(String(32), nullable=True, index=True)
    toast_employee_guid: Mapped[str | None] = mapped_column(String(64), nullable=True)
    toast_punch_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metric_variance: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False, default=Decimal("0.00"))
    dollar_impact: Mapped[Decimal] = mapped_column(DecimalText(2), nullable=False, default=Decimal("0.00"))
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    details_json: Mapped[str] = mapped_column(Text, nullable=False)
    resolved_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utc_now)


def normalize_db_url(db_url_or_path: Path | str) -> str:
    """Convert a filesystem path or SQLAlchemy URL into a valid SQLAlchemy database URL."""
    raw = str(db_url_or_path)
    if "://" in raw:
        return raw
    resolved = Path(raw).expanduser().resolve()
    resolved.parent.mkdir(parents=True, exist_ok=True)
    return f"sqlite:///{resolved}"


def create_db_engine(db_url_or_path: Path | str) -> Engine:
    """Create a SQLAlchemy engine for SQLite (default) or another SQLAlchemy URL."""
    url = normalize_db_url(db_url_or_path)
    connect_args = {"check_same_thread": False} if url.startswith("sqlite:///") else {}
    return create_engine(url, future=True, connect_args=connect_args)


def init_warehouse_db(db_url_or_path: Path | str) -> tuple[Engine, sessionmaker[Session]]:
    """Initialize all bridge tables and return an engine and session factory."""
    engine = create_db_engine(db_url_or_path)
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)
    return engine, factory
