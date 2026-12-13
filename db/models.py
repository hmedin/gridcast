"""SQLAlchemy table definitions. All timestamps are timestamptz in UTC.

Locked tables (``forecast``, ``ercot_forecast_snapshot``) are append-only: a
database trigger rejects UPDATE, DELETE and TRUNCATE (see the first migration).
"""

from __future__ import annotations

from datetime import date, datetime

from sqlalchemy import (
    BigInteger,
    Date,
    DateTime,
    Float,
    Identity,
    Index,
    Integer,
    SmallInteger,
    String,
    Text,
    func,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

TZ = DateTime(timezone=True)


class Base(DeclarativeBase):
    pass


def _pulled_at() -> Mapped[datetime]:
    return mapped_column(TZ, nullable=False, server_default=func.now())


# --- ERCOT -----------------------------------------------------------------


class ErcotLoad(Base):
    """Actual system load. ``resolution_min`` is 5 (real-time) or 60 (hourly settled)."""

    __tablename__ = "ercot_load"
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    resolution_min: Mapped[int] = mapped_column(SmallInteger, primary_key=True)
    load_mw: Mapped[float] = mapped_column(Float)
    pulled_at: Mapped[datetime] = _pulled_at()


class ErcotLoadZone(Base):
    """ERCOT hourly actual load per weather zone (same report as the system total)."""

    __tablename__ = "ercot_load_zone"
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    zone: Mapped[str] = mapped_column(String(10), primary_key=True)
    load_mw: Mapped[float] = mapped_column(Float)
    pulled_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class ErcotWeatherAssumption(Base):
    """ERCOT's hourly temperature forecast per weather zone (NP4-722, "Weather
    Assumptions"), one row per posting, so features can pick the newest before issue."""

    __tablename__ = "ercot_weather_assumption"
    published_at: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    zone: Mapped[str] = mapped_column(String(10), primary_key=True)
    temp_f: Mapped[float | None] = mapped_column(Float)
    doc_id: Mapped[int] = mapped_column(BigInteger)
    pulled_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class ErcotWindRegion(Base):
    """ERCOT hourly wind actual output and HSL per geographic region (NP4-742-CD)."""

    __tablename__ = "ercot_wind_region"
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    region: Mapped[str] = mapped_column(String(10), primary_key=True)
    actual_mw: Mapped[float | None] = mapped_column(Float)
    hsl_mw: Mapped[float | None] = mapped_column(Float)
    pulled_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


class ErcotFuelMix(Base):
    """Generation by fuel, 5-minute, long format (one row per fuel)."""

    __tablename__ = "ercot_fuel_mix"
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    fuel: Mapped[str] = mapped_column(String(32), primary_key=True)
    mw: Mapped[float] = mapped_column(Float)
    pulled_at: Mapped[datetime] = _pulled_at()


class ErcotGridConditions(Base):
    """ERCOT's real-time reserves and frequency, sampled every 5 minutes.

    ERCOT publishes these only as a current snapshot (no history), so the series
    starts when we began recording.
    """

    __tablename__ = "ercot_grid_conditions"
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    prc_mw: Mapped[float | None] = mapped_column(Float)  # Physical Responsive Capability
    frequency_hz: Mapped[float | None] = mapped_column(Float)
    inertia_mw_s: Mapped[float | None] = mapped_column(Float)
    capacity_mw: Mapped[float | None] = mapped_column(Float)  # excluding ancillary services
    demand_mw: Mapped[float | None] = mapped_column(Float)
    pulled_at: Mapped[datetime] = _pulled_at()


class ErcotSupplyOutlook(Base):
    """ERCOT's hourly supply outlook for the next ~6 days, latest posting per hour.

    available_capacity_mw and load_forecast_mw come from ERCOT's Available Seasonal
    Capacity forecast; outage_mw (all resources) and outage_irr_mw (wind and solar)
    from its Hourly Resource Outage Capacity report. Re-pulled hourly, so a row holds
    the newest posting before that hour began.
    """

    __tablename__ = "ercot_supply_outlook"
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    available_capacity_mw: Mapped[float | None] = mapped_column(Float)
    load_forecast_mw: Mapped[float | None] = mapped_column(Float)
    outage_mw: Mapped[float | None] = mapped_column(Float)
    outage_irr_mw: Mapped[float | None] = mapped_column(Float)
    published_at: Mapped[datetime | None] = mapped_column(TZ)
    pulled_at: Mapped[datetime] = _pulled_at()


class ErcotSpp(Base):
    """Settlement point prices at hubs and load zones only. market is 'RT' (15-min) or 'DA'."""

    __tablename__ = "ercot_spp"
    market: Mapped[str] = mapped_column(String(2), primary_key=True)
    location: Mapped[str] = mapped_column(String(32), primary_key=True)
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    interval_min: Mapped[int] = mapped_column(SmallInteger)
    price: Mapped[float] = mapped_column(Float)
    pulled_at: Mapped[datetime] = _pulled_at()


class ErcotRenewables(Base):
    """Hourly actual solar/wind output and HSL (used for the curtailment estimate)."""

    __tablename__ = "ercot_renewables"
    target: Mapped[str] = mapped_column(String(8), primary_key=True)  # solar | wind
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    actual_mw: Mapped[float | None] = mapped_column(Float)
    hsl_mw: Mapped[float | None] = mapped_column(Float)
    pulled_at: Mapped[datetime] = _pulled_at()


class EiaGenerator(Base):
    """ERCOT wind and solar generators from EIA-860M: where each one is, its size, and
    when it came online (and retired), so features weight weather by the farms that
    were actually operating on each day."""

    __tablename__ = "eia_generator"
    plant_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    generator_id: Mapped[str] = mapped_column(String(20), primary_key=True)
    target: Mapped[str] = mapped_column(String(8))  # solar | wind
    plant_name: Mapped[str | None] = mapped_column(String(200))
    capacity_mw: Mapped[float] = mapped_column(Float)  # nameplate (AC)
    lat: Mapped[float] = mapped_column(Float)
    lon: Mapped[float] = mapped_column(Float)
    online_month: Mapped[date] = mapped_column(Date)  # first day of the operating month
    retired_month: Mapped[date | None] = mapped_column(Date)
    source_file: Mapped[str] = mapped_column(String(60))  # e.g. october_generator2026
    pulled_at: Mapped[datetime] = _pulled_at()


class RenewableCapacity(Base):
    """Installed solar/wind capacity, used for capacity factors and normalized error."""

    __tablename__ = "renewable_capacity"
    target: Mapped[str] = mapped_column(String(8), primary_key=True)
    as_of: Mapped[date] = mapped_column(Date, primary_key=True)
    capacity_mw: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(Text)
    pulled_at: Mapped[datetime] = _pulled_at()


class ErcotForecastLatest(Base):
    """ERCOT's most recent forecast for each hour, kept only while that hour is still ahead.

    The secondary ("intraday best") benchmark. Upserted on every pull.
    """

    __tablename__ = "ercot_forecast_latest"
    target: Mapped[str] = mapped_column(String(8), primary_key=True)
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    forecast_mw: Mapped[float] = mapped_column(Float)
    published_at: Mapped[datetime] = mapped_column(TZ)
    pulled_at: Mapped[datetime] = _pulled_at()


class ErcotForecastSnapshot(Base):
    """ERCOT's day-ahead forecast: the newest posting before our issue time. APPEND-ONLY."""

    __tablename__ = "ercot_forecast_snapshot"
    operating_day: Mapped[date] = mapped_column(Date, primary_key=True)
    target: Mapped[str] = mapped_column(String(8), primary_key=True)
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    forecast_mw: Mapped[float] = mapped_column(Float)
    published_at: Mapped[datetime] = mapped_column(TZ)  # ERCOT's posting time
    snapshot_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    source: Mapped[str] = mapped_column(String(8))  # live | backfill


# --- Weather ---------------------------------------------------------------


class WeatherForecast(Base):
    """Point weather forecasts. source is 'hrrr' or 'nws'; run_time is the model run/issue time."""

    __tablename__ = "weather_forecast"
    source: Mapped[str] = mapped_column(String(8), primary_key=True)
    run_time: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    point: Mapped[str] = mapped_column(String(32), primary_key=True)
    valid_time: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    temp_c: Mapped[float | None] = mapped_column(Float)
    dewpoint_c: Mapped[float | None] = mapped_column(Float)
    wind_speed_80m: Mapped[float | None] = mapped_column(Float)  # m/s
    wind_dir_80m: Mapped[float | None] = mapped_column(Float)  # degrees
    ghi_wm2: Mapped[float | None] = mapped_column(Float)  # downward shortwave
    cloud_pct: Mapped[float | None] = mapped_column(Float)
    pulled_at: Mapped[datetime] = _pulled_at()

    __table_args__ = (Index("ix_weather_forecast_valid", "source", "point", "valid_time"),)


class WeatherWind10(Base):
    """HRRR 10 m wind at the weather points, for the run a forecast uses (pipeline.wind10).
    Kept apart from weather_forecast so older, archived weather rows stay untouched."""

    __tablename__ = "weather_wind10"
    run_time: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    point: Mapped[str] = mapped_column(String(32), primary_key=True)
    valid_time: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    wind_speed_10m: Mapped[float | None] = mapped_column(Float)  # m/s
    wind_dir_10m: Mapped[float | None] = mapped_column(Float)  # degrees, blowing from
    pulled_at: Mapped[datetime] = _pulled_at()


class WeatherObs(Base):
    """NWS station observations: labels and analysis only, never model inputs for day D."""

    __tablename__ = "weather_obs"
    station: Mapped[str] = mapped_column(String(8), primary_key=True)
    obs_time: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    temp_c: Mapped[float | None] = mapped_column(Float)
    dewpoint_c: Mapped[float | None] = mapped_column(Float)
    wind_speed_ms: Mapped[float | None] = mapped_column(Float)
    pulled_at: Mapped[datetime] = _pulled_at()


# --- Our forecasts and grades ----------------------------------------------


class MemberBackfill(Base):
    """Walk-forward backtest forecasts of each load-blend member (m_plain, m_curves,
    m_hybrid), only to warm up the v8 weights until live member rows exist. Never
    scored or shown; live member rows in ``forecast`` take precedence."""

    __tablename__ = "member_backfill"
    operating_day: Mapped[date] = mapped_column(Date, primary_key=True)
    target: Mapped[str] = mapped_column(String(8), primary_key=True)
    member: Mapped[str] = mapped_column(String(16), primary_key=True)
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    forecast_mw: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(Text)
    pulled_at: Mapped[datetime] = _pulled_at()


class Forecast(Base):
    """Our locked forecasts (model 'gridcast' and the 'baseline'). APPEND-ONLY."""

    __tablename__ = "forecast"
    operating_day: Mapped[date] = mapped_column(Date, primary_key=True)
    target: Mapped[str] = mapped_column(String(8), primary_key=True)
    model: Mapped[str] = mapped_column(String(16), primary_key=True)
    interval_start: Mapped[datetime] = mapped_column(TZ, primary_key=True)
    forecast_mw: Mapped[float] = mapped_column(Float)
    # 80% range: 10th and 90th percentile forecasts (null for models without them)
    p10_mw: Mapped[float | None] = mapped_column(Float)
    p90_mw: Mapped[float | None] = mapped_column(Float)
    issued_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    model_version: Mapped[str] = mapped_column(Text)
    weather_run: Mapped[str | None] = mapped_column(Text)  # e.g. "hrrr 2026-12-12T06Z; nbm ..."
    # provenance (from 2026-12-14): code commit, last training day, SHA-256 of the
    # day's forecast for this target and model (model.issue.fingerprint)
    code_sha: Mapped[str | None] = mapped_column(Text)
    train_end: Mapped[date | None] = mapped_column(Date)
    payload_sha256: Mapped[str | None] = mapped_column(Text)


class Grade(Base):
    """Daily error per target and forecaster. Recomputable if ERCOT revises actuals.

    forecaster: gridcast | baseline | ercot_da | ercot_latest.
    Metrics per CLAUDE.md: load -> MAPE + MAE; solar/wind -> MAE + nMAE (by capacity).
    basis: "output" (vs delivered generation) or "potential" (vs max(actual, HSL),
    solar/wind only), see model.metrics. coverage: share of hours inside the 80% range.
    """

    __tablename__ = "grade"
    operating_day: Mapped[date] = mapped_column(Date, primary_key=True)
    target: Mapped[str] = mapped_column(String(8), primary_key=True)
    forecaster: Mapped[str] = mapped_column(String(16), primary_key=True)
    basis: Mapped[str] = mapped_column(String(10), primary_key=True, server_default="output")
    mape: Mapped[float | None] = mapped_column(Float)
    mae_mw: Mapped[float] = mapped_column(Float)
    nmae: Mapped[float | None] = mapped_column(Float)
    n_hours: Mapped[int] = mapped_column(SmallInteger)
    coverage: Mapped[float | None] = mapped_column(Float)
    graded_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())


