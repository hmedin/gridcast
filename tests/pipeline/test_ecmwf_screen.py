from datetime import date

import pandas as pd

from pipeline.config import operating_day_hours
from pipeline.ecmwf_screen import VARS, day_rows


def test_hours_on_d_plus_1_utc_come_from_day3_so_all_runs_are_from_d_minus_2():
    day = date(2026, 7, 15)  # CDT: 05Z on Jul 15 to 04Z on Jul 16
    hours = operating_day_hours(day)
    df = pd.DataFrame(index=hours)
    for v in VARS:
        df[f"{v}_previous_day2"] = 2.0
        df[f"{v}_previous_day3"] = 3.0
    rows = day_rows({"p": df}, day)
    by_hour = {r["valid_time"]: r["temp_c"] for r in rows}
    assert all(by_hour[t] == (2.0 if t.day == 15 else 3.0) for t in hours)
    assert {r["run_time"].day for r in rows} == {13}
