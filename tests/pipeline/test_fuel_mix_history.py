from datetime import date

import numpy as np
import pandas as pd

from pipeline.config import operating_day_hours
from pipeline.fuel_mix_history import chronological_columns, sheet_rows, year_url

REGULAR = [f"{h}:{m:02d}" for h in range(24) for m in (15, 30, 45, 60)]
REGULAR = [c.replace(":60", ":00") for c in REGULAR]
REGULAR = [c if not c.endswith(":00") else f"{int(c.split(':')[0]) + 1}:00" for c in REGULAR]
REGULAR[-1] = "0:00"
DST_COLS = ["01:15 (DST)", "01:30 (DST)", "01:45 (DST)", "02:00 (DST)"]


def sheet(day: str, fuels: dict[str, float], columns: list[str], blank: list[str] = ()):
    rows = []
    for fuel, mwh in fuels.items():
        r = {"Date": pd.Timestamp(day), "Fuel": fuel, "Settlement Type": "INITIAL", "Total": 0}
        r.update({c: (np.nan if c in blank else mwh) for c in columns})
        rows.append(r)
    return pd.DataFrame(rows)


def test_regular_columns_cover_the_day_in_order():
    assert REGULAR[:4] == ["0:15", "0:30", "0:45", "1:00"]
    assert REGULAR[-2:] == ["23:45", "0:00"] and len(REGULAR) == 96


def test_normal_day_gives_96_intervals_in_mw():
    rows = sheet_rows(sheet("2026-07-15", {"Wind": 2500.0}, REGULAR))
    assert len(rows) == 96
    assert rows[0]["interval_start"] == operating_day_hours(date(2026, 7, 15))[0]
    assert rows[0]["mw"] == 10_000.0  # 2,500 MWh in 15 min = 10,000 MW


def test_spring_forward_drops_the_skipped_hour():
    blank = ["2:15", "2:30", "2:45", "3:00"]
    rows = sheet_rows(sheet("2026-03-08", {"Wind": 1.0}, REGULAR, blank))
    assert len(rows) == 92


def test_fall_back_puts_the_dst_columns_second():
    cols = REGULAR + DST_COLS
    assert chronological_columns(cols)[8:12] == DST_COLS
    df = sheet("2026-11-01", {"Wind": 1.0}, cols)
    df.loc[0, DST_COLS] = 2.0  # mark the repeated hour
    rows = sheet_rows(df)
    assert len(rows) == 100
    hours = operating_day_hours(date(2026, 11, 1))
    second_1am = hours[2]  # 07:00 UTC = 1 AM CST
    marked = [r["interval_start"] for r in rows if r["mw"] == 8.0]
    assert marked[0] == second_1am and len(marked) == 4


def test_fuels_map_to_live_names_and_storage_nets_out():
    df = sheet("2026-07-15", {"Gas": 1.0, "Gas-CC": 2.0, "Other": 3.0, "WSL": -1.0}, REGULAR)
    first = {r["fuel"]: r["mw"] for r in sheet_rows(df)[::96]}
    assert first == {"natural_gas": 12.0, "power_storage": 8.0}


def test_year_url_finds_the_link():
    html = '<a href="https://www.ercot.com/files/docs/2026/02/09/IntGenbyFuel2026.xlsx">x</a>'
    assert year_url(2026, html).endswith("IntGenbyFuel2026.xlsx")
    assert year_url(2024, html) is None