# --- Job bookkeeping -------------------------------------------------------


class ErcotPosting(Base):
    """Every ERCOT posting the postings watcher has seen, and what it did with it."""

    __tablename__ = "ercot_posting"
    report: Mapped[str] = mapped_column(String(32), primary_key=True)
    doc_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    published_at: Mapped[datetime] = mapped_column(TZ)
    seen_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    status: Mapped[str] = mapped_column(String(12))  # fetched | failed | superseded | baseline

    __table_args__ = (Index("ix_ercot_posting_report_published", "report", "published_at"),)


class JobRun(Base):
    """One row per job run; the dashboard uses it to warn when data is stale."""

    __tablename__ = "job_run"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job: Mapped[str] = mapped_column(String(32))
    started_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(TZ)
    status: Mapped[str] = mapped_column(String(8))  # running | ok | failed
    message: Mapped[str | None] = mapped_column(Text)

    __table_args__ = (Index("ix_job_run_job_started", "job", "started_at"),)


class JobGap(Base):
    """Data that a job failed to fetch after retries, so it can be backfilled later."""

    __tablename__ = "job_gap"
    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    job: Mapped[str] = mapped_column(String(32))
    dataset: Mapped[str] = mapped_column(String(64))
    range_start: Mapped[datetime | None] = mapped_column(TZ)
    range_end: Mapped[datetime | None] = mapped_column(TZ)
    error: Mapped[str] = mapped_column(Text)
    logged_at: Mapped[datetime] = mapped_column(TZ, server_default=func.now())
    resolved_at: Mapped[datetime | None] = mapped_column(TZ)


APPEND_ONLY_TABLES: tuple[str, ...] = ("forecast", "ercot_forecast_snapshot")
