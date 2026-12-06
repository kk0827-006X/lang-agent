import os
import secrets
from pathlib import Path

from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from app.core.providers import (
    detect_provider,
    get_provider_preset,
    infer_provider_from_base_url,
    infer_provider_from_model,
    resolve_provider_env,
)

AGGREGATOR_PROVIDERS = frozenset({"openrouter", "siliconflow", "custom"})


def _clean_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _clean_lower(value: str | None) -> str | None:
    cleaned = _clean_str(value)
    return cleaned.lower() if cleaned is not None else None


def _validate_provider(value: str | None) -> str | None:
    cleaned = _clean_str(value)
    return get_provider_preset(cleaned).name if cleaned else None


# [导读] 按“进程环境变量 > 当前仓库 .env > 上级目录 ../.env”合并配置，避免泄露或重复填写密钥
def _read_merged_env(repo_root: Path) -> dict[str, str]:
    parent_env_path = repo_root.parent / ".env"
    local_env_path = repo_root / ".env"

    merged: dict[str, str] = {}
    for env_path in (parent_env_path, local_env_path):
        if env_path.is_file():
            for key, value in dotenv_values(env_path).items():
                if value is not None:
                    merged[key] = value

    for key, value in os.environ.items():
        merged[key] = value

    return merged


# [导读] 单个模型档位（fast/vision/review）的独立服务商与密钥配置
class LlmTierConfig(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)

    provider: str | None = None
    model: str | None = None
    api_key: SecretStr | None = None
    base_url: str | None = None

    _check_provider = field_validator("provider")(_validate_provider)


# [导读] 应用全局不可变配置模型，集中保存路径、本地安全边界和各档 LLM 路由参数
class Settings(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True)

    repo_root: Path
    data_dir: Path
    db_path: Path
    packs_dir: Path
    exports_dir: Path
    prompts_dir: Path
    host: str = "127.0.0.1"
    port: int = 8000
    allowed_hosts: tuple[str, ...] = ("127.0.0.1", "localhost")
    allowed_origins: tuple[str, ...] = (
        "http://127.0.0.1:8000",
        "http://localhost:8000",
        "http://127.0.0.1:5173",
        "http://localhost:5173",
    )
    local_auth_token: SecretStr
    llm_provider: str | None = None
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_model_id: str | None = None
    llm_fast: LlmTierConfig = Field(default_factory=LlmTierConfig)
    llm_vision: LlmTierConfig = Field(default_factory=LlmTierConfig)
    llm_review: LlmTierConfig = Field(default_factory=LlmTierConfig)
    ollama_api_base: str = "http://127.0.0.1:11434"
    trusted_input_plugins: tuple[str, ...] = ("plugins.web_form",)

    _check_provider = field_validator("llm_provider")(_validate_provider)


def _resolve_tier_config(
    env: dict[str, str],
    tier_key: str,
    *,
    default_provider: str | None,
    default_model_id: str | None,
    default_api_key: str | None,
    default_base_url: str | None,
    ollama_api_base: str,
) -> LlmTierConfig:
    explicit_provider = _clean_lower(env.get(f"LLM_{tier_key}_PROVIDER"))
    explicit_model = _clean_str(env.get(f"LLM_{tier_key}_MODEL"))
    explicit_base_url = _clean_str(env.get(f"LLM_{tier_key}_BASE_URL"))
    model = explicit_model or default_model_id
    model_provider = infer_provider_from_model(explicit_model)

    if explicit_provider is not None:
        provider: str | None = explicit_provider
    elif model_provider == "ollama":
        provider = "ollama"
    elif (url_inferred := infer_provider_from_base_url(explicit_base_url)) is not None and (
        url_inferred != "custom" or default_provider != "ollama"
    ):
        provider = url_inferred
    elif model_provider is not None and default_provider not in AGGREGATOR_PROVIDERS:
        provider = model_provider
    elif default_provider is not None:
        provider = default_provider
    elif explicit_model is not None:
        provider = detect_provider(env, model=explicit_model, allow_single_key_inference=True)
    else:
        provider = None

    raw_api_key, base_url = resolve_provider_env(
        provider,
        env,
        tier_key=tier_key,
        uses_default_provider=provider == default_provider,
        default_api_key=default_api_key,
        default_base_url=default_base_url,
        ollama_api_base=ollama_api_base,
    )

    return LlmTierConfig(
        provider=provider,
        model=model,
        api_key=SecretStr(raw_api_key) if raw_api_key else None,
        base_url=base_url,
    )


