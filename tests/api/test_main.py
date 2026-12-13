from fastapi.testclient import TestClient

from api import main


def test_endpoints_return_json_without_a_database(monkeypatch):
    main._cache.clear()
    monkeypatch.setattr(main, "engine", lambda: None)
    q = main.queries
    monkeypatch.setattr(q, "price_locations", lambda e: ["HB_HUBAVG"])
    c = TestClient(main.app)
    assert c.get("/api/health").json() == {"ok": True}
    assert c.get("/api/forecast", params={"day": "2099-01-01"}).status_code == 400
