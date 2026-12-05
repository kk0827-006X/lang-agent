import os
import secrets
from pathlib import Path
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, Field, SecretStr

_PROVIDER_KEY_ENVS: dict[str, tuple[str, ...]] = {
    "openai": ("OPENAI_API_KEY",),
    "deepseek": ("DEEPSEEK_API_KEY",),
    "gemini": ("GEMINI_API_KEY",),
    "anthropic": ("ANTHROPIC_API_KEY",),
    "openrouter": ("OPENROUTER_API_KEY",),
    "siliconflow": ("SILICONFLOW_API_KEY",),
    "qwen": ("DASHSCOPE_API_KEY", "QWEN_API_KEY"),
}


def _clean_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _clean_lower(value: str | None) -> str | None:
    cleaned = _clean_str(value)
    return cleaned.lower() if cleaned is not None else None


def _infer_provider_from_model(model: str | None, *, ollama_only: bool = False) -> str | None:
    if not model or "/" not in model:
        return None
    prefix = model.split("/", 1)[0].strip().lower()
    if prefix in ("ollama", "ollama_chat"):
        return "ollama"
    if not ollama_only and prefix in _PROVIDER_KEY_ENVS:
        return prefix
    return None


def _first_non_empty(env: dict[str, str], keys: tuple[str, ...]) -> str | None:
    for key in keys:
        value = _clean_str(env.get(key))
        if value is not None:
            return value
    return None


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
    model_config = ConfigDict(frozen=True)

    provider: str | None = None
    model: str | None = None
    api_key: SecretStr | None = None
    base_url: str | None = None


# [导读] 应用全局不可变配置模型，集中保存路径、本地安全边界和各档 LLM 路由参数
class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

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
    model = explicit_model or default_model_id

    if explicit_provider is not None:
        provider: str | None = explicit_provider
    else:
        ollama_inferred = _infer_provider_from_model(explicit_model, ollama_only=True)
        provider = ollama_inferred or default_provider or _infer_provider_from_model(model)

    # [约束] 仅当该档位仍使用默认服务商时才继承通用 LLM_API_KEY / LLM_BASE_URL，防止跨服务商误传密钥
    uses_default_provider = (
        provider == default_provider
        and (explicit_provider is None or explicit_provider == default_provider)
    )

    provider_env_keys = _PROVIDER_KEY_ENVS.get(provider, ()) if provider else ()
    raw_api_key = (
        _clean_str(env.get(f"LLM_{tier_key}_API_KEY"))
        or _first_non_empty(env, provider_env_keys)
        or (default_api_key if uses_default_provider else None)
    )

    explicit_base_url = _clean_str(env.get(f"LLM_{tier_key}_BASE_URL"))
    if explicit_base_url is not None:
        base_url: str | None = explicit_base_url
    elif provider == "ollama":
        base_url = ollama_api_base
    elif uses_default_provider and default_base_url is not None:
        base_url = default_base_url
    else:
        base_url = None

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

    default_provider = (
        _clean_lower(env.get("LLM_PROVIDER"))
        or _infer_provider_from_model(llm_model_id)
        or ("custom" if llm_base_url else None)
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
