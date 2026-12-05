from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import urlsplit


def _clean_str(value: str | None) -> str | None:
    if value is None:
        return None
    stripped = value.strip()
    return stripped if stripped else None


def _clean_lower(value: str | None) -> str | None:
    cleaned = _clean_str(value)
    return cleaned.lower() if cleaned is not None else None


@dataclass(frozen=True, slots=True)
class ProviderPreset:
    name: str
    litellm_provider: str
    default_base_url: str | None
    api_key_envs: tuple[str, ...]
    base_url_hosts: tuple[str, ...] = ()
    requires_api_key: bool = True
    openai_compatible: bool = False


# [导读] 服务商预设注册表：作为唯一真相源，集中定义厂商协议、默认地址、域名特征和密钥环境变量
PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "openai": ProviderPreset(
        name="openai",
        litellm_provider="openai",
        default_base_url=None,
        api_key_envs=("OPENAI_API_KEY",),
        base_url_hosts=("api.openai.com",),
        openai_compatible=True,
    ),
    "deepseek": ProviderPreset(
        name="deepseek",
        litellm_provider="deepseek",
        default_base_url="https://api.deepseek.com",
        api_key_envs=("DEEPSEEK_API_KEY",),
        base_url_hosts=("api.deepseek.com",),
        openai_compatible=True,
    ),
    "gemini": ProviderPreset(
        name="gemini",
        litellm_provider="gemini",
        default_base_url=None,
        api_key_envs=("GEMINI_API_KEY",),
        base_url_hosts=("generativelanguage.googleapis.com",),
    ),
    "anthropic": ProviderPreset(
        name="anthropic",
        litellm_provider="anthropic",
        default_base_url=None,
        api_key_envs=("ANTHROPIC_API_KEY",),
        base_url_hosts=("api.anthropic.com",),
    ),
    "openrouter": ProviderPreset(
        name="openrouter",
        litellm_provider="openrouter",
        default_base_url="https://openrouter.ai/api/v1",
        api_key_envs=("OPENROUTER_API_KEY",),
        base_url_hosts=("openrouter.ai",),
        openai_compatible=True,
    ),
    "siliconflow": ProviderPreset(
        name="siliconflow",
        litellm_provider="openai",
        default_base_url="https://api.siliconflow.cn/v1",
        api_key_envs=("SILICONFLOW_API_KEY",),
        base_url_hosts=("api.siliconflow.cn",),
        openai_compatible=True,
    ),
    "qwen": ProviderPreset(
        name="qwen",
        litellm_provider="openai",
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key_envs=("DASHSCOPE_API_KEY", "QWEN_API_KEY"),
        base_url_hosts=("dashscope.aliyuncs.com",),
        openai_compatible=True,
    ),
    "ollama": ProviderPreset(
        name="ollama",
        litellm_provider="ollama_chat",
        default_base_url="http://127.0.0.1:11434",
        api_key_envs=(),
        base_url_hosts=(),
        requires_api_key=False,
    ),
    "custom": ProviderPreset(
        name="custom",
        litellm_provider="openai",
        default_base_url=None,
        api_key_envs=(),
        base_url_hosts=(),
        openai_compatible=True,
    ),
}

_HOST_TO_PROVIDER: dict[str, str] = {
    host.lower(): preset.name
    for preset in PROVIDER_PRESETS.values()
    for host in preset.base_url_hosts
}


def get_provider_preset(provider: str) -> ProviderPreset:
    normalized = provider.strip().lower()
    preset = PROVIDER_PRESETS.get(normalized)
    if preset is None:
        supported = ", ".join(PROVIDER_PRESETS.keys())
        raise ValueError(f"不支持的模型服务商 {provider!r}，可选值: {supported}")
    return preset


def infer_provider_from_model(
    model: str | None,
    *,
    ollama_only: bool = False,
) -> str | None:
    cleaned = _clean_str(model)
    if not cleaned or "/" not in cleaned:
        return None
    prefix = cleaned.split("/", 1)[0].strip().lower()
    if prefix in ("ollama", "ollama_chat"):
        return "ollama"
    if not ollama_only and prefix in PROVIDER_PRESETS and prefix != "custom":
        return prefix
    return None


