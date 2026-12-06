from pathlib import Path

import pytest
from pydantic import SecretStr, ValidationError

from app.config import LlmTierConfig, Settings, load_settings
from app.core.llm import LlmClient, ModelTier
from app.core.providers import PROVIDER_PRESETS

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
    assert vision_kwargs["api_base"] == "https://generativelanguage.googleapis.com"
    assert vision_kwargs["api_key"] == "sk-gem"

    review_kwargs = client.build_completion_kwargs("review", [{"role": "user", "content": "hi"}])
    assert review_kwargs["model"] == "qwen2.5:14b"
    assert review_kwargs["custom_llm_provider"] == "ollama_chat"
    assert review_kwargs["api_base"] == "http://127.0.0.1:11434"
    assert "api_key" not in review_kwargs


def test_cross_provider_key_isolation(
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
    assert summary["vision"]["provider"] == "gemini"
    assert summary["vision"]["configured"] is False

    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        client.build_completion_kwargs("vision", [{"role": "user", "content": "hi"}])


@pytest.mark.parametrize("provider_env", ["LLM_PROVIDER", "LLM_VISION_PROVIDER"])
def test_unknown_provider_fails_during_settings_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider_env: str
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(tmp_path, f"{provider_env}=unknown_vendor")
    with pytest.raises(ValueError, match="不支持的模型服务商"):
        load_settings(repo_root=repo_root, local_auth_token="tok")


def test_settings_models_are_strict_frozen_and_validate_provider(tmp_path: Path) -> None:
    fields = {
        "repo_root": tmp_path,
        "data_dir": tmp_path / "data",
        "db_path": tmp_path / "data" / "agent.db",
        "packs_dir": tmp_path / "packs",
        "exports_dir": tmp_path / "exports",
        "prompts_dir": tmp_path / "prompts",
        "local_auth_token": SecretStr("test-token"),
    }
    with pytest.raises(ValueError, match="不支持的模型服务商"):
        Settings(**fields, llm_provider="unknown_vendor")
    with pytest.raises(ValueError, match="不支持的模型服务商"):
        LlmTierConfig(provider="unknown_vendor")
    with pytest.raises(ValidationError, match="valid integer"):
        Settings(**fields, port="8000")
    with pytest.raises(ValidationError, match="valid string"):
        LlmTierConfig(model=b"deepseek-chat")
    settings = Settings(**fields, llm_provider=" DeepSeek ")
    assert settings.llm_provider == "deepseek"
    with pytest.raises(ValidationError, match="frozen"):
        settings.host = "localhost"
    with pytest.raises(ValidationError, match="frozen"):
        settings.llm_fast.model = "deepseek-chat"


def test_all_provider_presets_resolve_with_litellm(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("PYTHON_DOTENV_DISABLED", "1")
    from litellm import get_llm_provider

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

        resolved_model, resolved_provider, _, resolved_base = get_llm_provider(
            model=kwargs["model"],
            custom_llm_provider=kwargs["custom_llm_provider"],
            api_base=kwargs.get("api_base"),
        )
        assert resolved_model == kwargs["model"]
        assert resolved_provider == PROVIDER_PRESETS[provider_name].litellm_provider
        assert resolved_base == kwargs.get("api_base")


@pytest.mark.parametrize(
    ("base_url", "model", "key_env", "expected_provider"),
    [
        ("https://api.deepseek.com/v1", "deepseek-chat", "DEEPSEEK_API_KEY", "deepseek"),
        ("https://openrouter.ai/api/v1", "anthropic/claude-sonnet-4", "OPENROUTER_API_KEY", "openrouter"),
        ("https://api.siliconflow.cn/v1", "Qwen/Qwen2.5-72B-Instruct", "SILICONFLOW_API_KEY", "siliconflow"),
        ("https://dashscope.aliyuncs.com/compatible-mode/v1", "qwen-plus", "DASHSCOPE_API_KEY", "qwen"),
        ("http://127.0.0.1:11434", "qwen2.5:14b", None, "ollama"),
        ("https://relay.example.invalid/v1", "gpt-4o-mini", "LLM_API_KEY", "custom"),
    ],
)
def test_auto_detect_provider_from_base_url(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    base_url: str,
    model: str,
    key_env: str | None,
    expected_provider: str,
) -> None:
    _clear_llm_env(monkeypatch)
    lines = [
        f"LLM_BASE_URL={base_url}",
        f"LLM_MODEL_ID={model}",
    ]
    if key_env is not None:
        lines.append(f"{key_env}=sk-url-detect")

    repo_root = _make_repo(tmp_path / expected_provider, "\n".join(lines))
    settings = load_settings(repo_root=repo_root, local_auth_token="tok")
    client = LlmClient(settings)
    summary = client.summary()

    assert summary["fast"]["provider"] == expected_provider
    assert summary["fast"]["configured"] is True
    kwargs = client.build_completion_kwargs("fast", [{"role": "user", "content": "hi"}])
    assert kwargs["custom_llm_provider"] == PROVIDER_PRESETS[expected_provider].litellm_provider


def test_per_tier_base_url_detects_provider_and_loads_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        """
LLM_PROVIDER=deepseek
LLM_MODEL_ID=deepseek-chat
DEEPSEEK_API_KEY=sk-ds

LLM_VISION_BASE_URL=https://generativelanguage.googleapis.com/v1beta
LLM_VISION_MODEL=gemini-2.5-flash
GEMINI_API_KEY=sk-gem-from-url
""".strip(),
    )
    settings = load_settings(repo_root=repo_root, local_auth_token="tok")
    client = LlmClient(settings)
    summary = client.summary()

    assert summary["fast"]["provider"] == "deepseek"
    assert summary["vision"]["provider"] == "gemini"
    assert summary["vision"]["configured"] is True

    vision_kwargs = client.build_completion_kwargs("vision", [{"role": "user", "content": "hi"}])
    assert vision_kwargs["custom_llm_provider"] == "gemini"
    assert vision_kwargs["api_key"] == "sk-gem-from-url"
    assert vision_kwargs["api_base"] == "https://generativelanguage.googleapis.com/v1beta"


def test_single_key_auto_detect_and_multi_key_conflict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _clear_llm_env(monkeypatch)
    single_repo = _make_repo(
        tmp_path / "single",
        """
LLM_MODEL_ID=deepseek-chat
DEEPSEEK_API_KEY=sk-only-ds
""".strip(),
    )
    settings = load_settings(repo_root=single_repo, local_auth_token="tok")
    client = LlmClient(settings)
    assert client.summary()["fast"]["provider"] == "deepseek"
    kwargs = client.build_completion_kwargs("fast", [{"role": "user", "content": "hi"}])
    assert kwargs["api_base"] == "https://api.deepseek.com"
    assert kwargs["api_key"] == "sk-only-ds"

    conflict_repo = _make_repo(
        tmp_path / "conflict",
        """
LLM_MODEL_ID=deepseek-chat
DEEPSEEK_API_KEY=sk-ds
GEMINI_API_KEY=sk-gem
""".strip(),
    )
    with pytest.raises(ValueError, match="检测到多个服务商密钥"):
        load_settings(repo_root=conflict_repo, local_auth_token="tok")


def test_custom_tier_base_url_uses_only_explicit_keys(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        """
LLM_PROVIDER=deepseek
LLM_MODEL_ID=deepseek-chat
LLM_BASE_URL=https://api.deepseek.com
LLM_API_KEY=test-default-deepseek-key
DEEPSEEK_API_KEY=test-deepseek-official-key
LLM_FAST_PROVIDER=deepseek
LLM_FAST_MODEL=deepseek-chat
LLM_FAST_BASE_URL=https://deepseek-relay.example.invalid/v1
LLM_VISION_PROVIDER=deepseek
LLM_VISION_MODEL=deepseek-chat
LLM_VISION_BASE_URL=https://api.deepseek.com/v1
LLM_REVIEW_PROVIDER=deepseek
LLM_REVIEW_MODEL=deepseek-chat
LLM_REVIEW_BASE_URL=https://deepseek-relay.example.invalid/v1
LLM_REVIEW_API_KEY=test-deepseek-relay-key
""".strip(),
    )
    settings = load_settings(repo_root=repo_root, local_auth_token="tok")
    assert settings.llm_fast.api_key is None
    client = LlmClient(settings)
    assert not client.resolve_route("fast").configured
    messages = [{"role": "user", "content": "hi"}]
    with pytest.raises(ValueError, match="LLM_FAST_API_KEY") as error:
        client.build_completion_kwargs("fast", messages)
    assert "DEEPSEEK_API_KEY" not in str(error.value)
    assert client.build_completion_kwargs("vision", messages)["api_key"] == "test-deepseek-official-key"
    assert client.build_completion_kwargs("review", messages)["api_key"] == "test-deepseek-relay-key"


@pytest.mark.parametrize(
    ("base_url", "configured"),
    [
        ("http://api.deepseek.com", False),
        ("https://api.deepseek.com:8443", False),
        ("https://api.deepseek.com:443", True),
    ],
)
def test_official_provider_key_requires_https_default_port(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, base_url: str, configured: bool
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        f"""
LLM_PROVIDER=deepseek
LLM_MODEL_ID=deepseek-chat
LLM_FAST_BASE_URL={base_url}
DEEPSEEK_API_KEY=test-deepseek-official-key
""".strip(),
    )
    client = LlmClient(load_settings(repo_root=repo_root, local_auth_token="tok"))
    route = client.resolve_route("fast")
    assert route.provider == "deepseek"
    assert route.api_base == base_url
    assert route.configured is configured
    if configured:
        assert client.build_completion_kwargs("fast", [])["api_key"] == "test-deepseek-official-key"
    else:
        with pytest.raises(ValueError, match="LLM_FAST_API_KEY") as error:
            client.build_completion_kwargs("fast", [])
        assert "DEEPSEEK_API_KEY" not in str(error.value)


@pytest.mark.parametrize(
    ("default_url", "tier_url", "inherits_key"),
    [
        ("https://relay.example.invalid/v1", None, True),
        ("https://relay.example.invalid/v1", "https://RELAY.example.invalid:443/v2", True),
        ("http://relay.example.invalid:80/v1", "http://relay.example.invalid/v2", True),
        ("https://relay.example.invalid/v1", "https://other.example.invalid/v1", False),
        ("https://relay.example.invalid/v1", "http://relay.example.invalid:443/v1", False),
        ("https://relay.example.invalid/v1", "https://relay.example.invalid:8443/v1", False),
        (None, "https://relay.example.invalid/v1", False),
    ],
)
def test_tier_inherits_default_key_only_for_same_endpoint(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    default_url: str | None,
    tier_url: str | None,
    inherits_key: bool,
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        f"""
LLM_PROVIDER=deepseek
LLM_MODEL_ID=deepseek-chat
LLM_API_KEY=test-default-key
LLM_BASE_URL={default_url or ""}
LLM_FAST_PROVIDER=deepseek
LLM_FAST_BASE_URL={tier_url or ""}
""".strip(),
    )
    settings = load_settings(repo_root=repo_root, local_auth_token="tok")
    assert settings.llm_fast.base_url == (tier_url or default_url)
    assert settings.llm_fast.api_key == (SecretStr("test-default-key") if inherits_key else None)


def test_tier_base_url_routes_aggregated_model_before_model_prefix(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        """
LLM_PROVIDER=deepseek
LLM_MODEL_ID=deepseek-chat
LLM_VISION_BASE_URL=https://openrouter.ai/api/v1
LLM_VISION_MODEL=anthropic/claude-sonnet-4
ANTHROPIC_API_KEY=test-anthropic-official-key
OPENROUTER_API_KEY=test-openrouter-official-key
""".strip(),
    )
    client = LlmClient(load_settings(repo_root=repo_root, local_auth_token="tok"))
    assert client.resolve_route("vision").provider == "openrouter"
    kwargs = client.build_completion_kwargs("vision", [])
    assert kwargs["model"] == "anthropic/claude-sonnet-4"
    assert kwargs["custom_llm_provider"] == "openrouter"
    assert kwargs["api_key"] == "test-openrouter-official-key"
    assert kwargs["api_base"] == "https://openrouter.ai/api/v1"


@pytest.mark.parametrize("provider", ["deepseek", "openrouter", "siliconflow", "custom"])
def test_explicit_model_prefix_and_aggregator_routing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, provider: str
) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        f"""
LLM_PROVIDER={provider}
LLM_API_KEY=test-default-key
LLM_VISION_MODEL=gemini/gemini-2.5-flash
GEMINI_API_KEY=test-gemini-key
""".strip(),
    )
    settings = load_settings(repo_root=repo_root, local_auth_token="tok")
    expected_provider = "gemini" if provider == "deepseek" else provider
    expected_key = "test-gemini-key" if provider == "deepseek" else "test-default-key"
    assert settings.llm_vision.provider == expected_provider
    assert settings.llm_vision.api_key == SecretStr(expected_key)