def load_settings(
    *,
    repo_root: Path | None = None,
    db_path: Path | None = None,
    packs_dir: Path | None = None,
    local_auth_token: str | None = None,
) -> Settings:
    resolved_root = (
        repo_root.resolve()
        if repo_root is not None
        else Path(__file__).resolve().parents[2]
    )
    env = _read_merged_env(resolved_root)

    data_dir = resolved_root / "data"
    env_db_path = _clean_str(env.get("LANG_AGENT_DB_PATH"))
    resolved_db_path = (
        db_path.resolve()
        if db_path is not None
        else (Path(env_db_path).resolve() if env_db_path else data_dir / "lang_agent.db")
    )

    env_packs_dir = _clean_str(env.get("LANG_AGENT_PACKS_DIR"))
    resolved_packs_dir = (
        packs_dir.resolve()
        if packs_dir is not None
        else (Path(env_packs_dir).resolve() if env_packs_dir else resolved_root / "packs")
    )

    raw_token = _clean_str(local_auth_token) or _clean_str(env.get("LOCAL_AUTH_TOKEN"))
    resolved_token = SecretStr(raw_token if raw_token else secrets.token_urlsafe(32))

    raw_api_key = _clean_str(env.get("LLM_API_KEY"))
    llm_base_url = _clean_str(env.get("LLM_BASE_URL"))
    llm_model_id = _clean_str(env.get("LLM_MODEL_ID"))
    ollama_api_base = _clean_str(env.get("OLLAMA_API_BASE")) or "http://127.0.0.1:11434"

    default_provider = detect_provider(
        env,
        explicit_provider=env.get("LLM_PROVIDER"),
        model=llm_model_id,
        base_url=llm_base_url,
        allow_single_key_inference=True,
    )

    llm_fast = _resolve_tier_config(
        env,
        "FAST",
        default_provider=default_provider,
        default_model_id=llm_model_id,
        default_api_key=raw_api_key,
        default_base_url=llm_base_url,
        ollama_api_base=ollama_api_base,
    )
    llm_vision = _resolve_tier_config(
        env,
        "VISION",
        default_provider=default_provider,
        default_model_id=llm_model_id,
        default_api_key=raw_api_key,
        default_base_url=llm_base_url,
        ollama_api_base=ollama_api_base,
    )
    llm_review = _resolve_tier_config(
        env,
        "REVIEW",
        default_provider=default_provider,
        default_model_id=llm_model_id,
        default_api_key=raw_api_key,
        default_base_url=llm_base_url,
        ollama_api_base=ollama_api_base,
    )

    return Settings(
        repo_root=resolved_root,
        data_dir=data_dir,
        db_path=resolved_db_path,
        packs_dir=resolved_packs_dir,
        exports_dir=resolved_root / "exports",
        prompts_dir=resolved_root / "backend" / "app" / "prompts",
        local_auth_token=resolved_token,
        llm_provider=default_provider,
        llm_api_key=SecretStr(raw_api_key) if raw_api_key else None,
        llm_base_url=llm_base_url,
        llm_model_id=llm_model_id,
        llm_fast=llm_fast,
        llm_vision=llm_vision,
        llm_review=llm_review,
        ollama_api_base=ollama_api_base,
    )