def infer_provider_from_base_url(base_url: str | None) -> str | None:
    cleaned = _clean_str(base_url)
    if not cleaned:
        return None
    target = cleaned if "://" in cleaned else f"//{cleaned}"
    parsed = urlsplit(target)
    hostname = parsed.hostname.lower() if parsed.hostname else None
    if not hostname:
        return None
    if hostname in ("127.0.0.1", "localhost", "::1") and parsed.port == 11434:
        return "ollama"
    if hostname in _HOST_TO_PROVIDER:
        return _HOST_TO_PROVIDER[hostname]
    return "custom"


def find_env_providers_with_keys(env: Mapping[str, str]) -> list[str]:
    matched: list[str] = []
    for preset in PROVIDER_PRESETS.values():
        if not preset.api_key_envs:
            continue
        if any(_clean_str(env.get(env_name)) is not None for env_name in preset.api_key_envs):
            matched.append(preset.name)
    return matched


# [导读] 4 级服务商自动推断：显式指定 -> ollama/ 前缀 -> base_url 域名/端口 -> 模型前缀 -> 唯一厂商密钥反推
def detect_provider(
    env: Mapping[str, str],
    *,
    explicit_provider: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    allow_single_key_inference: bool = True,
) -> str | None:
    explicit = _clean_lower(explicit_provider)
    if explicit is not None:
        return explicit

    ollama_inferred = infer_provider_from_model(model, ollama_only=True)
    if ollama_inferred is not None:
        return ollama_inferred

    # [约束] base_url 优先于裸模型前缀，避免把 OpenRouter 的 anthropic/... 模型误判为官方 Anthropic
    url_inferred = infer_provider_from_base_url(base_url)
    if url_inferred is not None:
        return url_inferred

    prefix_inferred = infer_provider_from_model(model, ollama_only=False)
    if prefix_inferred is not None:
        return prefix_inferred

    if allow_single_key_inference and _clean_str(base_url) is None:
        matched_keys = find_env_providers_with_keys(env)
        if len(matched_keys) == 1:
            return matched_keys[0]
        if len(matched_keys) > 1 and _clean_str(model) is not None:
            providers_text = ", ".join(matched_keys)
            raise ValueError(
                f"检测到多个服务商密钥 ({providers_text})，请在 .env 中显式指定 LLM_PROVIDER"
            )

    return None


# [导读] 服务商确认后主动查找对应密钥与接口地址，免去用户手动拼接 URL
def resolve_provider_env(
    provider: str | None,
    env: Mapping[str, str],
    *,
    tier_key: str | None = None,
    uses_default_provider: bool = False,
    default_api_key: str | None = None,
    default_base_url: str | None = None,
    ollama_api_base: str = "http://127.0.0.1:11434",
) -> tuple[str | None, str | None]:
    preset = PROVIDER_PRESETS.get(provider) if provider else None

    tier_api_key = _clean_str(env.get(f"LLM_{tier_key}_API_KEY")) if tier_key else None
    preset_api_key: str | None = None
    if preset is not None:
        for env_name in preset.api_key_envs:
            candidate = _clean_str(env.get(env_name))
            if candidate is not None:
                preset_api_key = candidate
                break

    # [约束] 仅当该档位仍归属默认服务商时才允许继承通用 LLM_API_KEY，防止跨服务商误传密钥
    raw_api_key = (
        tier_api_key
        or preset_api_key
        or (default_api_key if uses_default_provider else None)
    )

    tier_base_url = _clean_str(env.get(f"LLM_{tier_key}_BASE_URL")) if tier_key else None
    if tier_base_url is not None:
        resolved_base_url: str | None = tier_base_url
    elif provider == "ollama":
        resolved_base_url = ollama_api_base
    elif uses_default_provider and _clean_str(default_base_url) is not None:
        resolved_base_url = _clean_str(default_base_url)
    elif preset is not None:
        resolved_base_url = preset.default_base_url
    else:
        resolved_base_url = None

    return raw_api_key, resolved_base_url


def normalize_model_for_preset(model: str, preset: ProviderPreset) -> str:
    if "/" not in model:
        return model
    prefix, rest = model.split("/", 1)
    prefix_lower = prefix.lower()
    if preset.name == "ollama" and prefix_lower in ("ollama", "ollama_chat"):
        return rest
    if prefix_lower == preset.litellm_provider:
        return rest
    return model
