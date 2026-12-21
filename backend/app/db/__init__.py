from sqlalchemy import create_engine, inspect, text
from sqlalchemy.orm import declarative_base, sessionmaker, Session
try:
    from app.config import settings
except ImportError:
    from backend.app.config import settings
import os

from .stock_cache_manager import (
    StockFundamentalsCacheManager,
    CACHE_TTL_DAYS,
    CACHE_TTL_SECONDS,
)

# Connect args needed for SQLite / Postgres
connect_args = {}
if settings.DATABASE_URL.startswith("sqlite"):
    connect_args = {"check_same_thread": False}
elif "postgres" in settings.DATABASE_URL:
    connect_args = {"sslmode": "require"}

engine_kwargs = {
    "connect_args": connect_args,
    "pool_pre_ping": True,
}
if "postgres" in settings.DATABASE_URL:
    engine_kwargs["pool_recycle"] = 300

engine = create_engine(
    settings.DATABASE_URL,
    **engine_kwargs,
)

SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()


def get_db():
    """Dependency that yields a database session and handles teardown."""
    db: Session = SessionLocal()
    try:
        yield db
    finally:
        db.close()


def _ensure_schema_migrations():
    """Applies lightweight idempotent ADD COLUMN migrations for extended existing tables."""
    try:
        inspector = inspect(engine)
        if inspector.has_table("options_vol_history"):
            existing_cols = {col["name"] for col in inspector.get_columns("options_vol_history")}
            col_type = "FLOAT" if settings.DATABASE_URL.startswith("sqlite") else "DOUBLE PRECISION"
            stmts = []
            if "move_index" not in existing_cols:
                stmts.append(f"ALTER TABLE options_vol_history ADD COLUMN move_index {col_type}")
            if "rf_rate_3m" not in existing_cols:
                stmts.append(f"ALTER TABLE options_vol_history ADD COLUMN rf_rate_3m {col_type}")
            if stmts:
                with engine.begin() as conn:
                    for sql in stmts:
                        conn.execute(text(sql))
    except Exception:
        pass


def init_db():
    """Initializes all database tables registered with Base."""
    try:
        import app.models.db_models  # Ensure models are imported
    except ImportError:
        import backend.app.models.db_models
    Base.metadata.create_all(bind=engine)
    _ensure_schema_migrations()
    try:
        from app.models.gics_seed import seed_gics_industries
    except ImportError:
        from backend.app.models.gics_seed import seed_gics_industries
    with SessionLocal() as db:
        seed_gics_industries(db)
        try:
            try:
                from app.ingestion.institutional_etf_client import seed_etf_universe_registry_if_empty
            except ImportError:
                from backend.app.ingestion.institutional_etf_client import seed_etf_universe_registry_if_empty
            seed_etf_universe_registry_if_empty(db)
        except Exception:
            pass

