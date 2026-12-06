from pathlib import Path
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from app.config import load_settings
from app.core.llm import LlmClient
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]


@pytest.mark.live_llm
def test_live_onboarding_and_diary(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    # [约束] 只使用进程已配置的模型参数，避免从仓库读取凭证。
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    monkeypatch.setenv("LITELLM_LOG", "CRITICAL")
    monkeypatch.setenv("LANG_AGENT_DB_PATH", "")
    settings = load_settings(
        repo_root=tmp_path / "workspace" / "lang-agent",
        db_path=tmp_path / "live.db",
        packs_dir=REPO_ROOT / "packs",
        local_auth_token="local-live-integration",
    ).model_copy(update={"prompts_dir": REPO_ROOT / "backend" / "app" / "prompts"})
    routes = LlmClient(settings)
    if not all(routes.resolve_route(tier).configured for tier in ("review", "fast")):
        pytest.fail("请通过进程环境配置 review 和 fast 模型")

    with TestClient(
        create_app(settings), base_url="http://127.0.0.1:8000",
        headers={"Authorization": "Bearer local-live-integration"},
        raise_server_exceptions=False,
    ) as client:
        placement = client.post(
            "/api/v1/profiles/profile_en/onboarding/evaluate",
            headers={"Idempotency-Key": "live-placement"},
            json={
                "interests": ["cooking"],
                "self_level": "A2",
                "answers": [
                    {
                        "kind": "listening",
                        "question": "Heard: 'I made soup with carrots, onions and beans.' What did the speaker make?",
                        "answer": "Soup with carrots, onions and beans.",
                    },
                    {
                        "kind": "expression",
                        "question": "How would you ask for the recipe?",
                        "answer": "Could you tell me how you made this soup?",
                    },
                ],
            },
        )
        assert placement.status_code == 200
        assert placement.json()["profile"]["onboarding_completed"] is True
        assert len(placement.json()["evaluation"]["radar"]) == 5
        profile = client.get("/api/v1/profiles/profile_en")
        assert profile.status_code == 200
        assert profile.json()["last_evaluation"] == placement.json()["evaluation"]

        created = client.post(
            "/api/v1/scenes",
            headers={"Idempotency-Key": "live-diary"},
            files={
                "profile_id": (None, "profile_en"),
                "source_type": (None, "diary"),
                "title": (None, "Ordering coffee"),
                "raw_text": (None, "I asked the barista if I could get an iced latte without sugar."),
            },
        )
        assert created.status_code == 202
        receipt = created.json()
        deadline = monotonic() + 120
        while monotonic() < deadline:
            response = client.get(f'/api/v1/jobs/{receipt["job_id"]}')
            assert response.status_code == 200
            job = response.json()
            if job["status"] == "failed":
                pytest.fail(f'场景提炼失败。{job["error_message"]}')
            if job["status"] == "succeeded":
                scene = client.get(f'/api/v1/scenes/{receipt["scene_id"]}').json()
                assert scene["extract_status"] == "ready"
                assert 1 <= len(scene["cards"]) <= 12
                return
            sleep(0.25)
        pytest.fail("场景提炼超时")
