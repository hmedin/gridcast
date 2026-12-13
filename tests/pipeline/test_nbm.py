from datetime import UTC, datetime

import pytest

from pipeline.nbm import parse_bulletin

SAMPLE = """ KDFW    NBM V4.2 NBS GUIDANCE    3/07/2025  1200 UTC
 DT /MAR   7/MAR   8
 UTC  18 21 00 03
 FHR  06 09 12 15
 TXN        81
 TMP  74 80 76 66
 DPT  52 45 44 46
 SKY  25 13  5  4
 KXYZ    NBM V4.2 NBS GUIDANCE    3/07/2025  1200 UTC
 FHR  06 09 12 15
 TMP  10 10 10 10
"""


def test_parse_bulletin_reads_wanted_stations_in_celsius():
    run = datetime(2025, 3, 7, 12, tzinfo=UTC)
    rows = parse_bulletin(SAMPLE, run)
    assert {r["point"] for r in rows} == {"KDFW"}
    assert [r["valid_time"].hour for r in rows] == [18, 21, 0, 3]
    assert rows[0]["temp_c"] == pytest.approx((74 - 32) * 5 / 9)
    assert rows[1]["dewpoint_c"] == pytest.approx((45 - 32) * 5 / 9)
    assert rows[3]["cloud_pct"] == 4.0


def test_parse_bulletin_accepts_headers_without_a_version():
    text = SAMPLE.replace("NBM V4.2 NBS", "NBM  NBS")
    assert len(parse_bulletin(text, datetime(2026, 12, 9, 12, tzinfo=UTC))) == 4
