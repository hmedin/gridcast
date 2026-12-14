import io
from datetime import UTC, date, datetime

import pandas as pd
import pytest

from pipeline import archive as ar


def test_month_helpers_handle_year_end():
    assert ar.next_month(date(2025, 12, 1)) == date(2026, 1, 1)
    a, b = ar.month_bounds(date(2026, 2, 1))
    assert a == datetime(2026, 2, 1, tzinfo=UTC) and b == datetime(2026, 3, 1, tzinfo=UTC)
    assert ar.months_between(date(2025, 11, 15), date(2026, 1, 2)) == [
        date(2025, 11, 1),
        date(2025, 12, 1),
        date(2026, 1, 1),
    ]


def test_only_whole_months_older_than_keep_days_are_archivable():
    # cutoff = Dec 12 - 90 days = Sep 13: August ended in time, September did not
    months = ar.archivable_months(date(2026, 6, 10), date(2026, 12, 12), keep_days=90)
    assert months == [date(2026, 6, 1), date(2026, 7, 1), date(2026, 8, 1)]
    assert ar.archivable_months(date(2026, 11, 1), date(2026, 12, 12)) == []


def test_locked_tables_are_never_archivable():
    for t in ("forecast", "ercot_forecast_snapshot", "grade"):
        with pytest.raises(ValueError):
            ar.archive_month(None, t, date(2026, 1, 1), client=object())


def test_merge_keeps_newest_pull_and_all_keys():
    key = ("market", "location", "interval_start")
    t1 = pd.Timestamp("2026-01-01 00:00", tz="UTC")
    t2 = pd.Timestamp("2026-01-01 00:15", tz="UTC")
    old = pd.DataFrame(
        {
            "market": "RT",
            "location": "HB_PAN",
            "interval_start": [t1, t2],
            "price": [1.0, 2.0],
            "pulled_at": pd.Timestamp("2026-01-02", tz="UTC"),
        }
    )
    new = pd.DataFrame(
        {
            "market": "RT",
            "location": "HB_PAN",
            "interval_start": [t2],
            "price": [9.0],
            "pulled_at": pd.Timestamp("2026-01-05", tz="UTC"),
        }
    )
    m = ar.merge(old, new, key)
    assert len(m) == 2 and m.loc[m["interval_start"] == t2, "price"].item() == 9.0


class FakeS3:
    class exceptions:  # noqa: N801
        class NoSuchKey(Exception):
            pass

        class ClientError(Exception):
            pass

    def __init__(self):
        self.objects: dict[str, bytes] = {}

    def put_object(self, Bucket, Key, Body):  # noqa: N803
        self.objects[Key] = Body

    def get_object(self, Bucket, Key):  # noqa: N803
        if Key not in self.objects:
            raise self.exceptions.NoSuchKey
        return {"Body": io.BytesIO(self.objects[Key])}

    def head_object(self, Bucket, Key):  # noqa: N803
        if Key not in self.objects:
            raise self.exceptions.ClientError
        return {"ETag": f'"{hash(self.objects[Key]) & 0xFFFF:x}"'}

    def download_file(self, Bucket, Key, Filename):  # noqa: N803
        with open(Filename, "wb") as f:
            f.write(self.objects[Key])


def test_read_archive_spans_months_and_filters_the_window(tmp_path, monkeypatch):
    monkeypatch.setenv("ARCHIVE_BUCKET", "test")
    monkeypatch.setattr(ar, "CACHE", tmp_path)
    s3 = FakeS3()
    for m, ts in ((date(2026, 1, 1), "2026-01-31 23:00"), (date(2026, 2, 1), "2026-02-01 01:00")):
        df = pd.DataFrame(
            {"interval_start": [pd.Timestamp(ts, tz="UTC")], "fuel": ["gas"], "mw": [1.0]}
        )
        s3.put_object(Bucket="test", Key=ar.key_for("ercot_fuel_mix", m), Body=ar.to_parquet(df))
    got = ar.read_archive(
        "ercot_fuel_mix",
        datetime(2026, 1, 31, 12, tzinfo=UTC),
        datetime(2026, 2, 1, 1, tzinfo=UTC),  # end is exclusive
        client=s3,
    )
    assert list(got["interval_start"]) == [pd.Timestamp("2026-01-31 23:00", tz="UTC")]


def test_weather_assumptions_are_archived_and_scored_tables_never():
    from pipeline import archive

    t = archive.TABLES["ercot_weather_assumption"]
    assert t.time_col == "interval_start" and "published_at" in t.key
    assert not archive.NEVER_ARCHIVED & set(archive.TABLES)
