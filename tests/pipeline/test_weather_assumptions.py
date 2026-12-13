from datetime import UTC, datetime

from pipeline.weather_assumptions import parse_csv

HEAD = (
    "DeliveryDate,HourEnding,Coast,East,FarWest,North,NorthCentral,SouthCentral,Southern,West,"
    "DSTFlag\n"
)
PUB = datetime(2026, 11, 1, 11, tzinfo=UTC)


def test_parse_zones_and_hour_ending_to_utc():
    rows = parse_csv(HEAD + "12/09/2026,01:00,54,48,37.5,45,45.25,50,62.8,49,N\n", PUB, 7)
    assert len(rows) == 8
    coast = next(r for r in rows if r["zone"] == "COAST")
    # HE 01:00 CST = 00:00-01:00 CST = 06:00 UTC
    assert coast["interval_start"] == datetime(2026, 12, 9, 6, tzinfo=UTC)
    assert coast["temp_f"] == 54.0 and coast["doc_id"] == 7


def test_fall_back_repeated_hour_is_two_distinct_hours():
    text = (
        HEAD
        + "11/01/2026,02:00,60,60,60,60,60,60,60,60,N\n11/01/2026,02:00,61,61,61,61,61,61,61,61,Y\n"
    )
    starts = sorted({r["interval_start"] for r in parse_csv(text, PUB, 1)})
    assert starts == [datetime(2026, 11, 1, 6, tzinfo=UTC), datetime(2026, 11, 1, 7, tzinfo=UTC)]
