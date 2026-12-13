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


def test_run_for_day_falls_back_to_an_older_run_posted_in_time():
    from datetime import UTC, date, datetime

    from pipeline.config import issue_time
    from pipeline.nbm import candidate_runs, run_for_day

    day = date(2026, 1, 26)
    cutoff = issue_time(day)  # 16:00Z on Jan 25
    assert candidate_runs(day)[0] == datetime(2026, 1, 25, 12, tzinfo=UTC)
    assert candidate_runs(day)[-1] == datetime(2026, 1, 24, 18, tzinfo=UTC)
    posted = {  # what happened that day: 12Z and 06Z went up after the cutoff
        "blend.20260125/12/text/blend_nbstx.t12z": datetime(2026, 1, 25, 18, 12, tzinfo=UTC),
        "blend.20260125/06/text/blend_nbstx.t06z": datetime(2026, 1, 25, 17, 35, tzinfo=UTC),
        "blend.20260125/00/text/blend_nbstx.t00z": datetime(2026, 1, 25, 3, 40, tzinfo=UTC),
    }

    class S3:
        def list_objects_v2(self, Bucket, Prefix):  # noqa: N803 - boto3's names
            t = posted.get(Prefix)
            return {"Contents": [{"LastModified": t}]} if t else {}

    run, key = run_for_day(S3(), day)
    assert run == datetime(2026, 1, 25, 0, tzinfo=UTC) and posted[key] < cutoff
    posted.pop("blend.20260125/00/text/blend_nbstx.t00z")
    assert run_for_day(S3(), day) is None  # nothing posted in time: no run, no leakage
