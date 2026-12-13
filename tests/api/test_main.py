import pandas as pd
from fastapi.testclient import TestClient

from api import main


def test_endpoints_return_json_without_a_database(monkeypatch):
    main._cache.clear()
    monkeypatch.setattr(main, "engine", lambda: None)
    q = main.queries
    monkeypatch.setattr(q, "price_locations", lambda e: ["HB_HUBAVG"])
    monkeypatch.setattr(
        q,
        "negative_price_hours",
        lambda e, loc, d: pd.DataFrame(
            {
                "market": ["RT"],
                "day": [pd.Timestamp("2026-12-11").date()],
                "negative_hours": [1.5],
                "min_price": [-3.0],
            }
        ),
    )
    c = TestClient(main.app)
    assert c.get("/api/health").json() == {"ok": True}
    r = c.get("/api/prices/negative", params={"location": "HB_HUBAVG"}).json()
    assert r["RT"]["hours"] == 1.5 and r["DA"] is None
    assert c.get("/api/prices/negative", params={"location": "NOPE"}).status_code == 404
    assert c.get("/api/forecast", params={"day": "2099-01-01"}).status_code == 400
