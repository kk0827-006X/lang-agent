from pathlib import Path
import litellm
import pytest
from app.config import load_settings
from app.core.llm import PROVIDER_PRESETS, LlmClient

_ENV_VARS_TO_CLEAR = (
    "LLM_PROVIDER",
    "LLM_API_KEY",
    "LLM_MODEL_ID",
    "LLM_BASE_URL",
    "LLM_FAST_PROVIDER",
    "LLM_FAST_MODEL",
    "LLM_FAST_API_KEY",
    "LLM_FAST_BASE_URL",
    "LLM_VISION_PROVIDER",
    "LLM_VISION_MODEL",
    "LLM_VISION_API_KEY",
    "LLM_VISION_BASE_URL",
    "LLM_REVIEW_PROVIDER",
    "LLM_REVIEW_MODEL",
    "LLM_REVIEW_API_KEY",
    "LLM_REVIEW_BASE_URL",
    "OLLAMA_API_BASE",
    "OPENAI_API_KEY",
    "DEEPSEEK_API_KEY",
    "GEMINI_API_KEY",
    "ANTHROPIC_API_KEY",
    "OPENROUTER_API_KEY",
    "SILICONFLOW_API_KEY",
    "DASHSCOPE_API_KEY",
    "QWEN_API_KEY",
)


def _clear_llm_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for var in _ENV_VARS_TO_CLEAR:
        monkeypatch.delenv(var, raising=False)


def _make_repo(tmp_path: Path, env_text: str) -> Path:
    repo_root = tmp_path / "workspace" / "lang-agent"
    repo_root.mkdir(parents=True)
    (repo_root / ".env").write_text(env_text, encoding="utf-8")
    return repo_root


def test_backward_compatible_custom_base_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        """
LLM_API_KEY=sk-compat
LLM_MODEL_ID=deepseek-flash
LLM_BASE_URL=https://proxy.example.invalid/v1
""".strip(),
    )
    settings = load_settings(repo_root=repo_root, local_auth_token="tok")
    client = LlmClient(settings)
    summary = client.summary()

    for tier in ("fast", "vision", "review"):
        assert summary[tier]["provider"] == "custom"
        assert summary[tier]["model"] == "deepseek-flash"
        assert summary[tier]["configured"] is True

    kwargs = client.build_completion_kwargs("fast", [{"role": "user", "content": "hi"}])
    assert kwargs["custom_llm_provider"] == "openai"
    assert kwargs["api_base"] == "https://proxy.example.invalid/v1"
    assert kwargs["api_key"] == "sk-compat"


def test_multi_provider_per_tier_routing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        """
LLM_FAST_PROVIDER=deepseek
LLM_FAST_MODEL=deepseek/deepseek-chat
DEEPSEEK_API_KEY=sk-ds

LLM_VISION_PROVIDER=gemini
LLM_VISION_MODEL=gemini/gemini-2.5-flash
GEMINI_API_KEY=sk-gem

LLM_REVIEW_PROVIDER=ollama
LLM_REVIEW_MODEL=ollama/qwen2.5:14b
OLLAMA_API_BASE=http://127.0.0.1:11434
""".strip(),
    )
    settings = load_settings(repo_root=repo_root, local_auth_token="tok")
    client = LlmClient(settings)
    summary = client.summary()

    assert summary["fast"] == {
        "provider": "deepseek",
        "model": "deepseek/deepseek-chat",
        "is_ollama": False,
        "configured": True,
    }
    assert summary["vision"] == {
        "provider": "gemini",
        "model": "gemini/gemini-2.5-flash",
        "is_ollama": False,
        "configured": True,
    }
    assert summary["review"] == {
        "provider": "ollama",
        "model": "ollama/qwen2.5:14b",
        "is_ollama": True,
        "configured": True,
    }

    fast_kwargs = client.build_completion_kwargs("fast", [{"role": "user", "content": "hi"}])
    assert fast_kwargs["model"] == "deepseek-chat"
    assert fast_kwargs["custom_llm_provider"] == "deepseek"
    assert fast_kwargs["api_base"] == "https://api.deepseek.com"
    assert fast_kwargs["api_key"] == "sk-ds"

    vision_kwargs = client.build_completion_kwargs("vision", [{"role": "user", "content": "hi"}])
    assert vision_kwargs["model"] == "gemini-2.5-flash"
    assert vision_kwargs["custom_llm_provider"] == "gemini"
    assert "api_base" not in vision_kwargs
    assert vision_kwargs["api_key"] == "sk-gem"

    review_kwargs = client.build_completion_kwargs("review", [{"role": "user", "content": "hi"}])
    assert review_kwargs["model"] == "qwen2.5:14b"
    assert review_kwargs["custom_llm_provider"] == "ollama_chat"
    assert review_kwargs["api_base"] == "http://127.0.0.1:11434"
    assert "api_key" not in review_kwargs


