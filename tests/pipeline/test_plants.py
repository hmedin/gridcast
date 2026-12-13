import io
from datetime import date

import pandas as pd

from pipeline import plants as pl


def test_linked_files_newest_first_with_both_paths():
    html = (
        '<a href="/electricity/data/eia860m/xls/december_generator2026.xlsx">'
        '<a href="/electricity/data/eia860m/archive/xls/november_generator2026.xlsx">'
        '<a href="xls/october_generator2026.xlsx">'
    )
    got = pl.linked_files(html)
    assert [m for m, _ in got] == [date(2026, 12, 1), date(2026, 11, 1), date(2026, 10, 1)]
    assert (
        got[1][1]
        == "https://www.eia.gov/electricity/data/eia860m/archive/xls/november_generator2026.xlsx"
    )
    assert (
        got[2][1] == "https://www.eia.gov/electricity/data/eia860m/xls/october_generator2026.xlsx"
    )


def test_placeholder_page_is_not_a_spreadsheet():
    assert pl.is_xlsx(b"PK\x03\x04...") and not pl.is_xlsx(b"<!DOCTYPE html>")


class Resp:
    def __init__(self, body: bytes, status: int = 200):
        self.content, self.status_code, self.text = body, status, body.decode("latin-1")

    def raise_for_status(self):
        pass


def test_fetch_latest_skips_unpublished_months():
    index = b'<a href="/x/december_generator2026.xlsx"><a href="/x/october_generator2026.xlsx">'

    class S:
        def get(self, url, **kw):
            if url == pl.INDEX:
                return Resp(index)
            return Resp(b"<html>EIA</html>" if "december" in url else b"PK fake")

    name, body = pl.fetch_latest(S())
    assert name == "october_generator2026" and body == b"PK fake"


def _xlsx() -> bytes:
    cols = ["Plant ID", "Plant Name", "Balancing Authority Code", "Generator ID",
            "Nameplate Capacity (MW)", "Energy Source Code", "Operating Month",
            "Operating Year", "Latitude", "Longitude"]  # fmt: skip
    op = pd.DataFrame(
        [
            [1, "Wind A", "ERCO", "W1", 200.0, "WND", 3, 2020, 32.5, -100.4],
            [2, "Sun B", "ERCO", "PV1", 150.0, "SUN", 7, 2025, 31.0, -102.0],
            [3, "Gas C", "ERCO", "G1", 500.0, "NG", 1, 2010, 29.7, -95.4],  # not wind/solar
            [4, "Wind SPP", "SWPP", "W1", 100.0, "WND", 1, 2019, 35.0, -101.0],  # not ERCOT
            [5, "No loc", "ERCO", "W1", 100.0, "WND", 1, 2019, None, None],  # dropped
        ],
        columns=cols,
    )
    ret = pd.DataFrame(
        [[6, "Old wind", "ERCO", "W9", 50.0, "WND", 1, 2001, 32.0, -100.0, 6, 2024]],
        columns=cols + ["Retirement Month", "Retirement Year"],
    )
    buf = io.BytesIO()
    with pd.ExcelWriter(buf) as w:
        for name, df in (("Operating", op), ("Retired", ret)):
            pd.DataFrame([["Inventory of generators"]]).to_excel(
                w, sheet_name=name, header=False, index=False
            )
            df.to_excel(w, sheet_name=name, startrow=2, index=False)
    return buf.getvalue()


def test_generator_rows_keeps_ercot_wind_and_solar_with_dates():
    rows = {r["plant_id"]: r for r in pl.generator_rows(_xlsx(), "test_file")}
    assert set(rows) == {1, 2, 6}
    assert rows[1]["target"] == "wind" and rows[1]["online_month"] == date(2020, 3, 1)
    assert rows[2]["target"] == "solar" and rows[2]["retired_month"] is None
    assert rows[6]["retired_month"] == date(2024, 6, 1)
