"""The app's startup hook runs through FastAPI's lifespan (on_event is deprecated)."""
from fastapi.testclient import TestClient

from app import main


def test_startup_runs_on_lifespan(monkeypatch):
    calls = []
    monkeypatch.setattr(main, "_startup", lambda: calls.append("startup"))
    with TestClient(main.app) as c:
        assert calls == ["startup"]
        assert c.get("/api/health").json()["ok"] is True


def test_startup_without_hosting_env_is_a_no_op(monkeypatch):
    monkeypatch.delenv("PERSIST_DATASET", raising=False)
    monkeypatch.setenv("AUTO_SYNC_ON_START", "0")
    with TestClient(main.app) as c:
        assert c.get("/api/health").status_code == 200
