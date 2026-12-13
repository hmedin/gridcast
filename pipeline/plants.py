"""ERCOT wind and solar generators from EIA-860M (monthly generator inventory).

EIA's index page links each month's spreadsheet, sometimes before the file exists
(the link then returns EIA's generic web page) and sometimes under ``/archive/``.
So we read the index, try the linked files newest first, and accept only a real
.xlsx (a zip file). Each generator keeps its location, nameplate capacity and
operating month, so features can weight weather by the farms operating each day.

Run: ``uv run python -m pipeline.plants``
"""

from __future__ import annotations

import io
import logging
import re
from datetime import UTC, date, datetime

import pandas as pd
import requests
from sqlalchemy import Engine

from pipeline.schema import require

log = logging.getLogger("gridcast")

BASE = "https://www.eia.gov"
INDEX = f"{BASE}/electricity/data/eia860m/"
HEADERS = {"User-Agent": "gridcast (public-data research)"}
MONTHS = [
    "january", "february", "march", "april", "may", "june",
    "july", "august", "september", "october", "november", "december",
]  # fmt: skip
SOURCES = {"WND": "wind", "SUN": "solar"}
LINK = re.compile(r'href="([^"]*?(' + "|".join(MONTHS) + r')_generator(\d{4})\.xlsx)"')


def linked_files(index_html: str) -> list[tuple[date, str]]:
    """(data month, absolute URL) for every generator file the index links, newest
    first. A month linked under both paths is tried at both."""
    out = []
    for href, month, year in LINK.findall(index_html):
        url = (
            href
            if href.startswith("http")
            else BASE + href
            if href.startswith("/")
            else INDEX + href
        )
        out.append((date(int(year), MONTHS.index(month) + 1, 1), url))
    return sorted(set(out), key=lambda x: (x[0], x[1]), reverse=True)


def is_xlsx(body: bytes) -> bool:
    return body[:2] == b"PK"  # .xlsx is a zip archive; EIA's placeholder is HTML


def fetch_latest(session=None) -> tuple[str, bytes]:
    """Name and bytes of the newest generator spreadsheet EIA has actually published."""
    s = session or requests
    index = s.get(INDEX, headers=HEADERS, timeout=60)
    index.raise_for_status()
    for month, url in linked_files(index.text):
        r = s.get(url, headers=HEADERS, timeout=300)
        if r.status_code == 200 and is_xlsx(r.content):
            return url.rsplit("/", 1)[-1].removesuffix(".xlsx"), r.content
        log.info("eia860m %s not published yet (%s), trying older", f"{month:%Y-%m}", url)
    raise RuntimeError("no EIA-860M generator spreadsheet could be downloaded")


def _month(y, m) -> date | None:
    try:
        return date(int(y), int(m), 1)
    except (TypeError, ValueError):
        return None


def _sheet(xlsx: bytes, name: str) -> pd.DataFrame:
    """A sheet with its real header row (EIA puts a title above it)."""
    raw = pd.read_excel(io.BytesIO(xlsx), name, header=None, nrows=10)
    header = next(i for i, row in raw.iterrows() if "Plant ID" in set(row.astype(str)))
    return pd.read_excel(io.BytesIO(xlsx), name, header=header)


PLANT_COLUMNS = (
    "Plant ID",
    "Generator ID",
    "Plant Name",
    "Balancing Authority Code",
    "Energy Source Code",
    "Nameplate Capacity (MW)",
    "Latitude",
    "Longitude",
    "Operating Year",
    "Operating Month",
)


def generator_rows(xlsx: bytes, source_file: str) -> list[dict]:
    """ERCOT (balancing authority ERCO) wind and solar generators, operating or retired."""
    rows: list[dict] = []
    for sheet, retired in (("Operating", False), ("Retired", True)):
        df = _sheet(xlsx, sheet)
        require(
            df.columns,
            [*PLANT_COLUMNS, *(("Retirement Year", "Retirement Month") if retired else ())],
            f"EIA-860M {sheet} sheet",
        )
        df = df[(df["Balancing Authority Code"] == "ERCO") & df["Energy Source Code"].isin(SOURCES)]
        for row in df.to_dict("records"):
            online = _month(row.get("Operating Year"), row.get("Operating Month"))
            lat = pd.to_numeric(row.get("Latitude"), errors="coerce")
            lon = pd.to_numeric(row.get("Longitude"), errors="coerce")
            cap = pd.to_numeric(row.get("Nameplate Capacity (MW)"), errors="coerce")
            if online is None or pd.isna(lat) or pd.isna(lon) or pd.isna(cap) or cap <= 0:
                continue
            rows.append(
                {
                    "plant_id": int(row["Plant ID"]),
                    "generator_id": str(row["Generator ID"]).strip(),
                    "target": SOURCES[row["Energy Source Code"]],
                    "plant_name": str(row.get("Plant Name") or "")[:200] or None,
                    "capacity_mw": float(cap),
                    "lat": float(lat),
                    "lon": float(lon),
                    "online_month": online,
                    "retired_month": _month(row.get("Retirement Year"), row.get("Retirement Month"))
                    if retired
                    else None,
                    "source_file": source_file,
                }
            )
    return rows


def run(engine: Engine) -> int:
    from db.models import EiaGenerator
    from db.upsert import dedupe, upsert
    from pipeline.jobs import with_retries

    name, body = with_retries(fetch_latest)
    rows = dedupe(generator_rows(body, name), ["plant_id", "generator_id"])
    with engine.begin() as conn:
        upsert(conn, EiaGenerator, rows)
    by = pd.DataFrame(rows).groupby("target")["capacity_mw"].agg(["count", "sum"])
    log.info("eia860m %s: %s generators %s", name, len(rows), by.round(0).to_dict("index"))
    return len(rows)


def main() -> None:
    from dotenv import load_dotenv

    from db.session import get_engine
    from pipeline.jobs import setup_logging

    load_dotenv()
    setup_logging()
    run(get_engine())
    log.info("eia860m done at %s", datetime.now(UTC).isoformat(timespec="seconds"))


if __name__ == "__main__":
    main()
