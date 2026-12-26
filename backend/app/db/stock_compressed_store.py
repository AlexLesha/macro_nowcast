"""
backend/app/db/stock_compressed_store.py
=========================================
Production Technique 4:
Compressed 12-Quarter XBRL and Fundamental Cache Store using JSONB/Text Blobs.
Allows full 12-quarter statements and peer scorecards to be read in a single primary key lookup (<10ms).
Supports PostgreSQL (Neon) and SQLite with automatic DSN normalization.
"""

import os
import math
import json
import time
import zlib
import base64
import sqlite3
import logging
import threading
from datetime import datetime, timezone, timedelta
from typing import Dict, Any, List, Optional, Tuple

try:
    from app.config import settings
    _DB_URL = settings.DATABASE_URL
except ImportError:
    _DB_URL = os.getenv("DATABASE_URL", "sqlite:///./macro_pulse.db")

logger = logging.getLogger("macropulse.stock_compressed_store")

try:
    from app.db.historical_policy import compute_semantic_hash
except ImportError:
    try:
        from backend.app.db.historical_policy import compute_semantic_hash
    except ImportError:
        compute_semantic_hash = None

_POOL_LOCK = threading.Lock()
_PG_POOLS: Dict[str, Any] = {}
_L1_LOCK = threading.Lock()
_L1_MACRO_CACHE: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_L1_MACRO_HASHES: Dict[str, Tuple[float, str]] = {}
_L1_SEC_META: Dict[str, Tuple[float, Dict[str, Any]]] = {}


def _encode_payload(obj: Any) -> str:
    """Compact JSON + zlib + base64 wire encoding (~5-8x smaller over Neon)."""
    raw_bytes = json.dumps(obj, separators=(",", ":"), default=str).encode("utf-8")
    comp_bytes = zlib.compress(raw_bytes, level=6)
    return "ZLIB:" + base64.b64encode(comp_bytes).decode("ascii")


def _decode_payload(raw: str) -> Any:
    """Transparently decodes both ZLIB:-compressed and legacy plain JSON strings."""
    if isinstance(raw, str) and raw.startswith("ZLIB:"):
        comp_bytes = base64.b64decode(raw[5:])
        return json.loads(zlib.decompress(comp_bytes).decode("utf-8"))
    return json.loads(raw)


encode_compressed_json = _encode_payload
decode_compressed_json = _decode_payload


def _get_pg_dsn(url: str) -> str:
    """Normalizes SQLAlchemy connection URL for native psycopg2.connect()."""
    dsn = url
    if dsn.startswith("postgresql+psycopg2://"):
        dsn = dsn.replace("postgresql+psycopg2://", "postgresql://", 1)
    elif dsn.startswith("postgres://"):
        dsn = dsn.replace("postgres://", "postgresql://", 1)
    return dsn


def _get_pg_pool(dsn: str):
    from psycopg2 import pool as pg_pool
    with _POOL_LOCK:
        p = _PG_POOLS.get(dsn)
        if p is None or getattr(p, "closed", False):
            p = pg_pool.ThreadedConnectionPool(minconn=1, maxconn=10, dsn=dsn)
            _PG_POOLS[dsn] = p
        return p


class _ClosingContext:
    """Context manager that returns pooled connections cleanly or closes direct ones."""
    def __init__(self, conn, pool=None):
        self.conn = conn
        self.pool = pool

    def __enter__(self):
        self.conn.__enter__()
        return self.conn

    def __exit__(self, exc_type, exc_val, exc_tb):
        try:
            return self.conn.__exit__(exc_type, exc_val, exc_tb)
        finally:
            try:
                if self.pool is not None:
                    self.pool.putconn(self.conn, close=bool(getattr(self.conn, "closed", 0)))
                else:
                    self.conn.close()
            except Exception:
                try:
                    self.conn.close()
                except Exception:
                    pass


def _pg_connect(*args, **kwargs):
    import psycopg2
    dsn = args[0] if args else kwargs.get("dsn")
    if dsn and len(args) <= 1 and not kwargs:
        try:
            pool = _get_pg_pool(dsn)
            conn = pool.getconn()
            if getattr(conn, "closed", 0):
                pool.putconn(conn, close=True)
                conn = pool.getconn()
            else:
                try:
                    with conn.cursor() as cur:
                        cur.execute("SELECT 1;")
                    conn.rollback()
                except Exception:
                    try:
                        pool.putconn(conn, close=True)
                    except Exception:
                        pass
                    conn = pool.getconn()
            return _ClosingContext(conn, pool=pool)
        except Exception:
            pass
    return _ClosingContext(psycopg2.connect(*args, **kwargs), pool=None)


def _sqlite_connect(*args, **kwargs):
    return _ClosingContext(sqlite3.connect(*args, **kwargs), pool=None)