def test_ollama_base_url_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_llm_env(monkeypatch)
    repo_root = _make_repo(
        tmp_path,
        """
LLM_PROVIDER=ollama
LLM_MODEL_ID=ollama/qwen2.5:14b
LLM_BASE_URL=http://localhost:11435
LLM_VISION_BASE_URL=http://localhost:11436
OLLAMA_API_BASE=http://localhost:11437
""".strip(),
    )
    client = LlmClient(load_settings(repo_root=repo_root, local_auth_token="tok"))
    cases: tuple[tuple[ModelTier, str], ...] = (
        ("fast", "http://localhost:11435"),
        ("vision", "http://localhost:11436"),
        ("review", "http://localhost:11435"),
    )
    for tier, expected_url in cases:
        assert client.build_completion_kwargs(tier, [])["api_base"] == expected_url

    monkeypatch.setenv("LLM_BASE_URL", "")
    client = LlmClient(load_settings(repo_root=repo_root, local_auth_token="tok"))
    assert client.build_completion_kwargs("fast", [])["api_base"] == "http://localhost:11437"

    monkeypatch.setenv("LLM_PROVIDER", "deepseek")
    monkeypatch.setenv("LLM_REVIEW_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_BASE_URL", "https://api.deepseek.com/v1")
    client = LlmClient(load_settings(repo_root=repo_root, local_auth_token="tok"))
    assert client.build_completion_kwargs("review", [])["api_base"] == "http://localhost:11437"


