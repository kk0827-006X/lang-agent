import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
ORIGIN = "http://127.0.0.1:5173"
BASE_URL = "http://127.0.0.1:8000"
TEST_TOKEN = "local-test-bootstrap-token"
SESSION_URL = "/api/v1/auth/session"


def _make_test_app(
    tmp_path: Path, *, module_paths: tuple[str, ...] = ("plugins.web_form",)
) -> FastAPI:
    from app.main import create_app

    data_dir = tmp_path / "data"
    return create_app(
        Settings(
            repo_root=tmp_path,
            data_dir=data_dir,
            db_path=tmp_path / "api_test.db",
            packs_dir=REPO_ROOT / "packs",
            exports_dir=tmp_path / "exports",
            prompts_dir=tmp_path / "prompts",
            local_auth_token=SecretStr(TEST_TOKEN),
            trusted_input_plugins=module_paths,
        )
    )


def test_import_main_does_not_open_repo_env() -> None:
    script = """
import os
import sys
from pathlib import Path

repo_root = Path.cwd().parent
protected_paths = {repo_root / ".env", repo_root.parent / ".env"}

def reject_repo_env(event, args):
    if event == "open" and isinstance(args[0], (str, bytes)):
        if Path(os.fsdecode(args[0])).resolve() in protected_paths:
            raise AssertionError("应用导入时尝试读取真实配置")

sys.addaudithook(reject_repo_env)
from app.main import app
assert not hasattr(app.state, "settings")
"""
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=REPO_ROOT / "backend",
        env={
            **os.environ,
            "PYTHONDONTWRITEBYTECODE": "1",
            "PYTHON_DOTENV_DISABLED": "0",
            "LITELLM_MODE": "DEV",
        },
        capture_output=True,
        text=True,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    "credential",
    [
        {"X-Local-Bootstrap-Token": TEST_TOKEN},
        {"Authorization": f"bEaReR {TEST_TOKEN}"},
    ],
)
def test_local_auth_cookie_and_bearer_access(
    tmp_path: Path, credential: dict[str, str]
) -> None:
    from app.main import SESSION_COOKIE_NAME

    app = _make_test_app(tmp_path)
    with TestClient(app, base_url=BASE_URL) as client:
        assert client.get("/api/v1/health").status_code == 401

        session_res = client.post(SESSION_URL, headers={"Origin": ORIGIN, **credential})
        assert session_res.status_code == 200
        assert session_res.json() == {"authenticated": True}
        assert SESSION_COOKIE_NAME in session_res.cookies
        assert "httponly" in session_res.headers["set-cookie"].lower()
        assert client.post(SESSION_URL, headers={"Origin": ORIGIN}).status_code == 401

        health_res = client.get("/api/v1/health")
        assert health_res.status_code == 200
        health_data = health_res.json()
        assert health_data["status"] == "ok"
        assert health_data["database"]["strict"] is True
        assert health_data["database"]["fts5"] is True
        assert health_data["packs_count"] == 2
        assert health_data["plugins_count"] == 1
        assert "provider" in health_data["llm_routes"]["fast"]
        assert "api_key" not in str(health_data)

        packs_res = client.get("/api/v1/packs")
        assert packs_res.status_code == 200
        assert {item["id"] for item in packs_res.json()["packs"]} == {"lang-en", "lang-fr"}

        plugins_res = client.get("/api/v1/plugins")
        assert plugins_res.status_code == 200
        assert plugins_res.json()["frozen"] is True
        assert plugins_res.json()["plugins"][0]["plugin_id"] == "web_form"

    with TestClient(app, base_url=BASE_URL) as client:
        assert client.get(
            "/api/v1/health", headers={"Authorization": f"Bearer {TEST_TOKEN}"}
        ).status_code == 200


@pytest.mark.parametrize("origin", [None, "", "https://example.invalid"])
def test_session_rejects_missing_or_disallowed_origin(tmp_path: Path, origin: str | None) -> None:
    headers = {"X-Local-Bootstrap-Token": TEST_TOKEN}
    if origin is not None:
        headers["Origin"] = origin
    with TestClient(_make_test_app(tmp_path), base_url=BASE_URL) as client:
        assert client.post(SESSION_URL, headers=headers).status_code == 403


@pytest.mark.parametrize(
    "credential",
    [{}, {"X-Local-Bootstrap-Token": "wrong"}, {"Authorization": "Bearer wrong"}],
)
def test_session_rejects_missing_or_wrong_credential(
    tmp_path: Path, credential: dict[str, str]
) -> None:
    with TestClient(_make_test_app(tmp_path), base_url=BASE_URL) as client:
        response = client.post(SESSION_URL, headers={"Origin": ORIGIN, **credential})
        assert response.status_code == 401
        assert "set-cookie" not in response.headers


@pytest.mark.parametrize(
    "host",
    [
        "example.invalid:8000",
        "[::1",
        "user@localhost:8000",
        "user:secret@localhost:8000",
        "localhost/path",
        "localhost?x=1",
        "localhost#",
        "localhost:99999",
        "localhost:invalid",
        "localhost:",
        "localhost\t",
    ],
)
def test_rejects_invalid_host(tmp_path: Path, host: str) -> None:
    with TestClient(_make_test_app(tmp_path), base_url=BASE_URL) as client:
        response = client.get(
            "/api/v1/health", headers={"Host": host, "Authorization": f"Bearer {TEST_TOKEN}"}
        )
        assert response.status_code == 403


@pytest.mark.parametrize("existing", [False, True])
def test_writes_bootstrap_token_with_private_permissions(tmp_path: Path, existing: bool) -> None:
    token_path = tmp_path / "data" / ".local_auth_token"
    if existing:
        token_path.parent.mkdir()
        token_path.write_text("previous-token", encoding="utf-8")
        token_path.chmod(0o644)

    with TestClient(_make_test_app(tmp_path), base_url=BASE_URL):
        assert token_path.read_text(encoding="utf-8") == TEST_TOKEN
        assert stat.S_IMODE(token_path.stat().st_mode) == 0o600
        assert list(token_path.parent.iterdir()) == [token_path]


def test_app_instances_have_independent_plugin_registries(tmp_path: Path) -> None:
    first_app = _make_test_app(tmp_path / "first")
    second_app = _make_test_app(tmp_path / "second", module_paths=())
    headers = {"Authorization": f"Bearer {TEST_TOKEN}"}

    with TestClient(first_app, base_url=BASE_URL) as first:
        with TestClient(second_app, base_url=BASE_URL) as second:
            response = second.get("/api/v1/plugins", headers=headers)
            assert response.status_code == 200
            assert response.json() == {"frozen": True, "plugins": []}
        response = first.get("/api/v1/plugins", headers=headers)
        assert response.status_code == 200
        assert response.json()["plugins"][0]["plugin_id"] == "web_form"
