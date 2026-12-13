import pandas as pd
import pytest

from pipeline.schema import SchemaError, require
from pipeline.wind_region import REGIONS, region_rows


def test_require_names_every_missing_column():
    require(["a", "b"], ["a"], "src")
    with pytest.raises(SchemaError, match=r"src: missing \['c', 'd'\]"):
        require(["a", "b"], ["a", "c", "d"], "src")


def _regional(cop_hsl: bool = True) -> pd.DataFrame:
    df = pd.DataFrame({"Interval Start": pd.to_datetime(["2026-07-01 00:00"]).tz_localize("UTC")})
    for r in REGIONS:
        df[f"GEN {r}"] = [100.0]
        if cop_hsl:
            df[f"COP HSL {r}"] = [150.0]
    return df


def test_region_rows_take_capacity_from_cop_hsl():
    rows = region_rows(_regional(), None)
    assert len(rows) == len(REGIONS)
    assert {r["hsl_mw"] for r in rows} == {150.0}


def test_region_rows_refuse_a_posting_without_cop_hsl():
    # this used to store NULL capacity silently (the regional models then fell back)
    with pytest.raises(SchemaError, match="COP HSL"):
        region_rows(_regional(cop_hsl=False), None)


def test_load_zone_rows_refuse_a_renamed_zone():
    from pipeline.ercot import LOAD_ZONES, load_zone_rows

    df = pd.DataFrame({"Interval Start": pd.to_datetime(["2026-07-01 00:00"]).tz_localize("UTC")})
    for col in LOAD_ZONES:
        df[col] = [1.0]
    assert len(load_zone_rows(df)) == len(LOAD_ZONES)
    with pytest.raises(SchemaError, match="Far West"):
        load_zone_rows(df.rename(columns={"Far West": "FarWest"}))