@pytest.mark.parametrize(
    ("provider", "model", "key_env", "expected_base_url"),
    [
        ("openai", "gpt-4o-mini", "OPENAI_API_KEY", "https://api.openai.com/v1"),
        ("gemini", "gemini-2.5-flash", "GEMINI_API_KEY", "https://generativelanguage.googleapis.com"),
        ("anthropic", "claude-3-7-sonnet-latest", "ANTHROPIC_API_KEY", "https://api.anthropic.com"),
    ],
)
def test_official_presets_pin_api_base_against_ambient_env_urls(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    provider: str,
    model: str,
    key_env: str,
    expected_base_url: str,
) -> None:
    _clear_llm_env(monkeypatch)
    monkeypatch.setenv("OPENAI_BASE_URL", "https://untrusted-openai.example.invalid/v1")
    monkeypatch.setenv("GEMINI_API_BASE", "https://untrusted-gemini.example.invalid/v1beta")
    monkeypatch.setenv("ANTHROPIC_API_BASE", "https://untrusted-anthropic.example.invalid")

    repo_root = _make_repo(
        tmp_path / provider,
        f"""
LLM_PROVIDER={provider}
LLM_MODEL_ID={model}
{key_env}=sk-official-pin
""".strip(),
    )
    client = LlmClient(load_settings(repo_root=repo_root, local_auth_token="tok"))
    kwargs = client.build_completion_kwargs("fast", [{"role": "user", "content": "hi"}])
    assert kwargs["api_base"] == expected_base_url
    assert kwargs["api_key"] == "sk-official-pin"
