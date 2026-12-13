from datetime import date

from pipeline.backup import backup_key, stale_backups


def test_backup_key_is_dated_folder():
    assert backup_key(date(2026, 12, 13), "forecast") == "backups/2026-12-13/forecast.parquet"


def test_stale_backups_keeps_newest():
    days = ["2026-10-04", "2026-12-06", "2026-11-01", "2026-12-06", "2026-11-29"]
    assert stale_backups(days, keep=2) == ["2026-10-04", "2026-11-01"]
    assert stale_backups(days, keep=10) == []
