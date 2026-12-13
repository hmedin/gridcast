"""ERCOT Weather Assumptions (NP4-722, report type 12325): ERCOT's hourly temperature
forecast for its 8 weather zones, posted about 05:00 CT daily, ~12 days per file.

ERCOT keeps only about 31 days of postings, so we collect every one as it appears
(pipeline.postings) to build a history for load features later.

    uv run python -m pipeline.weather_assumptions   # fetch every posting still listed
"""

from __future__ import annotations

import io
import logging
import zipfile
from datetime import datetime

import pandas as pd
import requests
from sqlalchemy.engine import Engine

from db.models import ErcotWeatherAssumption
from db.upsert import dedupe, upsert
from pipeline.config import CT
from pipeline.schema import require

log = logging.getLogger("gridcast")
RTID = 12325
DOWNLOAD_URL = "https://www.ercot.com/misdownload/servlets/mirDownload?doclookupId={}"
ZONES = {
    "Coast": "COAST",
    "East": "EAST",
    "FarWest": "FAR_WEST",
    "North": "NORTH",
    "NorthCentral": "NORTH_C",
    "SouthCentral": "SOUTH_C",
    "Southern": "SOUTHERN",
    "West": "WEST",
}


def parse_csv(text: str, published_at: datetime, doc_id: int) -> list[dict]:
    """Rows per (hour, zone). Hour ending HH:00 on DeliveryDate in Central time;
    DSTFlag Y marks the repeated (standard-time) hour on the fall-back day."""
    df = pd.read_csv(io.StringIO(text))
    require(
        df.columns, ["DeliveryDate", "HourEnding", "DSTFlag", *ZONES], "ERCOT weather assumptions"
    )
    he = df["HourEnding"].str.slice(0, 2).astype(int)
    local = pd.to_datetime(df["DeliveryDate"], format="%m/%d/%Y") + pd.to_timedelta(
        he - 1, unit="h"
    )
    is_dst = (df["DSTFlag"].astype(str).str.upper() != "Y").to_numpy()
    starts = local.dt.tz_localize(CT, ambiguous=is_dst, nonexistent="shift_forward").dt.tz_convert(
        "UTC"
    )
    rows = []
    for col, zone in ZONES.items():
        for t, v in zip(starts, df[col], strict=True):
            if pd.notna(v):
                rows.append(
                    {
                        "published_at": published_at,
                        "interval_start": t.to_pydatetime(),
                        "zone": zone,
                        "temp_f": float(v),
                        "doc_id": doc_id,
                    }
                )
    return rows


def fetch_doc(doc_id: int) -> str | None:
    """The CSV inside a posting's zip; None for the XML copy ERCOT also posts."""
    r = requests.get(DOWNLOAD_URL.format(doc_id), timeout=60, headers={"User-Agent": "gridcast"})
    r.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(r.content)) as z:
        name = next((n for n in z.namelist() if n.lower().endswith(".csv")), None)
        return z.read(name).decode("utf-8", "replace") if name else None


def store(engine: Engine, doc_id: int, published_at: datetime) -> int:
    text = fetch_doc(doc_id)
    if text is None:
        return 0
    rows = dedupe(
        parse_csv(text, published_at, doc_id),
        ["published_at", "interval_start", "zone"],
    )
    with engine.begin() as conn:
        return upsert(conn, ErcotWeatherAssumption, rows)


def main() -> None:
    from db.session import get_engine
    from pipeline.jobs import setup_logging
    from pipeline.postings import fetch_list

    setup_logging()
    engine = get_engine()
    for doc_id, published in fetch_list(RTID):
        log.info("weather assumptions %s: %d rows", published, store(engine, doc_id, published))


if __name__ == "__main__":
    main()
