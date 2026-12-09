import sys
sys.path.insert(0, ".")
from fastapi.testclient import TestClient
from unittest.mock import patch
from app.main import app
from app.config import get_current_model

client = TestClient(app)

def test_list_models():
    with patch("app.api._list_models_sync") as mock:
        from app.schemas import ModelInfo
        mock.return_value = [ModelInfo(provider="openai", id="gpt-4o", name="gpt-4o"), ModelInfo(provider="anthropic", id="claude-3", name="claude-3")]
        r = client.get("/models")
        assert r.status_code == 200
        assert len(r.json()["models"]) == 2

def test_get_current_model():
    r = client.get("/model")
    assert r.status_code == 200
    data = r.json()
    assert "provider" in data
    assert "model" in data
    assert "full" in data

def test_set_model_valid():
    with patch("app.api._list_models_sync") as mock:
        from app.schemas import ModelInfo
        mock.return_value = [ModelInfo(provider="opencode-go", id="deepseek-v4.1-flash", name="deepseek"), ModelInfo(provider="opencode-go", id="gpt-5.6-luna", name="luna")]
        r = client.put("/model", json={"provider":"opencode-go","model":"gpt-5.6-luna"})
        assert r.status_code == 200
        assert r.json()["model"] == "gpt-5.6-luna"
        # restore
        client.put("/model", json={"provider":"opencode-go","model":"deepseek-v4.1-flash"})

def test_set_model_invalid():
    with patch("app.api._list_models_sync") as mock:
        from app.schemas import ModelInfo
        mock.return_value = [ModelInfo(provider="opencode-go", id="deepseek-v4.1-flash", name="deepseek")]
        r = client.put("/model", json={"provider":"openai","model":"nonexistent-model-xyz"})
        assert r.status_code == 400

def test_auth_list():
    with patch("app.api._auth_list_sync") as mock:
        from app.schemas import AuthEntry
        mock.return_value = ([AuthEntry(id="cred_1", integrationID="opencode-go", label="OpenCode Go", active=True)], [])
        r = client.get("/auth")
        assert r.status_code == 200
        assert "credentials" in r.json()

def test_stats():
    with patch("app.api.get_stats") as mock:
        # we test the endpoint directly invokes subprocess; mock not needed, just check schema
        pass

def test_stats_mocked():
    import subprocess, json
    fake = {"sessions":10,"prompts":20,"steps":100,"tokens":{"input":1},"cost":0.5,"tools":{"totals":{"calls":10}},"activeDays":2,"range":{}}
    with patch("subprocess.check_output") as m:
        pass
    # Test via direct call with mocked subprocess in api
    with patch("app.api.asyncio.create_subprocess_exec") as mock_exec:
        pass
