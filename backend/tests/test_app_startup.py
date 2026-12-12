"""The real FastAPI app must start with every optional integration configured (regression: v10 crashed at startup)."""
import os

from fastapi.testclient import TestClient


def test_app_starts_with_self_hosted_llm_configured(monkeypatch):
    monkeypatch.setenv("WARM_PROMPTS", "off")
    from app import main
    from app.nlu import local_llm
    monkeypatch.setattr(local_llm, "URL", "http://127.0.0.1:9")      # nothing listens: warm-up must just retry quietly
    with TestClient(main.app) as c:
        h = c.get("/api/health").json()
        assert h["ok"] and h["self_hosted_llm"]["url_configured"]
        langs = c.get("/api/languages").json()["languages"]
        assert len(langs) == 11 and "self-hosted" in langs[0]["nlu"]["fallback"][1]
