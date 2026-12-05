import os
import secrets
from pathlib import Path
from dotenv import dotenv_values
from pydantic import BaseModel, ConfigDict, SecretStr


def _clean_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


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
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_model_id: str | None = None
    llm_fast_model: str | None = None
    llm_vision_model: str | None = None
    llm_review_model: str | None = None
    ollama_api_base: str = "http://127.0.0.1:11434"
    trusted_input_plugins: tuple[str, ...] = ("plugins.web_form",)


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
    llm_model_id = _clean_str(env.get("LLM_MODEL_ID"))
    llm_fast_model = _clean_str(env.get("LLM_FAST_MODEL")) or llm_model_id
    llm_vision_model = _clean_str(env.get("LLM_VISION_MODEL")) or llm_model_id
    llm_review_model = _clean_str(env.get("LLM_REVIEW_MODEL")) or llm_model_id

    return Settings(
        repo_root=resolved_root,
        data_dir=data_dir,
        db_path=resolved_db_path,
        packs_dir=resolved_packs_dir,
        exports_dir=resolved_root / "exports",
        prompts_dir=resolved_root / "backend" / "app" / "prompts",
        local_auth_token=resolved_token,
        llm_api_key=SecretStr(raw_api_key) if raw_api_key else None,
        llm_base_url=_clean_str(env.get("LLM_BASE_URL")),
        llm_model_id=llm_model_id,
        llm_fast_model=llm_fast_model,
        llm_vision_model=llm_vision_model,
        llm_review_model=llm_review_model,
        ollama_api_base=_clean_str(env.get("OLLAMA_API_BASE")) or "http://127.0.0.1:11434",
    )