def test_cross_provider_key_isolation_and_unknown_provider_fast_fail(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        """
LLM_PROVIDER=deepseek
LLM_API_KEY=sk-ds-only
LLM_MODEL_ID=deepseek-chat

LLM_VISION_PROVIDER=gemini
LLM_VISION_MODEL=gemini-2.5-flash
""".strip(),
    )
    settings = load_settings(repo_root=repo_root, local_auth_token="tok")
    client = LlmClient(settings)
    summary = client.summary()

    assert summary["fast"]["configured"] is True
    # 切换到 gemini 但未提供 GEMINI_API_KEY 时，禁止回退借用深度的 LLM_API_KEY
    assert summary["vision"]["provider"] == "gemini"
    assert summary["vision"]["configured"] is False

    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        client.build_completion_kwargs("vision", [{"role": "user", "content": "hi"}])

    bad_repo = _make_repo(
        tmp_path / "bad",
        """
LLM_PROVIDER=unknown_vendor
LLM_API_KEY=sk-123
LLM_MODEL_ID=some-model
""".strip(),
    )
    bad_settings = load_settings(repo_root=bad_repo, local_auth_token="tok")
    bad_client = LlmClient(bad_settings)
    with pytest.raises(ValueError, match="不支持的模型服务商"):
        bad_client.resolve_route("fast")


def test_all_provider_presets_resolve_with_litellm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_llm_env(monkeypatch)
    sample_models = {
        "openai": "gpt-4o-mini",
        "deepseek": "deepseek-chat",
        "gemini": "gemini-2.5-flash",
        "anthropic": "claude-3-7-sonnet-latest",
        "openrouter": "anthropic/claude-sonnet-4",
        "siliconflow": "Qwen/Qwen2.5-72B-Instruct",
        "qwen": "qwen-plus",
        "ollama": "qwen2.5:14b",
        "custom": "my-local-model",
    }
    assert set(sample_models.keys()) == set(PROVIDER_PRESETS.keys())

    for provider_name, model_name in sample_models.items():
        case_root = tmp_path / f"case_{provider_name}"
        lines = [
            f"LLM_PROVIDER={provider_name}",
            f"LLM_MODEL_ID={model_name}",
        ]
        if PROVIDER_PRESETS[provider_name].requires_api_key:
            lines.append("LLM_API_KEY=sk-preset-test")
        if provider_name == "custom":
            lines.append("LLM_BASE_URL=https://custom.example.invalid/v1")

        repo_root = _make_repo(case_root, "\n".join(lines))
        settings = load_settings(repo_root=repo_root, local_auth_token="tok")
        client = LlmClient(settings)
        kwargs = client.build_completion_kwargs("fast", [{"role": "user", "content": "hi"}])

        resolved_model, resolved_provider, _, resolved_base = litellm.get_llm_provider(
            model=kwargs["model"],
            custom_llm_provider=kwargs["custom_llm_provider"],
            api_base=kwargs.get("api_base"),
        )
        assert resolved_model == kwargs["model"]
        assert resolved_provider == PROVIDER_PRESETS[provider_name].litellm_provider
        assert resolved_base == kwargs.get("api_base")
