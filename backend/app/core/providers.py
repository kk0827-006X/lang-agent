from collections.abc import Mapping
from dataclasses import dataclass
from urllib.parse import SplitResult, urlsplit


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


# [导读] 服务商预设注册表：作为唯一真相源，集中定义厂商协议、默认地址、域名特征和密钥环境变量
PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "openai": ProviderPreset(
        name="openai",
        litellm_provider="openai",
        default_base_url="https://api.openai.com/v1",
        api_key_envs=("OPENAI_API_KEY",),
        base_url_hosts=("api.openai.com",),
    ),
    "deepseek": ProviderPreset(
        name="deepseek",
        litellm_provider="deepseek",
        default_base_url="https://api.deepseek.com",
        api_key_envs=("DEEPSEEK_API_KEY",),
        base_url_hosts=("api.deepseek.com",),
    ),
    "gemini": ProviderPreset(
        name="gemini",
        litellm_provider="gemini",
        default_base_url="https://generativelanguage.googleapis.com",
        api_key_envs=("GEMINI_API_KEY",),
        base_url_hosts=("generativelanguage.googleapis.com",),
    ),
    "anthropic": ProviderPreset(
        name="anthropic",
        litellm_provider="anthropic",
        default_base_url="https://api.anthropic.com",
        api_key_envs=("ANTHROPIC_API_KEY",),
        base_url_hosts=("api.anthropic.com",),
    ),
    "openrouter": ProviderPreset(
        name="openrouter",
        litellm_provider="openrouter",
        default_base_url="https://openrouter.ai/api/v1",
        api_key_envs=("OPENROUTER_API_KEY",),
        base_url_hosts=("openrouter.ai",),
    ),
    "siliconflow": ProviderPreset(
        name="siliconflow",
        litellm_provider="openai",
        default_base_url="https://api.siliconflow.cn/v1",
        api_key_envs=("SILICONFLOW_API_KEY",),
        base_url_hosts=("api.siliconflow.cn",),
    ),
    "qwen": ProviderPreset(
        name="qwen",
        litellm_provider="openai",
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key_envs=("DASHSCOPE_API_KEY", "QWEN_API_KEY"),
        base_url_hosts=("dashscope.aliyuncs.com",),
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
    if not ollama_only and prefix in PROVIDER_PRESETS:
        return prefix
    return None


def _split_base_url(base_url: str) -> SplitResult:
    return urlsplit(base_url if "://" in base_url else f"//{base_url}")


def _base_url_origin(base_url: str) -> tuple[str, str, int | None] | None:
    parsed = _split_base_url(base_url)
    hostname = parsed.hostname
    if not parsed.scheme or not hostname:
        return None
    port = parsed.port
    if port is None:
        port = {"https": 443, "http": 80}.get(parsed.scheme)
    return parsed.scheme, hostname, port


def infer_provider_from_base_url(base_url: str | None) -> str | None:
    cleaned = _clean_str(base_url)
    if not cleaned:
        return None
    parsed = _split_base_url(cleaned)
    hostname = parsed.hostname
    if not hostname:
        return None
    if hostname in ("127.0.0.1", "localhost", "::1") and parsed.port == 11434:
        return "ollama"
    if hostname in _HOST_TO_PROVIDER:
        return _HOST_TO_PROVIDER[hostname]
    return "custom"


def api_key_envs_for_base_url(preset: ProviderPreset, base_url: str | None) -> tuple[str, ...]:
    if base_url is None:
        return ()

    parsed = _split_base_url(base_url)
    if parsed.scheme != "https" or parsed.port not in (None, 443):
        return ()

    hostname = parsed.hostname
    default_hostname = urlsplit(preset.default_base_url).hostname if preset.default_base_url else None
    if hostname and (hostname in preset.base_url_hosts or hostname == default_hostname):
        return preset.api_key_envs
    return ()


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
        return get_provider_preset(explicit).name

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
    preset = get_provider_preset(provider) if provider else None

    tier_base_url = _clean_str(env.get(f"LLM_{tier_key}_BASE_URL")) if tier_key else None
    default_base_url = _clean_str(default_base_url)
    resolved_base_url = tier_base_url or (default_base_url if uses_default_provider else None)
    if resolved_base_url is None:
        if provider == "ollama":
            resolved_base_url = ollama_api_base
        elif preset is not None:
            resolved_base_url = preset.default_base_url

    tier_api_key = _clean_str(env.get(f"LLM_{tier_key}_API_KEY")) if tier_key else None
    preset_api_key: str | None = None
    if preset is not None:
        # [约束] 官方环境变量里的密钥只能传给该服务商的官方地址。
        for env_name in api_key_envs_for_base_url(preset, resolved_base_url):
            candidate = _clean_str(env.get(env_name))
            if candidate is not None:
                preset_api_key = candidate
                break

    # [约束] 只有服务商和请求目标都与默认配置一致时，才允许继承全局密钥。
    inherited_api_key: str | None = None
    if uses_default_provider and default_api_key:
        if tier_base_url is None:
            inherited_api_key = default_api_key
        elif default_base_url is not None:
            tier_origin = _base_url_origin(tier_base_url)
            if tier_origin is not None and tier_origin == _base_url_origin(default_base_url):
                inherited_api_key = default_api_key

    return tier_api_key or preset_api_key or inherited_api_key, resolved_base_url


def normalize_model_for_preset(model: str, preset: ProviderPreset) -> str:
    if "/" not in model:
        return model
    prefix, rest = model.split("/", 1)
    prefix_lower = prefix.lower()
    if preset.name == "ollama" and prefix_lower in ("ollama", "ollama_chat"):
        return rest
    if prefix_lower in (preset.name, preset.litellm_provider):
        return rest
    return model
