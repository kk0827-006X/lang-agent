from pathlib import Path
from fastapi.testclient import TestClient
from app.config import load_settings
from app.main import SESSION_COOKIE_NAME, create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


def _make_test_app(tmp_path: Path, token: str = "local-test-secret"):
    settings = load_settings(
        repo_root=REPO_ROOT,
        db_path=tmp_path / "api_test.db",
        packs_dir=REPO_ROOT / "packs",
        local_auth_token=token,
    )
    return create_app(settings)


def test_local_auth_cookie_and_bearer_access(tmp_path: Path) -> None:
    app = _make_test_app(tmp_path, token="secret-123")
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        unauth_res = client.get("/api/v1/health")
        assert unauth_res.status_code == 401

        session_res = client.post(
            "/api/v1/auth/session",
            headers={"Origin": "http://127.0.0.1:5173"},
        )
        assert session_res.status_code == 200
        assert session_res.json() == {"authenticated": True}
        assert SESSION_COOKIE_NAME in session_res.cookies

        health_res = client.get("/api/v1/health")
        assert health_res.status_code == 200
        health_data = health_res.json()
        assert health_data["status"] == "ok"
        assert health_data["database"]["strict"] is True
        assert health_data["database"]["fts5"] is True
        assert health_data["packs_count"] == 2
        assert health_data["plugins_count"] >= 1
        assert "provider" in health_data["llm_routes"]["fast"]
        assert "api_key" not in str(health_data)

        packs_res = client.get("/api/v1/packs")
        assert packs_res.status_code == 200
        pack_ids = {item["id"] for item in packs_res.json()["packs"]}
        assert pack_ids == {"lang-en", "lang-fr"}

        plugins_res = client.get("/api/v1/plugins")
        assert plugins_res.status_code == 200
        plugins_data = plugins_res.json()
        assert plugins_data["frozen"] is True
        assert any(p["plugin_id"] == "web_form" for p in plugins_data["plugins"])

    # 验证独立客户端通过 Bearer 凭证也可访问
    with TestClient(app, base_url="http://127.0.0.1:8000") as bearer_client:
        res = bearer_client.get(
            "/api/v1/health",
            headers={"Authorization": "Bearer secret-123"},
        )
        assert res.status_code == 200


def test_disallowed_host_and_origin_blocked(tmp_path: Path) -> None:
    app = _make_test_app(tmp_path, token="secret-456")
    with TestClient(app, base_url="http://127.0.0.1:8000") as client:
        bad_origin = client.post(
            "/api/v1/auth/session",
            headers={"Origin": "https://evil.example.com"},
        )
        assert bad_origin.status_code == 403

        bad_host = client.get(
            "/api/v1/health",
            headers={
                "Host": "evil.example.com:8000",
                "Authorization": "Bearer secret-456",
            },
        )
        assert bad_host.status_code == 403
