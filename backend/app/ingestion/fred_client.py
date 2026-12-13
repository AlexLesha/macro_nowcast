import io
import logging
from datetime import date, datetime, timezone, timedelta
from typing import List, Optional, Dict, Any
from concurrent.futures import ThreadPoolExecutor, as_completed
import httpx
import numpy as np
import pandas as pd
from sqlalchemy.orm import Session
from app.config import settings
from app.models.db_models import MacroSeries

try:
    from app.db.historical_policy import (
        is_revisable_series,
        should_update_existing_row,
        values_materially_equal,
    )
except ImportError:
    from backend.app.db.historical_policy import (
        is_revisable_series,
        should_update_existing_row,
        values_materially_equal,
    )

logger = logging.getLogger(__name__)
logging.basicConfig(level=logging.INFO)

FRED_CSV_BASE_URL = "https://fred.stlouisfed.org/graph/fredgraph.csv?id={series_id}"
FRED_API_BASE_URL = "https://api.stlouisfed.org/fred/series/observations"


class FredClient:
    """Client for fetching and computing macroeconomic transformations from FRED.
    
    Includes automatic fallback to FRED's public CSV endpoint so the application
    functions immediately out-of-the-box without requiring an API key.
    """

    _LAST_CHECKED_TS: Dict[str, float] = {}

    def __init__(self, api_key: Optional[str] = None):
        self.api_key = api_key or settings.FRED_API_KEY
        self.client = httpx.Client(
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) MacroPulseAlpha/1.0"
            },
            timeout=8.0,
            follow_redirects=True,
        )

    def fetch_series_df(self, series_id: str, observation_start: Optional[str] = None) -> pd.DataFrame:
        """Fetches raw series data (optionally windowed via observation_start) indexed by Date."""
        if self.api_key:
            try:
                params = {
                    "series_id": series_id,
                    "api_key": self.api_key,
                    "file_type": "json",
                }
                if observation_start:
                    params["observation_start"] = observation_start
                res = self.client.get(FRED_API_BASE_URL, params=params)
                if res.status_code == 200:
                    data = res.json()
                    observations = data.get("observations", [])
                    if observations:
                        df = pd.DataFrame(observations)[["date", "value"]]
                        df["date"] = pd.to_datetime(df["date"])
                        df["value"] = pd.to_numeric(df["value"], errors="coerce")
                        df = df.dropna(subset=["value"]).sort_values("date")
                        df.set_index("date", inplace=True)
                        return df
            except Exception as e:
                logger.warning(f"FRED API fetch failed for {series_id}, falling back to CSV: {e}")

        # 2. Fallback to public FRED CSV endpoint
        url = FRED_CSV_BASE_URL.format(series_id=series_id)
        if observation_start:
            url = f"{url}&cosd={observation_start}"
        try:
            res = self.client.get(url)
            res.raise_for_status()
            df = pd.read_csv(io.StringIO(res.text))
            
            # The columns in fredgraph.csv are typically ['DATE', series_id] or ['observation_date', series_id]
            date_col = [col for col in df.columns if "date" in col.lower()][0]
            val_col = [col for col in df.columns if col != date_col][0]

            df["date"] = pd.to_datetime(df[date_col], errors="coerce")
            df["value"] = pd.to_numeric(df[val_col], errors="coerce")
            df = df.dropna(subset=["date", "value"]).sort_values("date")
            df.set_index("date", inplace=True)
            return df[["value"]]
        except Exception as e:
            logger.error(f"Failed to fetch public CSV for FRED series {series_id}: {e}")
            return pd.DataFrame(columns=["value"])

    def compute_transformations(self, df: pd.DataFrame) -> pd.DataFrame:
        """Computes YoY Rate of Change, MoM Rate of Change, and 3-Year Rolling Z-Score."""
        if df.empty:
            return df

        res = df.copy()
        
        # Infer cadence (Quarterly, Monthly, Weekly, Daily) based on average days between records
        if len(res) > 2:
            avg_step_days = (res.index[-1] - res.index[0]).days / (len(res) - 1)
        else:
            avg_step_days = 30.0

        if avg_step_days > 70:
            # Quarterly (~90 days)
            yoy_shift = 4
            mom_shift = 1
            rolling_window = 12  # 3 years = 12 quarters
        elif avg_step_days > 20:
            # Monthly (~30 days)
            yoy_shift = 12
            mom_shift = 1
            rolling_window = 36  # 3 years = 36 months
        elif avg_step_days > 5:
            # Weekly (~7 days)
            yoy_shift = 52
            mom_shift = 4
            rolling_window = 156 # 3 years = 156 weeks
        else:
            # Daily (~252 trading days/year)
            yoy_shift = 252
            mom_shift = 21
            rolling_window = 756 # 3 years = 756 trading days

        # YoY Rate of Change (%)
        res["yoy_roc"] = ((res["value"] - res["value"].shift(yoy_shift)) / res["value"].shift(yoy_shift).abs()) * 100.0

        # MoM Rate of Change (%)
        res["mom_roc"] = ((res["value"] - res["value"].shift(mom_shift)) / res["value"].shift(mom_shift).abs()) * 100.0

        # 3-Year Rolling Z-Score
        min_p = max(5, int(rolling_window * 0.3))
        rolling_mean = res["value"].rolling(window=rolling_window, min_periods=min_p).mean()
        rolling_std = res["value"].rolling(window=rolling_window, min_periods=min_p).std()
        res["z_score_3y"] = (res["value"] - rolling_mean) / rolling_std.replace(0, np.nan)

        return res

    def ingest_series(
        self,
        series_id: str,
        db: Session,
        limit_records: Optional[int] = None,
        full_historical_resync: bool = False,
    ) -> int:
        """Fetches, computes, and stores a specific FRED series obeying historical revision policy."""
        logger.info(f"Ingesting FRED series: {series_id}")
        raw_df = self.fetch_series_df(series_id)
        if raw_df.empty:
            logger.warning(f"No records found for FRED series: {series_id}")
            return 0

        transformed_df = self.compute_transformations(raw_df)
        if limit_records and not full_historical_resync:
            transformed_df = transformed_df.tail(limit_records)

        inserted_count = 0
        now = datetime.now(timezone.utc)
        today_d = now.date()
        incoming_dates = [idx_d.date() for idx_d in transformed_df.index]
        min_dt = min(incoming_dates) if incoming_dates else today_d

        if full_historical_resync:
            existing_records = {r.date: r for r in db.query(MacroSeries).filter_by(series_id=series_id).all()}
        else:
            existing_records = {
                r.date: r
                for r in db.query(MacroSeries)
                .filter(MacroSeries.series_id == series_id, MacroSeries.date >= min_dt)
                .all()
            }

        for idx_date, row in transformed_df.iterrows():
            record_date = idx_date.date()
            val = float(row["value"]) if pd.notnull(row["value"]) else None
            yoy = float(row["yoy_roc"]) if pd.notnull(row["yoy_roc"]) else None
            mom = float(row["mom_roc"]) if pd.notnull(row["mom_roc"]) else None
            z_score = float(row["z_score_3y"]) if pd.notnull(row["z_score_3y"]) else None

            db_item = existing_records.get(record_date)
            if db_item:
                if not should_update_existing_row(
                    series_id,
                    record_date,
                    today=today_d,
                    full_historical_resync=full_historical_resync,
                ):
                    continue
                if (
                    values_materially_equal(db_item.value, val)
                    and values_materially_equal(db_item.yoy_roc, yoy)
                    and values_materially_equal(db_item.mom_roc, mom)
                    and values_materially_equal(db_item.z_score_3y, z_score)
                ):
                    continue
                db_item.value = val
                db_item.yoy_roc = yoy
                db_item.mom_roc = mom
                db_item.z_score_3y = z_score
                db_item.updated_at = now
            else:
                db_item = MacroSeries(
                    series_id=series_id,
                    source="FRED",
                    date=record_date,
                    value=val,
                    yoy_roc=yoy,
                    mom_roc=mom,
                    z_score_3y=z_score,
                    updated_at=now,
                )
                db.add(db_item)
                existing_records[record_date] = db_item
            inserted_count += 1

        try:
            db.commit()
            logger.info(f"Successfully ingested {inserted_count} records for FRED series {series_id}")
            return inserted_count
        except Exception as e:
            db.rollback()
            logger.error(f"Error persisting FRED records for {series_id}: {e}")
            return 0

    def ingest_all_series(
        self,
        db: Session,
        series_list: Optional[List[str]] = None,
        limit_records: Optional[int] = 120,
        force: bool = False,
        full_historical_resync: bool = False,
    ) -> Dict[str, int]:
        """
        Ingests configured FRED macro series with concurrent fetching and smart 12-hour DB freshness caching.

        Revision Policy (when full_historical_resync=False):
        - Non-revisable series (yields, FX, spreads, oil, policy rates): past dates already in DB are
          treated as final/immutable and NEVER updated (append-only for new dates).
        - Revisable series (GDP, CPI/PCE, JOLTS, payrolls, M2, IP): existing observations older than
          90 days (3 months) are frozen during Global Refresh; only rows within 90 days are updated
          if values materially changed.
        """
        targets = series_list or settings.FRED_SERIES
        results = {}
        effective_force = force or full_historical_resync
        if full_historical_resync:
            FredClient._LAST_CHECKED_TS.clear()

        # 1. Identify series that already have fresh records in DB or recent in-process check (<12h)
        stale_targets = list(targets)
        obs_start_map: Dict[str, Optional[str]] = {s: None for s in targets}
        if not effective_force:
            try:
                now_ts = datetime.now(timezone.utc).timestamp()
                cutoff = datetime.now(timezone.utc) - timedelta(hours=12)
                fresh_rows = (
                    db.query(MacroSeries.series_id)
                    .filter(MacroSeries.series_id.in_(targets), MacroSeries.updated_at >= cutoff)
                    .distinct()
                    .all()
                )
                fresh_set = {r[0] for r in fresh_rows}
                for sid in targets:
                    if (now_ts - FredClient._LAST_CHECKED_TS.get(sid, 0.0)) < 43200.0:
                        fresh_set.add(sid)

                from sqlalchemy import func as sa_func
                cnt_rows = (
                    db.query(MacroSeries.series_id, sa_func.count(MacroSeries.date))
                    .filter(MacroSeries.series_id.in_(targets))
                    .group_by(MacroSeries.series_id)
                    .all()
                )
                win_start = (datetime.now(timezone.utc).date() - timedelta(days=1460)).isoformat()
                for s_id_cnt, cnt_v in cnt_rows:
                    if cnt_v >= 20:
                        obs_start_map[s_id_cnt] = win_start

                for s_id in fresh_set:
                    results[s_id] = 1  # Marked as up to date
                stale_targets = [s for s in targets if s not in fresh_set]
                if not stale_targets:
                    logger.info(f"All {len(targets)} FRED series are up to date (<12h). Skipping re-download.")
                    return results
                logger.info(f"Fetching {len(stale_targets)} stale/missing FRED series concurrently: {stale_targets}")
            except Exception as e:
                logger.warning(f"Error checking DB freshness for FRED series: {e}")
                stale_targets = list(targets)

        # 2. Concurrently fetch raw DataFrames across workers (windowed 4Y when incremental)
        raw_dfs: Dict[str, pd.DataFrame] = {}
        with ThreadPoolExecutor(max_workers=min(5, len(stale_targets))) as executor:
            future_to_sid = {
                executor.submit(self.fetch_series_df, s_id, None if full_historical_resync else obs_start_map.get(s_id)): s_id
                for s_id in stale_targets
            }
            for future in as_completed(future_to_sid):
                s_id = future_to_sid[future]
                try:
                    df = future.result()
                    raw_dfs[s_id] = df
                    FredClient._LAST_CHECKED_TS[s_id] = datetime.now(timezone.utc).timestamp()
                except Exception as e:
                    logger.warning(f"Error in concurrent fetch for {s_id}: {e}")
                    raw_dfs[s_id] = pd.DataFrame()

        # 3. Process and persist transformed series into DB
        today_d = datetime.now(timezone.utc).date()
        for s_id in stale_targets:
            raw_df = raw_dfs.get(s_id, pd.DataFrame())
            if raw_df.empty:
                results[s_id] = 0
                continue
            try:
                transformed_df = self.compute_transformations(raw_df)
                if limit_records and not full_historical_resync:
                    transformed_df = transformed_df.tail(limit_records)

                now = datetime.now(timezone.utc)
                incoming_dates = [idx_d.date() for idx_d in transformed_df.index]
                min_dt = min(incoming_dates) if incoming_dates else today_d

                if full_historical_resync:
                    existing_records = {
                        r.date: r
                        for r in db.query(MacroSeries).filter(MacroSeries.series_id == s_id).all()
                    }
                else:
                    existing_records = {
                        r.date: r
                        for r in db.query(MacroSeries)
                        .filter(MacroSeries.series_id == s_id, MacroSeries.date >= min_dt)
                        .all()
                    }

                inserted_count = 0
                revisable = is_revisable_series(s_id)

                for idx_date, row in transformed_df.iterrows():
                    record_date = idx_date.date()
                    val = float(row["value"]) if pd.notnull(row["value"]) else None
                    yoy = float(row["yoy_roc"]) if pd.notnull(row["yoy_roc"]) else None
                    mom = float(row["mom_roc"]) if pd.notnull(row["mom_roc"]) else None
                    z_score = float(row["z_score_3y"]) if pd.notnull(row["z_score_3y"]) else None

                    db_item = existing_records.get(record_date)
                    if db_item:
                        if not should_update_existing_row(
                            s_id,
                            record_date,
                            today=today_d,
                            full_historical_resync=full_historical_resync,
                        ):
                            # Either non-revisable (never update past release) or revisable > 3 months
                            continue
                        if (
                            values_materially_equal(db_item.value, val)
                            and values_materially_equal(db_item.yoy_roc, yoy)
                            and values_materially_equal(db_item.mom_roc, mom)
                            and values_materially_equal(db_item.z_score_3y, z_score)
                        ):
                            continue
                        db_item.value = val
                        db_item.yoy_roc = yoy
                        db_item.mom_roc = mom
                        db_item.z_score_3y = z_score
                        db_item.updated_at = now
                    else:
                        # For non-full Global Refresh on revisable series, still insert any genuinely missing date
                        db_item = MacroSeries(
                            series_id=s_id,
                            source="FRED",
                            date=record_date,
                            value=val,
                            yoy_roc=yoy,
                            mom_roc=mom,
                            z_score_3y=z_score,
                            updated_at=now,
                        )
                        db.add(db_item)
                        existing_records[record_date] = db_item
                    inserted_count += 1

                results[s_id] = inserted_count
            except Exception as e:
                logger.error(f"Error staging {s_id}: {e}")
                results[s_id] = 0

        try:
            db.commit()
        except Exception as e:
            db.rollback()
            logger.error(f"Error committing FRED batch: {e}")

        return results