class StockCompressedStore:
    """High-speed storage engine for compressed 12-quarter XBRL walks and fundamentals."""

    @classmethod
    def get_db_url(cls) -> str:
        try:
            from app.config import settings
            return settings.DATABASE_URL
        except Exception:
            return _DB_URL

    @classmethod
    def init_tables(cls):
        """Initializes tables for single-key compressed lookups in Postgres or SQLite."""
        db_url = cls.get_db_url()
        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            CREATE TABLE IF NOT EXISTS stock_payload_cache (
                                ticker VARCHAR(20) PRIMARY KEY,
                                gics_industry VARCHAR(150),
                                header_strip_json TEXT NOT NULL,
                                solvency_matrix_json TEXT NOT NULL,
                                hedgeye_pods_json TEXT NOT NULL,
                                historical_12q_json TEXT NOT NULL,
                                options_surface_json TEXT NOT NULL,
                                forensic_dossier_json TEXT NOT NULL,
                                full_payload_json TEXT,
                                is_earnings_season BOOLEAN DEFAULT FALSE,
                                last_earnings_date VARCHAR(30),
                                next_earnings_date VARCHAR(30),
                                updated_at TIMESTAMP WITH TIME ZONE NOT NULL
                            );
                        """)
                        cursor.execute("""
                            CREATE TABLE IF NOT EXISTS sector_llm_cache (
                                gics_industry VARCHAR(150) PRIMARY KEY,
                                moat_analysis_json TEXT NOT NULL,
                                regulatory_trends_json TEXT NOT NULL,
                                updated_at TIMESTAMP WITH TIME ZONE NOT NULL
                            );
                        """)
                        cursor.execute("""
                            CREATE TABLE IF NOT EXISTS stock_12q_walk_cache (
                                ticker VARCHAR(32) PRIMARY KEY,
                                quarters_payload_json TEXT NOT NULL,
                                updated_at BIGINT NOT NULL
                            );
                        """)
                        cursor.execute("""
                            CREATE TABLE IF NOT EXISTS stock_daily_news_cache (
                                ticker VARCHAR(32) NOT NULL,
                                date DATE NOT NULL,
                                day_name VARCHAR(16),
                                price_action_json TEXT,
                                bullet_points_json TEXT,
                                tags_json TEXT,
                                catalyst_type VARCHAR(32),
                                sentiment VARCHAR(16),
                                articles_count INTEGER DEFAULT 0,
                                source VARCHAR(64),
                                updated_at BIGINT NOT NULL,
                                PRIMARY KEY (ticker, date)
                            );
                        """)
                        cursor.execute("""
                            CREATE TABLE IF NOT EXISTS sec_company_metadata (
                                ticker VARCHAR(32) PRIMARY KEY,
                                cik10 VARCHAR(10) NOT NULL,
                                entity_name VARCHAR(256),
                                sic_code VARCHAR(16),
                                sic_description VARCHAR(256),
                                gics_sector VARCHAR(128),
                                gics_industry VARCHAR(128),
                                updated_at BIGINT NOT NULL
                            );
                        """)
                        cursor.execute("""
                            CREATE TABLE IF NOT EXISTS options_microstructure (
                                ticker VARCHAR(32) NOT NULL,
                                date DATE NOT NULL,
                                total_gex DOUBLE PRECISION,
                                zero_dte_heat_ratio DOUBLE PRECISION,
                                gamma_flip_level DOUBLE PRECISION,
                                call_wall DOUBLE PRECISION,
                                put_wall DOUBLE PRECISION,
                                skew_25d DOUBLE PRECISION,
                                put_call_vol_ratio DOUBLE PRECISION,
                                crowding_z DOUBLE PRECISION,
                                PRIMARY KEY (ticker, date)
                            );
                            CREATE TABLE IF NOT EXISTS macro_liquidity_cache (
                                cache_key VARCHAR(64) PRIMARY KEY,
                                payload_json TEXT NOT NULL,
                                updated_at TIMESTAMP WITH TIME ZONE NOT NULL
                            );
                            CREATE TABLE IF NOT EXISTS global_grid_historical_records (
                                country VARCHAR(64) NOT NULL,
                                ticker VARCHAR(16) NOT NULL,
                                period VARCHAR(16) NOT NULL,
                                frequency VARCHAR(16) NOT NULL,
                                region VARCHAR(32) NOT NULL,
                                gdp_yoy DOUBLE PRECISION,
                                gdp_roc_bps INTEGER,
                                inflation_yoy DOUBLE PRECISION,
                                inf_roc_bps INTEGER,
                                regime VARCHAR(32) NOT NULL,
                                quad VARCHAR(16) NOT NULL,
                                grid_zero BOOLEAN DEFAULT FALSE,
                                equity_ret_pct DOUBLE PRECISION,
                                bonds_ret_pct DOUBLE PRECISION,
                                commodities_ret_pct DOUBLE PRECISION,
                                fx_ret_pct DOUBLE PRECISION,
                                is_anomaly BOOLEAN DEFAULT FALSE,
                                anomaly_title VARCHAR(128),
                                challenge_details TEXT,
                                updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
                                PRIMARY KEY (country, period)
                            );
                            CREATE TABLE IF NOT EXISTS global_grid_forward_forecasts (
                                country VARCHAR(64) NOT NULL,
                                ticker VARCHAR(16) NOT NULL,
                                forward_period VARCHAR(16) NOT NULL,
                                horizon_steps INTEGER NOT NULL,
                                projected_gdp_yoy DOUBLE PRECISION,
                                projected_gdp_roc_bps INTEGER,
                                projected_inf_yoy DOUBLE PRECISION,
                                projected_inf_roc_bps INTEGER,
                                projected_regime VARCHAR(32) NOT NULL,
                                projected_quad VARCHAR(16) NOT NULL,
                                confidence_pct DOUBLE PRECISION,
                                leading_drivers TEXT,
                                asset_implication TEXT,
                                updated_at TIMESTAMP WITH TIME ZONE NOT NULL,
                                PRIMARY KEY (country, forward_period)
                            );
                            CREATE TABLE IF NOT EXISTS central_bank_speeches (
                                id VARCHAR(128) PRIMARY KEY,
                                institution VARCHAR(32) NOT NULL,
                                speaker VARCHAR(128) NOT NULL,
                                speaker_role VARCHAR(128),
                                speech_date VARCHAR(32) NOT NULL,
                                speech_title VARCHAR(512) NOT NULL,
                                source_url VARCHAR(512),
                                hawkish_dovish_score DOUBLE PRECISION NOT NULL,
                                tone_label VARCHAR(64) NOT NULL,
                                key_quote TEXT,
                                balance_sheet_stance VARCHAR(64),
                                liquidity_implication TEXT,
                                is_liquidity_provider BOOLEAN DEFAULT FALSE,
                                updated_at TIMESTAMP WITH TIME ZONE NOT NULL
                            );
                        """)
                        conn.commit()
                logger.info("[StockCompressedStore] Postgres tables verified on Neon (OPT-1 through OPT-5).")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres init note: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            os.makedirs(os.path.dirname(db_path) if os.path.dirname(db_path) else ".", exist_ok=True)
            with _sqlite_connect(db_path) as conn:
                cursor = conn.cursor()
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS stock_payload_cache (
                        ticker TEXT PRIMARY KEY,
                        gics_industry TEXT,
                        header_strip_json TEXT NOT NULL,
                        solvency_matrix_json TEXT NOT NULL,
                        hedgeye_pods_json TEXT NOT NULL,
                        historical_12q_json TEXT NOT NULL,
                        options_surface_json TEXT NOT NULL,
                        forensic_dossier_json TEXT NOT NULL,
                        full_payload_json TEXT,
                        is_earnings_season INTEGER DEFAULT 0,
                        last_earnings_date TEXT,
                        next_earnings_date TEXT,
                        updated_at TEXT NOT NULL
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS sector_llm_cache (
                        gics_industry TEXT PRIMARY KEY,
                        moat_analysis_json TEXT NOT NULL,
                        regulatory_trends_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS stock_12q_walk_cache (
                        ticker TEXT PRIMARY KEY,
                        quarters_payload_json TEXT NOT NULL,
                        updated_at INTEGER NOT NULL
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS stock_daily_news_cache (
                        ticker TEXT NOT NULL,
                        date TEXT NOT NULL,
                        day_name TEXT,
                        price_action_json TEXT,
                        bullet_points_json TEXT,
                        tags_json TEXT,
                        catalyst_type TEXT,
                        sentiment TEXT,
                        articles_count INTEGER DEFAULT 0,
                        source TEXT,
                        updated_at INTEGER NOT NULL,
                        PRIMARY KEY (ticker, date)
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS sec_company_metadata (
                        ticker TEXT PRIMARY KEY,
                        cik10 TEXT NOT NULL,
                        entity_name TEXT,
                        sic_code TEXT,
                        sic_description TEXT,
                        gics_sector TEXT,
                        gics_industry TEXT,
                        updated_at INTEGER NOT NULL
                    );
                """)
                cursor.execute("""
                    CREATE TABLE IF NOT EXISTS options_microstructure (
                        ticker TEXT NOT NULL,
                        date TEXT NOT NULL,
                        total_gex REAL,
                        zero_dte_heat_ratio REAL,
                        gamma_flip_level REAL,
                        call_wall REAL,
                        put_wall REAL,
                        skew_25d REAL,
                        put_call_vol_ratio REAL,
                        crowding_z REAL,
                        PRIMARY KEY (ticker, date)
                    );
                    CREATE TABLE IF NOT EXISTS macro_liquidity_cache (
                        cache_key TEXT PRIMARY KEY,
                        payload_json TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );
                    CREATE TABLE IF NOT EXISTS global_grid_historical_records (
                        country TEXT NOT NULL,
                        ticker TEXT NOT NULL,
                        period TEXT NOT NULL,
                        frequency TEXT NOT NULL,
                        region TEXT NOT NULL,
                        gdp_yoy REAL,
                        gdp_roc_bps INTEGER,
                        inflation_yoy REAL,
                        inf_roc_bps INTEGER,
                        regime TEXT NOT NULL,
                        quad TEXT NOT NULL,
                        grid_zero INTEGER DEFAULT 0,
                        equity_ret_pct REAL,
                        bonds_ret_pct REAL,
                        commodities_ret_pct REAL,
                        fx_ret_pct REAL,
                        is_anomaly INTEGER DEFAULT 0,
                        anomaly_title TEXT,
                        challenge_details TEXT,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (country, period)
                    );
                    CREATE TABLE IF NOT EXISTS global_grid_forward_forecasts (
                        country TEXT NOT NULL,
                        ticker TEXT NOT NULL,
                        forward_period TEXT NOT NULL,
                        horizon_steps INTEGER NOT NULL,
                        projected_gdp_yoy REAL,
                        projected_gdp_roc_bps INTEGER,
                        projected_inf_yoy REAL,
                        projected_inf_roc_bps INTEGER,
                        projected_regime TEXT NOT NULL,
                        projected_quad TEXT NOT NULL,
                        confidence_pct REAL,
                        leading_drivers TEXT,
                        asset_implication TEXT,
                        updated_at TEXT NOT NULL,
                        PRIMARY KEY (country, forward_period)
                    );
                    CREATE TABLE IF NOT EXISTS central_bank_speeches (
                        id TEXT PRIMARY KEY,
                        institution TEXT NOT NULL,
                        speaker TEXT NOT NULL,
                        speaker_role TEXT,
                        speech_date TEXT NOT NULL,
                        speech_title TEXT NOT NULL,
                        source_url TEXT,
                        hawkish_dovish_score REAL NOT NULL,
                        tone_label TEXT NOT NULL,
                        key_quote TEXT,
                        balance_sheet_stance TEXT,
                        liquidity_implication TEXT,
                        is_liquidity_provider INTEGER DEFAULT 0,
                        updated_at TEXT NOT NULL
                    );
                """)
                conn.commit()
                logger.info("[StockCompressedStore] SQLite tables verified (OPT-1 through OPT-5).")

    @classmethod
    def get_stock_payload(cls, ticker: str, max_age_days: int = 7) -> Optional[Dict[str, Any]]:
        """Returns the pre-computed full dossier in <10ms without transferring duplicate legacy columns."""
        clean_t = ticker.strip().upper()
        db_url = cls.get_db_url()

        if "postgres" in db_url:
            try:
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            SELECT full_payload_json, is_earnings_season, updated_at, gics_industry
                            FROM stock_payload_cache WHERE ticker = %s;
                        """, (clean_t,))
                        row = cursor.fetchone()
                        if row:
                            full_json, is_earn, updated_raw, ind = row
                            if full_json:
                                return cls._format_payload(
                                    (None, None, None, None, None, None, full_json, is_earn, updated_raw, ind),
                                    clean_t,
                                    max_age_days,
                                )
                            cursor.execute("""
                                SELECT header_strip_json, solvency_matrix_json, hedgeye_pods_json,
                                       historical_12q_json, options_surface_json, forensic_dossier_json,
                                       full_payload_json, is_earnings_season, updated_at, gics_industry
                                FROM stock_payload_cache WHERE ticker = %s;
                            """, (clean_t,))
                            legacy_row = cursor.fetchone()
                            if legacy_row:
                                return cls._format_payload(legacy_row, clean_t, max_age_days)
            except Exception as e:
                logger.debug(f"[StockCompressedStore] Postgres read error for {clean_t}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            if not os.path.exists(db_path):
                return None
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        SELECT full_payload_json, is_earnings_season, updated_at, gics_industry
                        FROM stock_payload_cache WHERE ticker = ?;
                    """, (clean_t,))
                    row = cursor.fetchone()
                    if row:
                        full_json, is_earn, updated_raw, ind = row
                        if full_json:
                            return cls._format_payload(
                                (None, None, None, None, None, None, full_json, is_earn, updated_raw, ind),
                                clean_t,
                                max_age_days,
                            )
                        cursor.execute("""
                            SELECT header_strip_json, solvency_matrix_json, hedgeye_pods_json,
                                   historical_12q_json, options_surface_json, forensic_dossier_json,
                                   full_payload_json, is_earnings_season, updated_at, gics_industry
                            FROM stock_payload_cache WHERE ticker = ?;
                        """, (clean_t,))
                        legacy_row = cursor.fetchone()
                        if legacy_row:
                            return cls._format_payload(legacy_row, clean_t, max_age_days)
            except Exception as e:
                logger.debug(f"[StockCompressedStore] SQLite read error for {clean_t}: {e}")
        return None

    @classmethod
    def save_stock_payload(
        cls,
        ticker: str,
        gics_industry: str,
        payload: Dict[str, Any],
        is_earnings_season: bool = False,
    ):
        """Stores the full analysis into the compressed cache (eliminating 2x duplicate sub-column writes)."""
        clean_t = ticker.strip().upper()
        now_dt = datetime.now(timezone.utc)
        now_str = now_dt.isoformat()

        h_json = "{}"
        s_json = "{}"
        p_json = "{}"
        hist_json = "[]"
        opt_json = "{}"
        dos_json = "{}"
        full_json = _encode_payload(payload)

        db_url = cls.get_db_url()
        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO stock_payload_cache (
                                ticker, gics_industry, header_strip_json, solvency_matrix_json,
                                hedgeye_pods_json, historical_12q_json, options_surface_json,
                                forensic_dossier_json, full_payload_json, is_earnings_season, updated_at
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (ticker) DO UPDATE SET
                                gics_industry = EXCLUDED.gics_industry,
                                header_strip_json = EXCLUDED.header_strip_json,
                                solvency_matrix_json = EXCLUDED.solvency_matrix_json,
                                hedgeye_pods_json = EXCLUDED.hedgeye_pods_json,
                                historical_12q_json = EXCLUDED.historical_12q_json,
                                options_surface_json = EXCLUDED.options_surface_json,
                                forensic_dossier_json = EXCLUDED.forensic_dossier_json,
                                full_payload_json = EXCLUDED.full_payload_json,
                                is_earnings_season = EXCLUDED.is_earnings_season,
                                updated_at = EXCLUDED.updated_at;
                        """, (clean_t, gics_industry, h_json, s_json, p_json, hist_json, opt_json, dos_json, full_json, is_earnings_season, now_dt))
                        conn.commit()
                logger.info(f"[StockCompressedStore] Successfully saved compressed snapshot for {clean_t} into Postgres.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres write error for {clean_t}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO stock_payload_cache (
                            ticker, gics_industry, header_strip_json, solvency_matrix_json,
                            hedgeye_pods_json, historical_12q_json, options_surface_json,
                            forensic_dossier_json, full_payload_json, is_earnings_season, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(ticker) DO UPDATE SET
                            gics_industry = excluded.gics_industry,
                            header_strip_json = excluded.header_strip_json,
                            solvency_matrix_json = excluded.solvency_matrix_json,
                            hedgeye_pods_json = excluded.hedgeye_pods_json,
                            historical_12q_json = excluded.historical_12q_json,
                            options_surface_json = excluded.options_surface_json,
                            forensic_dossier_json = excluded.forensic_dossier_json,
                            full_payload_json = excluded.full_payload_json,
                            is_earnings_season = excluded.is_earnings_season,
                            updated_at = excluded.updated_at;
                    """, (clean_t, gics_industry, h_json, s_json, p_json, hist_json, opt_json, dos_json, full_json, int(is_earnings_season), now_str))
                    conn.commit()
                    logger.info(f"[StockCompressedStore] Successfully saved compressed snapshot for {clean_t} into SQLite.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite write error for {clean_t}: {e}")

    @staticmethod
    def _format_payload(row: tuple, ticker: str, max_age_days: int = 7) -> Dict[str, Any]:
        h_json, s_json, p_json, hist_json, opt_json, dos_json, full_json, is_earn, updated_raw, ind = row
        
        # Check staleness
        is_stale = False
        try:
            if isinstance(updated_raw, datetime):
                age_seconds = (datetime.now(timezone.utc) - updated_raw).total_seconds()
            else:
                updated_dt = datetime.fromisoformat(str(updated_raw).replace("Z", "+00:00"))
                age_seconds = (datetime.now(timezone.utc) - updated_dt).total_seconds()
            is_stale = age_seconds > (max_age_days * 86400)
        except Exception:
            is_stale = False

        # If full payload json was saved, return full dictionary with metadata flags
        if full_json:
            try:
                full_obj = _decode_payload(full_json)
                if isinstance(full_obj, dict):
                    full_obj["cache_hit"] = True
                    full_obj["is_stale"] = is_stale
                    full_obj["cached_at_utc"] = str(updated_raw)
                    full_obj["is_earnings_season"] = bool(is_earn)
                    return full_obj
            except Exception:
                pass

        return {
            "status": "ok",
            "ticker": ticker,
            "gics_industry": ind,
            "cache_hit": True,
            "is_stale": is_stale,
            "cached_at_utc": str(updated_raw),
            "is_earnings_season": bool(is_earn),
            "header_strip": json.loads(h_json) if h_json else {},
            "solvency_matrix": json.loads(s_json) if s_json else {},
            "hedgeye_3_pods": json.loads(p_json) if p_json else {},
            "historical_12q": json.loads(hist_json) if hist_json else [],
            "financial_walk_12q": json.loads(hist_json) if hist_json else [],
            "options_surface": json.loads(opt_json) if opt_json else {},
            "forensic_dossier": json.loads(dos_json) if dos_json else {},
        }

    # =========================================================================
    # OPT-1: 12-Quarter Historical Statements DB Store (stock_12q_walk_cache)
    # =========================================================================
    @classmethod
    def get_12q_walk(cls, ticker: str, max_age_days: int = 90) -> Optional[List[Dict[str, Any]]]:
        """Returns parsed 12Q financial statement walk from database in <10ms."""
        clean_t = ticker.strip().upper()
        now_epoch = int(time.time())
        max_age_sec = max_age_days * 86400
        db_url = cls.get_db_url()

        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("SELECT quarters_payload_json, updated_at FROM stock_12q_walk_cache WHERE ticker = %s;", (clean_t,))
                        row = cursor.fetchone()
                        if row:
                            q_json, upd = row
                            if now_epoch - int(upd) < max_age_sec:
                                return json.loads(q_json)
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres 12Q read error for {clean_t}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("SELECT quarters_payload_json, updated_at FROM stock_12q_walk_cache WHERE ticker = ?;", (clean_t,))
                    row = cursor.fetchone()
                    if row:
                        q_json, upd = row
                        if now_epoch - int(upd) < max_age_sec:
                            return json.loads(q_json)
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite 12Q read error for {clean_t}: {e}")
        return None

    @classmethod
    def save_12q_walk(cls, ticker: str, quarters: List[Dict[str, Any]]) -> None:
        """Persists parsed 12Q financial statements into database."""
        clean_t = ticker.strip().upper()
        if not quarters:
            return
        now_epoch = int(time.time())
        q_json = json.dumps(quarters)
        db_url = cls.get_db_url()

        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO stock_12q_walk_cache (ticker, quarters_payload_json, updated_at)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (ticker) DO UPDATE SET
                                quarters_payload_json = EXCLUDED.quarters_payload_json,
                                updated_at = EXCLUDED.updated_at;
                        """, (clean_t, q_json, now_epoch))
                        conn.commit()
                        logger.info(f"[StockCompressedStore] Persisted 12Q walk for {clean_t} into Postgres.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres 12Q write error for {clean_t}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO stock_12q_walk_cache (ticker, quarters_payload_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT (ticker) DO UPDATE SET
                            quarters_payload_json = excluded.quarters_payload_json,
                            updated_at = excluded.updated_at;
                    """, (clean_t, q_json, now_epoch))
                    conn.commit()
                    logger.info(f"[StockCompressedStore] Persisted 12Q walk for {clean_t} into SQLite.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite 12Q write error for {clean_t}: {e}")

    # =========================================================================
    # OPT-2: Historical Daily News DB Store (stock_daily_news_cache)
    # =========================================================================
    @classmethod
    def get_daily_news_days(cls, ticker: str, dates: List[str]) -> Dict[str, Dict[str, Any]]:
        """Returns static cached daily news breakdowns for completed past trading days."""
        clean_t = ticker.strip().upper()
        results: Dict[str, Dict[str, Any]] = {}
        if not dates:
            return results
        db_url = cls.get_db_url()

        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        placeholders = ",".join(["%s"] * len(dates))
                        sql = f"""
                            SELECT date, day_name, price_action_json, bullet_points_json, tags_json,
                                   catalyst_type, sentiment, articles_count, source
                            FROM stock_daily_news_cache
                            WHERE ticker = %s AND date IN ({placeholders});
                        """
                        cursor.execute(sql, [clean_t] + dates)
                        for r in cursor.fetchall():
                            d_str = str(r[0])
                            results[d_str] = {
                                "date": d_str,
                                "day_name": r[1],
                                "price_action": json.loads(r[2]) if r[2] else {},
                                "bullet_points": json.loads(r[3]) if r[3] else ["No events"],
                                "tags": json.loads(r[4]) if r[4] else [r[5] or "TRADING_SESSION"],
                                "catalyst_type": r[5] or "TRADING_SESSION",
                                "sentiment": r[6] or "NEUTRAL",
                                "articles_count": r[7] or 0,
                                "source": r[8] or "DB_CACHE",
                            }
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres news read error for {clean_t}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    placeholders = ",".join(["?"] * len(dates))
                    sql = f"""
                        SELECT date, day_name, price_action_json, bullet_points_json, tags_json,
                               catalyst_type, sentiment, articles_count, source
                        FROM stock_daily_news_cache
                        WHERE ticker = ? AND date IN ({placeholders});
                    """
                    cursor.execute(sql, [clean_t] + dates)
                    for r in cursor.fetchall():
                        d_str = str(r[0])
                        results[d_str] = {
                            "date": d_str,
                            "day_name": r[1],
                            "price_action": json.loads(r[2]) if r[2] else {},
                            "bullet_points": json.loads(r[3]) if r[3] else ["No events"],
                            "tags": json.loads(r[4]) if r[4] else [r[5] or "TRADING_SESSION"],
                            "catalyst_type": r[5] or "TRADING_SESSION",
                            "sentiment": r[6] or "NEUTRAL",
                            "articles_count": r[7] or 0,
                            "source": r[8] or "DB_CACHE",
                        }
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite news read error for {clean_t}: {e}")

        return results

    @classmethod
    def save_daily_news_day(cls, ticker: str, day_dict: Dict[str, Any]) -> None:
        """Persists a completed trading day's news & price action summary into DB."""
        clean_t = ticker.strip().upper()
        d_str = day_dict.get("date")
        if not d_str:
            return
        now_epoch = int(time.time())
        db_url = cls.get_db_url()

        day_name = day_dict.get("day_name", "")
        pa_json = json.dumps(day_dict.get("price_action", {}))
        bullets_json = json.dumps(day_dict.get("bullet_points", ["No events"]))
        tags_json = json.dumps(day_dict.get("tags", []))
        cat = day_dict.get("catalyst_type", "TRADING_SESSION")
        sent = day_dict.get("sentiment", "NEUTRAL")
        art_count = day_dict.get("articles_count", 0)
        source = day_dict.get("source", "SYNTHESIS")
        # historical_policy.py: past settled daily news rows are strictly append-only (DO NOTHING)
        today_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        is_past_settled = str(d_str)[:10] < today_str

        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        if is_past_settled:
                            cursor.execute("""
                                INSERT INTO stock_daily_news_cache (
                                    ticker, date, day_name, price_action_json, bullet_points_json,
                                    tags_json, catalyst_type, sentiment, articles_count, source, updated_at
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                                ON CONFLICT (ticker, date) DO NOTHING;
                            """, (clean_t, d_str, day_name, pa_json, bullets_json, tags_json, cat, sent, art_count, source, now_epoch))
                        else:
                            cursor.execute("""
                                INSERT INTO stock_daily_news_cache (
                                    ticker, date, day_name, price_action_json, bullet_points_json,
                                    tags_json, catalyst_type, sentiment, articles_count, source, updated_at
                                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                                ON CONFLICT (ticker, date) DO UPDATE SET
                                    day_name = EXCLUDED.day_name,
                                    price_action_json = EXCLUDED.price_action_json,
                                    bullet_points_json = EXCLUDED.bullet_points_json,
                                    tags_json = EXCLUDED.tags_json,
                                    catalyst_type = EXCLUDED.catalyst_type,
                                    sentiment = EXCLUDED.sentiment,
                                    articles_count = EXCLUDED.articles_count,
                                    source = EXCLUDED.source,
                                    updated_at = EXCLUDED.updated_at;
                            """, (clean_t, d_str, day_name, pa_json, bullets_json, tags_json, cat, sent, art_count, source, now_epoch))
                        conn.commit()
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres news write error for {clean_t} {d_str}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    if is_past_settled:
                        cursor.execute("""
                            INSERT OR IGNORE INTO stock_daily_news_cache (
                                ticker, date, day_name, price_action_json, bullet_points_json,
                                tags_json, catalyst_type, sentiment, articles_count, source, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                        """, (clean_t, d_str, day_name, pa_json, bullets_json, tags_json, cat, sent, art_count, source, now_epoch))
                    else:
                        cursor.execute("""
                            INSERT INTO stock_daily_news_cache (
                                ticker, date, day_name, price_action_json, bullet_points_json,
                                tags_json, catalyst_type, sentiment, articles_count, source, updated_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            ON CONFLICT (ticker, date) DO UPDATE SET
                                day_name = excluded.day_name,
                                price_action_json = excluded.price_action_json,
                                bullet_points_json = excluded.bullet_points_json,
                                tags_json = excluded.tags_json,
                                catalyst_type = excluded.catalyst_type,
                                sentiment = excluded.sentiment,
                                articles_count = excluded.articles_count,
                                source = excluded.source,
                                updated_at = excluded.updated_at;
                        """, (clean_t, d_str, day_name, pa_json, bullets_json, tags_json, cat, sent, art_count, source, now_epoch))
                    conn.commit()
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite news write error for {clean_t} {d_str}: {e}")

    # =========================================================================
    # OPT-3: SEC Company Metadata & CIK DB Store (sec_company_metadata)
    # =========================================================================
    @classmethod
    def get_sec_metadata(cls, ticker: str) -> Optional[Dict[str, Any]]:
        """Returns cached SEC entity name, 10-digit CIK, and SIC code/desc (L1 RAM -> DB)."""
        clean_t = ticker.strip().upper()
        with _L1_LOCK:
            hit = _L1_SEC_META.get(clean_t)
            if hit and (time.time() - hit[0]) < 3600:
                return dict(hit[1])

        db_url = cls.get_db_url()
        res_meta: Optional[Dict[str, Any]] = None

        if "postgres" in db_url:
            try:
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            SELECT cik10, entity_name, sic_code, sic_description, gics_sector, gics_industry
                            FROM sec_company_metadata WHERE ticker = %s;
                        """, (clean_t,))
                        row = cursor.fetchone()
                        if row:
                            res_meta = {
                                "cik10": row[0],
                                "entity_name": row[1],
                                "sic_code": row[2],
                                "sic_description": row[3],
                                "gics_sector": row[4],
                                "gics_industry": row[5],
                            }
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres SEC meta read error for {clean_t}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        SELECT cik10, entity_name, sic_code, sic_description, gics_sector, gics_industry
                        FROM sec_company_metadata WHERE ticker = ?;
                    """, (clean_t,))
                    row = cursor.fetchone()
                    if row:
                        res_meta = {
                            "cik10": row[0],
                            "entity_name": row[1],
                            "sic_code": row[2],
                            "sic_description": row[3],
                            "gics_sector": row[4],
                            "gics_industry": row[5],
                        }
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite SEC meta read error for {clean_t}: {e}")

        if res_meta is not None:
            with _L1_LOCK:
                _L1_SEC_META[clean_t] = (time.time(), dict(res_meta))
            return res_meta

        return None

    @classmethod
    def save_sec_metadata(
        cls,
        ticker: str,
        cik10: str,
        entity_name: str,
        sic_code: str = "",
        sic_description: str = "",
        gics_sector: str = "",
        gics_industry: str = "",
    ) -> None:
        """Persists verified SEC EDGAR CIK and classification metadata and updates L1 RAM cache."""
        clean_t = ticker.strip().upper()
        if not cik10:
            return
        with _L1_LOCK:
            _L1_SEC_META[clean_t] = (
                time.time(),
                {
                    "cik10": cik10,
                    "entity_name": entity_name,
                    "sic_code": sic_code,
                    "sic_description": sic_description,
                    "gics_sector": gics_sector,
                    "gics_industry": gics_industry,
                },
            )
        now_epoch = int(time.time())
        db_url = cls.get_db_url()

        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO sec_company_metadata (
                                ticker, cik10, entity_name, sic_code, sic_description, gics_sector, gics_industry, updated_at
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (ticker) DO UPDATE SET
                                cik10 = EXCLUDED.cik10,
                                entity_name = COALESCE(EXCLUDED.entity_name, sec_company_metadata.entity_name),
                                sic_code = COALESCE(EXCLUDED.sic_code, sec_company_metadata.sic_code),
                                sic_description = COALESCE(EXCLUDED.sic_description, sec_company_metadata.sic_description),
                                gics_sector = COALESCE(EXCLUDED.gics_sector, sec_company_metadata.gics_sector),
                                gics_industry = COALESCE(EXCLUDED.gics_industry, sec_company_metadata.gics_industry),
                                updated_at = EXCLUDED.updated_at;
                        """, (clean_t, cik10, entity_name, sic_code, sic_description, gics_sector, gics_industry, now_epoch))
                        conn.commit()
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres SEC meta write error for {clean_t}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO sec_company_metadata (
                            ticker, cik10, entity_name, sic_code, sic_description, gics_sector, gics_industry, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (ticker) DO UPDATE SET
                            cik10 = excluded.cik10,
                            entity_name = coalesce(excluded.entity_name, sec_company_metadata.entity_name),
                            sic_code = coalesce(excluded.sic_code, sec_company_metadata.sic_code),
                            sic_description = coalesce(excluded.sic_description, sec_company_metadata.sic_description),
                            gics_sector = coalesce(excluded.gics_sector, sec_company_metadata.gics_sector),
                            gics_industry = coalesce(excluded.gics_industry, sec_company_metadata.gics_industry),
                            updated_at = excluded.updated_at;
                    """, (clean_t, cik10, entity_name, sic_code, sic_description, gics_sector, gics_industry, now_epoch))
                    conn.commit()
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite SEC meta write error for {clean_t}: {e}")

    # =========================================================================
    # OPT-5: Options Microstructure Snapshot DB Store (options_microstructure)
    # =========================================================================
    @classmethod
    def save_options_microstructure(cls, ticker: str, date_str: str, data: Dict[str, Any]) -> None:
        """Stores daily options microstructure snapshot (GEX, walls, skew) into database."""
        clean_t = ticker.strip().upper()
        if not date_str:
            return
        db_url = cls.get_db_url()

        def _to_py_float(val):
            if val is None:
                return None
            try:
                f = float(val)
                return None if (math.isnan(f) or math.isinf(f)) else f
            except Exception:
                return None

        total_gex = _to_py_float(data.get("total_gex") or data.get("net_gamma_usd_m"))
        call_wall = _to_py_float(data.get("call_wall"))
        put_wall = _to_py_float(data.get("put_wall"))
        flip_level = _to_py_float(data.get("gamma_flip_level") or data.get("vol_trigger"))
        skew = _to_py_float(data.get("skew_25d"))
        pc_ratio = _to_py_float(data.get("put_call_vol_ratio") or data.get("p_c_ratio"))
        zero_dte = _to_py_float(data.get("zero_dte_heat_ratio"))
        crowding = _to_py_float(data.get("crowding_z"))

        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO options_microstructure (
                                ticker, date, total_gex, zero_dte_heat_ratio, gamma_flip_level,
                                call_wall, put_wall, skew_25d, put_call_vol_ratio, crowding_z
                            ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (ticker, date) DO UPDATE SET
                                total_gex = COALESCE(EXCLUDED.total_gex, options_microstructure.total_gex),
                                zero_dte_heat_ratio = COALESCE(EXCLUDED.zero_dte_heat_ratio, options_microstructure.zero_dte_heat_ratio),
                                gamma_flip_level = COALESCE(EXCLUDED.gamma_flip_level, options_microstructure.gamma_flip_level),
                                call_wall = COALESCE(EXCLUDED.call_wall, options_microstructure.call_wall),
                                put_wall = COALESCE(EXCLUDED.put_wall, options_microstructure.put_wall),
                                skew_25d = COALESCE(EXCLUDED.skew_25d, options_microstructure.skew_25d),
                                put_call_vol_ratio = COALESCE(EXCLUDED.put_call_vol_ratio, options_microstructure.put_call_vol_ratio),
                                crowding_z = COALESCE(EXCLUDED.crowding_z, options_microstructure.crowding_z);
                        """, (clean_t, date_str, total_gex, zero_dte, flip_level, call_wall, put_wall, skew, pc_ratio, crowding))
                        conn.commit()
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres options microstructure write error for {clean_t}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO options_microstructure (
                            ticker, date, total_gex, zero_dte_heat_ratio, gamma_flip_level,
                            call_wall, put_wall, skew_25d, put_call_vol_ratio, crowding_z
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (ticker, date) DO UPDATE SET
                            total_gex = coalesce(excluded.total_gex, options_microstructure.total_gex),
                            zero_dte_heat_ratio = coalesce(excluded.zero_dte_heat_ratio, options_microstructure.zero_dte_heat_ratio),
                            gamma_flip_level = coalesce(excluded.gamma_flip_level, options_microstructure.gamma_flip_level),
                            call_wall = coalesce(excluded.call_wall, options_microstructure.call_wall),
                            put_wall = coalesce(excluded.put_wall, options_microstructure.put_wall),
                            skew_25d = coalesce(excluded.skew_25d, options_microstructure.skew_25d),
                            put_call_vol_ratio = coalesce(excluded.put_call_vol_ratio, options_microstructure.put_call_vol_ratio),
                            crowding_z = coalesce(excluded.crowding_z, options_microstructure.crowding_z);
                    """, (clean_t, date_str, total_gex, zero_dte, flip_level, call_wall, put_wall, skew, pc_ratio, crowding))
                    conn.commit()
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite options microstructure write error for {clean_t}: {e}")

    @classmethod
    def get_latest_options_microstructure(cls, ticker: str) -> Optional[Dict[str, Any]]:
        """Retrieves most recent options snapshot from database."""
        clean_t = ticker.strip().upper()
        db_url = cls.get_db_url()

        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            SELECT date, total_gex, zero_dte_heat_ratio, gamma_flip_level,
                                   call_wall, put_wall, skew_25d, put_call_vol_ratio, crowding_z
                            FROM options_microstructure WHERE ticker = %s ORDER BY date DESC LIMIT 1;
                        """, (clean_t,))
                        row = cursor.fetchone()
                        if row:
                            return {
                                "date": str(row[0]),
                                "total_gex": row[1],
                                "zero_dte_heat_ratio": row[2],
                                "gamma_flip_level": row[3],
                                "call_wall": row[4],
                                "put_wall": row[5],
                                "skew_25d": row[6],
                                "put_call_vol_ratio": row[7],
                                "crowding_z": row[8],
                            }
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres options read error for {clean_t}: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        SELECT date, total_gex, zero_dte_heat_ratio, gamma_flip_level,
                               call_wall, put_wall, skew_25d, put_call_vol_ratio, crowding_z
                        FROM options_microstructure WHERE ticker = ? ORDER BY date DESC LIMIT 1;
                    """, (clean_t,))
                    row = cursor.fetchone()
                    if row:
                        return {
                            "date": str(row[0]),
                            "total_gex": row[1],
                            "zero_dte_heat_ratio": row[2],
                            "gamma_flip_level": row[3],
                            "call_wall": row[4],
                            "put_wall": row[5],
                            "skew_25d": row[6],
                            "put_call_vol_ratio": row[7],
                            "crowding_z": row[8],
                        }
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite options read error for {clean_t}: {e}")

        return None

    # =========================================================================
    # OPT-6: Macro Liquidity & Multi-Horizon Allocation DB Cache (macro_liquidity_cache)
    # =========================================================================
    @classmethod
    def _l1_get(cls, cache_key: str, max_age_seconds: int) -> Optional[Dict[str, Any]]:
        with _L1_LOCK:
            hit = _L1_MACRO_CACHE.get(cache_key)
            if not hit:
                return None
            db_upd_ts, cached_obj = hit
            age_sec = max(0.0, time.time() - db_upd_ts)
            if age_sec < max_age_seconds:
                out = dict(cached_obj)
                out["_cache_hit"] = True
                out["_cached_age_seconds"] = round(age_sec, 1)
                return out
        return None

    @classmethod
    def _l1_set(cls, cache_key: str, db_upd_ts: float, clean_obj: Dict[str, Any]) -> None:
        with _L1_LOCK:
            if len(_L1_MACRO_CACHE) >= 128 and cache_key not in _L1_MACRO_CACHE:
                oldest_k = min(_L1_MACRO_CACHE.items(), key=lambda kv: kv[1][0])[0]
                _L1_MACRO_CACHE.pop(oldest_k, None)
            _L1_MACRO_CACHE[cache_key] = (db_upd_ts, clean_obj)

    @classmethod
    def get_macro_liquidity_payload(cls, cache_key: str = "full_liquidity_allocation", max_age_seconds: int = 900) -> Optional[Dict[str, Any]]:
        """Returns pre-computed synthesized macro liquidity payload (L1 RAM -> ZLIB Neon/SQLite w/ SQL-side TTL)."""
        l1_hit = cls._l1_get(cache_key, max_age_seconds)
        if l1_hit is not None:
            return l1_hit

        db_url = cls.get_db_url()
        now_dt = datetime.now(timezone.utc)
        ttl_secs = max(0, int(max_age_seconds))

        if "postgres" in db_url:
            try:
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute(
                            """
                            SELECT payload_json, updated_at
                            FROM macro_liquidity_cache
                            WHERE cache_key = %s
                              AND updated_at >= NOW() - (%s * INTERVAL '1 second');
                            """,
                            (cache_key, ttl_secs),
                        )
                        row = cursor.fetchone()
                        if row:
                            payload_raw, updated_at = row
                            age_sec = max(0.0, (now_dt - updated_at).total_seconds())
                            data = _decode_payload(payload_raw)
                            if isinstance(data, dict):
                                cls._l1_set(cache_key, updated_at.timestamp(), data)
                                out = dict(data)
                                out["_cache_hit"] = True
                                out["_cached_age_seconds"] = round(age_sec, 1)
                                return out
                            return data
            except Exception as e:
                logger.debug(f"[StockCompressedStore] Postgres macro liquidity cache read note: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("SELECT payload_json, updated_at FROM macro_liquidity_cache WHERE cache_key = ?;", (cache_key,))
                    row = cursor.fetchone()
                    if row:
                        payload_raw, updated_at_str = row
                        upd_dt = datetime.fromisoformat(str(updated_at_str).replace("Z", "+00:00"))
                        age_sec = max(0.0, (now_dt - upd_dt).total_seconds())
                        if age_sec < ttl_secs:
                            data = _decode_payload(payload_raw)
                            if isinstance(data, dict):
                                cls._l1_set(cache_key, upd_dt.timestamp(), data)
                                out = dict(data)
                                out["_cache_hit"] = True
                                out["_cached_age_seconds"] = round(age_sec, 1)
                                return out
                            return data
            except Exception as e:
                logger.debug(f"[StockCompressedStore] SQLite macro liquidity cache read note: {e}")

        return None

    @classmethod
    def get_macro_liquidity_payloads_batch(cls, keys_max_age: Any) -> Dict[str, Dict[str, Any]]:
        """Batch-fetches multiple macro_liquidity_cache keys using L1 RAM first + SQL-side TTL filtering on Neon."""
        if not keys_max_age:
            return {}
        if not isinstance(keys_max_age, dict):
            keys_max_age = dict(keys_max_age)

        out: Dict[str, Dict[str, Any]] = {}
        missing_keys: List[str] = []
        missing_ttls: List[int] = []

        for k, ttl in keys_max_age.items():
            ttl_i = max(0, int(ttl or 900))
            hit = cls._l1_get(k, ttl_i)
            if hit is not None:
                out[k] = hit
            else:
                missing_keys.append(k)
                missing_ttls.append(ttl_i)

        if not missing_keys:
            return out

        db_url = cls.get_db_url()
        now_dt = datetime.now(timezone.utc)

        if "postgres" in db_url:
            try:
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute(
                            """
                            SELECT m.cache_key, m.payload_json, m.updated_at
                            FROM macro_liquidity_cache m
                            JOIN (SELECT unnest(%s::text[]) AS k, unnest(%s::bigint[]) AS ttl) t
                              ON m.cache_key = t.k
                            WHERE m.updated_at >= NOW() - (t.ttl * INTERVAL '1 second');
                            """,
                            (missing_keys, missing_ttls),
                        )
                        for k, payload_raw, updated_at in cursor.fetchall():
                            age_sec = max(0.0, (now_dt - updated_at).total_seconds())
                            data = _decode_payload(payload_raw)
                            if isinstance(data, dict):
                                cls._l1_set(k, updated_at.timestamp(), data)
                                copy_d = dict(data)
                                copy_d["_cache_hit"] = True
                                copy_d["_cached_age_seconds"] = round(age_sec, 1)
                                out[k] = copy_d
                            else:
                                out[k] = data
            except Exception as e:
                logger.debug(f"[StockCompressedStore] Postgres batch cache read notice: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                placeholders = ",".join("?" for _ in missing_keys)
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        f"SELECT cache_key, payload_json, updated_at FROM macro_liquidity_cache WHERE cache_key IN ({placeholders});",
                        tuple(missing_keys),
                    )
                    for k, payload_raw, updated_at_str in cursor.fetchall():
                        max_age = keys_max_age.get(k, 900)
                        upd_dt = datetime.fromisoformat(str(updated_at_str).replace("Z", "+00:00"))
                        age_sec = max(0.0, (now_dt - upd_dt).total_seconds())
                        if age_sec < max_age:
                            data = _decode_payload(payload_raw)
                            if isinstance(data, dict):
                                cls._l1_set(k, upd_dt.timestamp(), data)
                                copy_d = dict(data)
                                copy_d["_cache_hit"] = True
                                copy_d["_cached_age_seconds"] = round(age_sec, 1)
                                out[k] = copy_d
                            else:
                                out[k] = data
            except Exception as e:
                logger.debug(f"[StockCompressedStore] SQLite batch cache read notice: {e}")

        return out

    @classmethod
    def save_macro_liquidity_payload(
        cls,
        cache_key: str,
        payload: Dict[str, Any],
        skip_if_unchanged_within_sec: int = 1800,
    ) -> None:
        """Persists ZLIB-compressed macro liquidity payload into database and L1 RAM cache."""
        db_url = cls.get_db_url()
        now_dt = datetime.now(timezone.utc)
        now_ts = now_dt.timestamp()
        now_iso = now_dt.isoformat()
        payload_copy = dict(payload)
        payload_copy.pop("_cache_hit", None)
        payload_copy.pop("_cached_age_seconds", None)

        sem_hash = compute_semantic_hash(payload_copy) if compute_semantic_hash else None
        if skip_if_unchanged_within_sec > 0 and sem_hash:
            with _L1_LOCK:
                prev_entry = _L1_MACRO_HASHES.get(cache_key)
            if prev_entry:
                prev_ts, prev_hash = prev_entry
                if prev_hash == sem_hash and (now_ts - prev_ts) < skip_if_unchanged_within_sec:
                    cls._l1_set(cache_key, now_ts, payload_copy)
                    logger.debug(
                        f"[StockCompressedStore] Skipped identical DB write for {cache_key} "
                        f"(unchanged within {skip_if_unchanged_within_sec}s)."
                    )
                    return

        cls._l1_set(cache_key, now_ts, payload_copy)
        p_json = _encode_payload(payload_copy)

        if "postgres" in db_url:
            try:
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        cursor.execute("""
                            INSERT INTO macro_liquidity_cache (cache_key, payload_json, updated_at)
                            VALUES (%s, %s, %s)
                            ON CONFLICT (cache_key) DO UPDATE SET
                                payload_json = EXCLUDED.payload_json,
                                updated_at = EXCLUDED.updated_at;
                        """, (cache_key, p_json, now_dt))
                        conn.commit()
                        if sem_hash:
                            with _L1_LOCK:
                                _L1_MACRO_HASHES[cache_key] = (now_ts, sem_hash)
                        logger.info(f"[StockCompressedStore] Saved ZLIB macro liquidity snapshot ({cache_key}, {len(p_json)/1024:.1f}KB) into Postgres.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres macro liquidity write error: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute("""
                        INSERT INTO macro_liquidity_cache (cache_key, payload_json, updated_at)
                        VALUES (?, ?, ?)
                        ON CONFLICT (cache_key) DO UPDATE SET
                            payload_json = excluded.payload_json,
                            updated_at = excluded.updated_at;
                    """, (cache_key, p_json, now_iso))
                    conn.commit()
                    if sem_hash:
                        with _L1_LOCK:
                            _L1_MACRO_HASHES[cache_key] = (now_ts, sem_hash)
                    logger.info(f"[StockCompressedStore] Saved ZLIB macro liquidity snapshot ({cache_key}) into SQLite.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite macro liquidity write error: {e}")

    @classmethod
    def save_global_grid_records_bulk(cls, records: List[Dict[str, Any]]) -> None:
        """Persists historical global GRID records into Postgres or SQLite in batch."""
        if not records:
            return
        db_url = cls.get_db_url()
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()

        def _to_float(v):
            if v is None:
                return None
            try:
                f = float(v)
                return None if (math.isnan(f) or math.isinf(f)) else round(f, 4)
            except Exception:
                return None

        def _to_int(v):
            if v is None:
                return None
            try:
                return int(round(float(v)))
            except Exception:
                return None

        prepared_pg = []
        prepared_sqlite = []
        for r in records:
            c = str(r.get("country", "")).strip()
            tk = str(r.get("ticker", "")).strip()
            period = str(r.get("period", "")).strip()
            freq = str(r.get("frequency", "QUARTERLY")).strip().upper()
            region = str(r.get("region", "Global")).strip()
            g_yoy = _to_float(r.get("gdp_yoy"))
            g_roc = _to_int(r.get("gdp_roc_bps"))
            i_yoy = _to_float(r.get("inflation_yoy"))
            i_roc = _to_int(r.get("inf_roc_bps"))
            regime = str(r.get("regime", "DEFLATION (D)")).strip()
            quad = str(r.get("quad", "QUAD_4")).strip()
            grid_zero = bool(r.get("grid_zero", False))
            eq_ret = _to_float(r.get("equity_ret_pct"))
            bd_ret = _to_float(r.get("bonds_ret_pct"))
            cmd_ret = _to_float(r.get("commodities_ret_pct"))
            fx_ret = _to_float(r.get("fx_ret_pct"))
            is_anomaly = bool(r.get("is_anomaly", False))
            anom_title = str(r.get("anomaly_title") or "").strip() or None
            challenge = str(r.get("challenge_details") or "").strip() or None

            prepared_pg.append((
                c, tk, period, freq, region, g_yoy, g_roc, i_yoy, i_roc,
                regime, quad, grid_zero, eq_ret, bd_ret, cmd_ret, fx_ret,
                is_anomaly, anom_title, challenge, now_dt
            ))
            prepared_sqlite.append((
                c, tk, period, freq, region, g_yoy, g_roc, i_yoy, i_roc,
                regime, quad, 1 if grid_zero else 0, eq_ret, bd_ret, cmd_ret, fx_ret,
                1 if is_anomaly else 0, anom_title, challenge, now_iso
            ))

        if "postgres" in db_url:
            try:
                import psycopg2
                from psycopg2.extras import execute_values
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        insert_query = """
                            INSERT INTO global_grid_historical_records (
                                country, ticker, period, frequency, region,
                                gdp_yoy, gdp_roc_bps, inflation_yoy, inf_roc_bps,
                                regime, quad, grid_zero, equity_ret_pct, bonds_ret_pct,
                                commodities_ret_pct, fx_ret_pct, is_anomaly, anomaly_title,
                                challenge_details, updated_at
                            ) VALUES %s
                            ON CONFLICT (country, period) DO UPDATE SET
                                ticker = EXCLUDED.ticker,
                                frequency = EXCLUDED.frequency,
                                region = EXCLUDED.region,
                                gdp_yoy = EXCLUDED.gdp_yoy,
                                gdp_roc_bps = EXCLUDED.gdp_roc_bps,
                                inflation_yoy = EXCLUDED.inflation_yoy,
                                inf_roc_bps = EXCLUDED.inf_roc_bps,
                                regime = EXCLUDED.regime,
                                quad = EXCLUDED.quad,
                                grid_zero = EXCLUDED.grid_zero,
                                equity_ret_pct = EXCLUDED.equity_ret_pct,
                                bonds_ret_pct = EXCLUDED.bonds_ret_pct,
                                commodities_ret_pct = EXCLUDED.commodities_ret_pct,
                                fx_ret_pct = EXCLUDED.fx_ret_pct,
                                is_anomaly = EXCLUDED.is_anomaly,
                                anomaly_title = EXCLUDED.anomaly_title,
                                challenge_details = EXCLUDED.challenge_details,
                                updated_at = EXCLUDED.updated_at;
                        """
                        execute_values(cursor, insert_query, prepared_pg)
                        conn.commit()
                        logger.info(f"[StockCompressedStore] Persisted {len(prepared_pg)} global GRID historical records to Postgres.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres bulk global GRID write error: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.executemany("""
                        INSERT INTO global_grid_historical_records (
                            country, ticker, period, frequency, region,
                            gdp_yoy, gdp_roc_bps, inflation_yoy, inf_roc_bps,
                            regime, quad, grid_zero, equity_ret_pct, bonds_ret_pct,
                            commodities_ret_pct, fx_ret_pct, is_anomaly, anomaly_title,
                            challenge_details, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (country, period) DO UPDATE SET
                            ticker = excluded.ticker,
                            frequency = excluded.frequency,
                            region = excluded.region,
                            gdp_yoy = excluded.gdp_yoy,
                            gdp_roc_bps = excluded.gdp_roc_bps,
                            inflation_yoy = excluded.inflation_yoy,
                            inf_roc_bps = excluded.inf_roc_bps,
                            regime = excluded.regime,
                            quad = excluded.quad,
                            grid_zero = excluded.grid_zero,
                            equity_ret_pct = excluded.equity_ret_pct,
                            bonds_ret_pct = excluded.bonds_ret_pct,
                            commodities_ret_pct = excluded.commodities_ret_pct,
                            fx_ret_pct = excluded.fx_ret_pct,
                            is_anomaly = excluded.is_anomaly,
                            anomaly_title = excluded.anomaly_title,
                            challenge_details = excluded.challenge_details,
                            updated_at = excluded.updated_at;
                    """, prepared_sqlite)
                    conn.commit()
                    logger.info(f"[StockCompressedStore] Persisted {len(prepared_sqlite)} global GRID historical records to SQLite.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite bulk global GRID write error: {e}")

    @classmethod
    def get_global_grid_records(
        cls,
        country: Optional[str] = None,
        frequency: Optional[str] = None,
        is_anomaly: Optional[bool] = None,
        limit: int = 2000
    ) -> List[Dict[str, Any]]:
        """Retrieves historical GRID records with optional filtering."""
        db_url = cls.get_db_url()
        results = []

        where_clauses = []
        params = []
        if country:
            where_clauses.append("LOWER(country) = LOWER(%s)" if "postgres" in db_url else "LOWER(country) = LOWER(?)")
            params.append(country)
        if frequency:
            where_clauses.append("UPPER(frequency) = UPPER(%s)" if "postgres" in db_url else "UPPER(frequency) = UPPER(?)")
            params.append(frequency)
        if is_anomaly is not None:
            where_clauses.append("is_anomaly = %s" if "postgres" in db_url else "is_anomaly = ?")
            params.append(bool(is_anomaly) if "postgres" in db_url else (1 if is_anomaly else 0))

        where_str = f"WHERE {' AND '.join(where_clauses)}" if where_clauses else ""

        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        query = f"""
                            SELECT country, ticker, period, frequency, region,
                                   gdp_yoy, gdp_roc_bps, inflation_yoy, inf_roc_bps,
                                   regime, quad, grid_zero, equity_ret_pct, bonds_ret_pct,
                                   commodities_ret_pct, fx_ret_pct, is_anomaly, anomaly_title,
                                   challenge_details, updated_at
                            FROM global_grid_historical_records
                            {where_str}
                            ORDER BY period DESC, country ASC
                            LIMIT {limit};
                        """
                        cursor.execute(query, tuple(params))
                        cols = [
                            "country", "ticker", "period", "frequency", "region",
                            "gdp_yoy", "gdp_roc_bps", "inflation_yoy", "inf_roc_bps",
                            "regime", "quad", "grid_zero", "equity_ret_pct", "bonds_ret_pct",
                            "commodities_ret_pct", "fx_ret_pct", "is_anomaly", "anomaly_title",
                            "challenge_details", "updated_at"
                        ]
                        for row in cursor.fetchall():
                            item = dict(zip(cols, row))
                            if item["updated_at"]:
                                item["updated_at"] = str(item["updated_at"])
                            results.append(item)
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres get_global_grid_records error: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    query = f"""
                        SELECT country, ticker, period, frequency, region,
                               gdp_yoy, gdp_roc_bps, inflation_yoy, inf_roc_bps,
                               regime, quad, grid_zero, equity_ret_pct, bonds_ret_pct,
                               commodities_ret_pct, fx_ret_pct, is_anomaly, anomaly_title,
                               challenge_details, updated_at
                        FROM global_grid_historical_records
                        {where_str}
                        ORDER BY period DESC, country ASC
                        LIMIT {limit};
                    """
                    cursor.execute(query, tuple(params))
                    cols = [
                        "country", "ticker", "period", "frequency", "region",
                        "gdp_yoy", "gdp_roc_bps", "inflation_yoy", "inf_roc_bps",
                        "regime", "quad", "grid_zero", "equity_ret_pct", "bonds_ret_pct",
                        "commodities_ret_pct", "fx_ret_pct", "is_anomaly", "anomaly_title",
                        "challenge_details", "updated_at"
                    ]
                    for row in cursor.fetchall():
                        item = dict(zip(cols, row))
                        item["grid_zero"] = bool(item["grid_zero"])
                        item["is_anomaly"] = bool(item["is_anomaly"])
                        results.append(item)
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite get_global_grid_records error: {e}")

        return results

    @classmethod
    def save_global_grid_forecasts_bulk(cls, forecasts: List[Dict[str, Any]]) -> None:
        """Persists 4-quarter forward regime forecasts into Postgres or SQLite in batch."""
        if not forecasts:
            return
        db_url = cls.get_db_url()
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()

        def _to_float(v):
            if v is None:
                return None
            try:
                f = float(v)
                return None if (math.isnan(f) or math.isinf(f)) else round(f, 4)
            except Exception:
                return None

        def _to_int(v):
            if v is None:
                return None
            try:
                return int(round(float(v)))
            except Exception:
                return None

        prepared_pg = []
        prepared_sqlite = []
        for f in forecasts:
            c = str(f.get("country", "")).strip()
            tk = str(f.get("ticker", "")).strip()
            f_period = str(f.get("forward_period", "")).strip()
            h_steps = _to_int(f.get("horizon_steps")) or 1
            g_yoy = _to_float(f.get("projected_gdp_yoy"))
            g_roc = _to_int(f.get("projected_gdp_roc_bps"))
            i_yoy = _to_float(f.get("projected_inf_yoy"))
            i_roc = _to_int(f.get("projected_inf_roc_bps"))
            regime = str(f.get("projected_regime", "DEFLATION (D)")).strip()
            quad = str(f.get("projected_quad", "QUAD_4")).strip()
            conf = _to_float(f.get("confidence_pct")) or 70.0
            drivers = str(f.get("leading_drivers") or "").strip() or None
            implication = str(f.get("asset_implication") or "").strip() or None

            prepared_pg.append((
                c, tk, f_period, h_steps, g_yoy, g_roc, i_yoy, i_roc,
                regime, quad, conf, drivers, implication, now_dt
            ))
            prepared_sqlite.append((
                c, tk, f_period, h_steps, g_yoy, g_roc, i_yoy, i_roc,
                regime, quad, conf, drivers, implication, now_iso
            ))

        if "postgres" in db_url:
            try:
                import psycopg2
                from psycopg2.extras import execute_values
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        insert_query = """
                            INSERT INTO global_grid_forward_forecasts (
                                country, ticker, forward_period, horizon_steps,
                                projected_gdp_yoy, projected_gdp_roc_bps,
                                projected_inf_yoy, projected_inf_roc_bps,
                                projected_regime, projected_quad, confidence_pct,
                                leading_drivers, asset_implication, updated_at
                            ) VALUES %s
                            ON CONFLICT (country, forward_period) DO UPDATE SET
                                ticker = EXCLUDED.ticker,
                                horizon_steps = EXCLUDED.horizon_steps,
                                projected_gdp_yoy = EXCLUDED.projected_gdp_yoy,
                                projected_gdp_roc_bps = EXCLUDED.projected_gdp_roc_bps,
                                projected_inf_yoy = EXCLUDED.projected_inf_yoy,
                                projected_inf_roc_bps = EXCLUDED.projected_inf_roc_bps,
                                projected_regime = EXCLUDED.projected_regime,
                                projected_quad = EXCLUDED.projected_quad,
                                confidence_pct = EXCLUDED.confidence_pct,
                                leading_drivers = EXCLUDED.leading_drivers,
                                asset_implication = EXCLUDED.asset_implication,
                                updated_at = EXCLUDED.updated_at;
                        """
                        execute_values(cursor, insert_query, prepared_pg)
                        conn.commit()
                        logger.info(f"[StockCompressedStore] Persisted {len(prepared_pg)} forward GRID forecasts to Postgres.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres forward GRID forecasts write error: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    cursor.executemany("""
                        INSERT INTO global_grid_forward_forecasts (
                            country, ticker, forward_period, horizon_steps,
                            projected_gdp_yoy, projected_gdp_roc_bps,
                            projected_inf_yoy, projected_inf_roc_bps,
                            projected_regime, projected_quad, confidence_pct,
                            leading_drivers, asset_implication, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT (country, forward_period) DO UPDATE SET
                            ticker = excluded.ticker,
                            horizon_steps = excluded.horizon_steps,
                            projected_gdp_yoy = excluded.projected_gdp_yoy,
                            projected_gdp_roc_bps = excluded.projected_gdp_roc_bps,
                            projected_inf_yoy = excluded.projected_inf_yoy,
                            projected_inf_roc_bps = excluded.projected_inf_roc_bps,
                            projected_regime = excluded.projected_regime,
                            projected_quad = excluded.projected_quad,
                            confidence_pct = excluded.confidence_pct,
                            leading_drivers = excluded.leading_drivers,
                            asset_implication = excluded.asset_implication,
                            updated_at = excluded.updated_at;
                    """, prepared_sqlite)
                    conn.commit()
                    logger.info(f"[StockCompressedStore] Persisted {len(prepared_sqlite)} forward GRID forecasts to SQLite.")
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite forward GRID forecasts write error: {e}")

    @classmethod
    def get_global_grid_forecasts(cls, country: Optional[str] = None) -> List[Dict[str, Any]]:
        """Retrieves 4-quarter forward forecasts from Postgres or SQLite."""
        db_url = cls.get_db_url()
        results = []
        where_clause = "WHERE LOWER(country) = LOWER(%s)" if country and "postgres" in db_url else (
            "WHERE LOWER(country) = LOWER(?)" if country else ""
        )
        params = (country,) if country else ()

        if "postgres" in db_url:
            try:
                import psycopg2
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        query = f"""
                            SELECT country, ticker, forward_period, horizon_steps,
                                   projected_gdp_yoy, projected_gdp_roc_bps,
                                   projected_inf_yoy, projected_inf_roc_bps,
                                   projected_regime, projected_quad, confidence_pct,
                                   leading_drivers, asset_implication, updated_at
                            FROM global_grid_forward_forecasts
                            {where_clause}
                            ORDER BY horizon_steps ASC, country ASC;
                        """
                        cursor.execute(query, params)
                        cols = [
                            "country", "ticker", "forward_period", "horizon_steps",
                            "projected_gdp_yoy", "projected_gdp_roc_bps",
                            "projected_inf_yoy", "projected_inf_roc_bps",
                            "projected_regime", "projected_quad", "confidence_pct",
                            "leading_drivers", "asset_implication", "updated_at"
                        ]
                        for row in cursor.fetchall():
                            item = dict(zip(cols, row))
                            if item["updated_at"]:
                                item["updated_at"] = str(item["updated_at"])
                            results.append(item)
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres get_global_grid_forecasts error: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    query = f"""
                        SELECT country, ticker, forward_period, horizon_steps,
                               projected_gdp_yoy, projected_gdp_roc_bps,
                               projected_inf_yoy, projected_inf_roc_bps,
                               projected_regime, projected_quad, confidence_pct,
                               leading_drivers, asset_implication, updated_at
                        FROM global_grid_forward_forecasts
                        {where_clause}
                        ORDER BY horizon_steps ASC, country ASC;
                    """
                    cursor.execute(query, params)
                    cols = [
                        "country", "ticker", "forward_period", "horizon_steps",
                        "projected_gdp_yoy", "projected_gdp_roc_bps",
                        "projected_inf_yoy", "projected_inf_roc_bps",
                        "projected_regime", "projected_quad", "confidence_pct",
                        "leading_drivers", "asset_implication", "updated_at"
                    ]
                    for row in cursor.fetchall():
                        item = dict(zip(cols, row))
                        results.append(item)
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite get_global_grid_forecasts error: {e}")

        return results

    @classmethod
    def save_central_bank_speeches_bulk(cls, speeches: List[Dict[str, Any]]):
        """Bulk upserts central bank speech sentiment records into Postgres or SQLite."""
        if not speeches:
            return
        db_url = cls.get_db_url()
        now_dt = datetime.now(timezone.utc)

        if "postgres" in db_url:
            try:
                import psycopg2
                from psycopg2.extras import execute_values
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor() as cursor:
                        query = """
                            INSERT INTO central_bank_speeches (
                                id, institution, speaker, speaker_role, speech_date,
                                speech_title, source_url, hawkish_dovish_score, tone_label,
                                key_quote, balance_sheet_stance, liquidity_implication,
                                is_liquidity_provider, updated_at
                            ) VALUES %s
                            ON CONFLICT (id) DO UPDATE SET
                                institution = EXCLUDED.institution,
                                speaker = EXCLUDED.speaker,
                                speaker_role = EXCLUDED.speaker_role,
                                speech_date = EXCLUDED.speech_date,
                                speech_title = EXCLUDED.speech_title,
                                source_url = EXCLUDED.source_url,
                                hawkish_dovish_score = EXCLUDED.hawkish_dovish_score,
                                tone_label = EXCLUDED.tone_label,
                                key_quote = EXCLUDED.key_quote,
                                balance_sheet_stance = EXCLUDED.balance_sheet_stance,
                                liquidity_implication = EXCLUDED.liquidity_implication,
                                is_liquidity_provider = EXCLUDED.is_liquidity_provider,
                                updated_at = EXCLUDED.updated_at;
                        """
                        tuples = [
                            (
                                s["id"],
                                s["institution"],
                                s["speaker"],
                                s.get("speaker_role", ""),
                                s["speech_date"],
                                s["speech_title"],
                                s.get("source_url", ""),
                                float(s.get("hawkish_dovish_score", 0.0)),
                                s.get("tone_label", "NEUTRAL"),
                                s.get("key_quote", ""),
                                s.get("balance_sheet_stance", "NEUTRAL"),
                                s.get("liquidity_implication", ""),
                                bool(s.get("is_liquidity_provider", False)),
                                now_dt,
                            )
                            for s in speeches
                        ]
                        execute_values(cursor, query, tuples)
                        conn.commit()
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres save_central_bank_speeches_bulk error: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    query = """
                        INSERT OR REPLACE INTO central_bank_speeches (
                            id, institution, speaker, speaker_role, speech_date,
                            speech_title, source_url, hawkish_dovish_score, tone_label,
                            key_quote, balance_sheet_stance, liquidity_implication,
                            is_liquidity_provider, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """
                    now_iso = now_dt.isoformat()
                    tuples = [
                        (
                            s["id"],
                            s["institution"],
                            s["speaker"],
                            s.get("speaker_role", ""),
                            s["speech_date"],
                            s["speech_title"],
                            s.get("source_url", ""),
                            float(s.get("hawkish_dovish_score", 0.0)),
                            s.get("tone_label", "NEUTRAL"),
                            s.get("key_quote", ""),
                            s.get("balance_sheet_stance", "NEUTRAL"),
                            s.get("liquidity_implication", ""),
                            1 if s.get("is_liquidity_provider") else 0,
                            now_iso,
                        )
                        for s in speeches
                    ]
                    cursor.executemany(query, tuples)
                    conn.commit()
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite save_central_bank_speeches_bulk error: {e}")

    @classmethod
    def get_central_bank_speeches(cls, limit: int = 100, institution: Optional[str] = None) -> List[Dict[str, Any]]:
        """Queries stored central bank speech records from Postgres or SQLite."""
        results: List[Dict[str, Any]] = []
        db_url = cls.get_db_url()

        where_clause = ""
        params: List[Any] = []
        if institution:
            where_clause = "WHERE institution = %s" if "postgres" in db_url else "WHERE institution = ?"
            params.append(institution.upper())

        if "postgres" in db_url:
            try:
                import psycopg2
                from psycopg2.extras import RealDictCursor
                dsn = _get_pg_dsn(db_url)
                with _pg_connect(dsn) as conn:
                    with conn.cursor(cursor_factory=RealDictCursor) as cursor:
                        query = f"""
                            SELECT id, institution, speaker, speaker_role, speech_date,
                                   speech_title, source_url, hawkish_dovish_score, tone_label,
                                   key_quote, balance_sheet_stance, liquidity_implication,
                                   is_liquidity_provider, updated_at
                            FROM central_bank_speeches
                            {where_clause}
                            ORDER BY speech_date DESC
                            LIMIT {limit};
                        """
                        cursor.execute(query, params)
                        for row in cursor.fetchall():
                            item = dict(row)
                            if item.get("updated_at"):
                                item["updated_at"] = str(item["updated_at"])
                            results.append(item)
            except Exception as e:
                logger.warning(f"[StockCompressedStore] Postgres get_central_bank_speeches error: {e}")
        else:
            db_path = db_url.replace("sqlite:///", "")
            try:
                with _sqlite_connect(db_path) as conn:
                    cursor = conn.cursor()
                    query = f"""
                        SELECT id, institution, speaker, speaker_role, speech_date,
                               speech_title, source_url, hawkish_dovish_score, tone_label,
                               key_quote, balance_sheet_stance, liquidity_implication,
                               is_liquidity_provider, updated_at
                        FROM central_bank_speeches
                        {where_clause}
                        ORDER BY speech_date DESC
                        LIMIT {limit};
                    """
                    cursor.execute(query, params)
                    cols = [
                        "id", "institution", "speaker", "speaker_role", "speech_date",
                        "speech_title", "source_url", "hawkish_dovish_score", "tone_label",
                        "key_quote", "balance_sheet_stance", "liquidity_implication",
                        "is_liquidity_provider", "updated_at"
                    ]
                    for row in cursor.fetchall():
                        item = dict(zip(cols, row))
                        item["is_liquidity_provider"] = bool(item["is_liquidity_provider"])
                        results.append(item)
            except Exception as e:
                logger.warning(f"[StockCompressedStore] SQLite get_central_bank_speeches error: {e}")

        return results




