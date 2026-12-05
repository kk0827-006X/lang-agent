from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal
import litellm
from app.config import LlmTierConfig, Settings

ModelTier = Literal["fast", "vision", "review"]


@dataclass(frozen=True, slots=True)
class ProviderPreset:
    name: str
    litellm_provider: str
    default_base_url: str | None
    api_key_envs: tuple[str, ...]
    requires_api_key: bool = True
    openai_compatible: bool = False


# [导读] 服务商预设表：把常见大模型厂商的协议、默认接口地址和密钥变量名封装在内部
PROVIDER_PRESETS: dict[str, ProviderPreset] = {
    "openai": ProviderPreset(
        name="openai",
        litellm_provider="openai",
        default_base_url=None,
        api_key_envs=("OPENAI_API_KEY",),
        openai_compatible=True,
    ),
    "deepseek": ProviderPreset(
        name="deepseek",
        litellm_provider="deepseek",
        default_base_url="https://api.deepseek.com",
        api_key_envs=("DEEPSEEK_API_KEY",),
        openai_compatible=True,
    ),
    "gemini": ProviderPreset(
        name="gemini",
        litellm_provider="gemini",
        default_base_url=None,
        api_key_envs=("GEMINI_API_KEY",),
    ),
    "anthropic": ProviderPreset(
        name="anthropic",
        litellm_provider="anthropic",
        default_base_url=None,
        api_key_envs=("ANTHROPIC_API_KEY",),
    ),
    "openrouter": ProviderPreset(
        name="openrouter",
        litellm_provider="openrouter",
        default_base_url="https://openrouter.ai/api/v1",
        api_key_envs=("OPENROUTER_API_KEY",),
        openai_compatible=True,
    ),
    "siliconflow": ProviderPreset(
        name="siliconflow",
        litellm_provider="openai",
        default_base_url="https://api.siliconflow.cn/v1",
        api_key_envs=("SILICONFLOW_API_KEY",),
        openai_compatible=True,
    ),
    "qwen": ProviderPreset(
        name="qwen",
        litellm_provider="openai",
        default_base_url="https://dashscope.aliyuncs.com/compatible-mode/v1",
        api_key_envs=("DASHSCOPE_API_KEY", "QWEN_API_KEY"),
        openai_compatible=True,
    ),
    "ollama": ProviderPreset(
        name="ollama",
        litellm_provider="ollama_chat",
        default_base_url="http://127.0.0.1:11434",
        api_key_envs=(),
        requires_api_key=False,
    ),
    "custom": ProviderPreset(
        name="custom",
        litellm_provider="openai",
        default_base_url=None,
        api_key_envs=(),
        openai_compatible=True,
    ),
}


@dataclass(frozen=True, slots=True)
class ModelRoute:
    tier: ModelTier
    provider: str | None
    model: str | None
    api_base: str | None
    is_ollama: bool
    configured: bool


def _normalize_model_for_preset(model: str, preset: ProviderPreset) -> str:
    if "/" not in model:
        return model
    prefix, rest = model.split("/", 1)
    prefix_lower = prefix.lower()
    if preset.name == "ollama" and prefix_lower in ("ollama", "ollama_chat"):
        return rest
    if prefix_lower == preset.litellm_provider:
        return rest
    return model


# [导读] 统一大模型调用客户端：按 fast/vision/review 路由请求并屏蔽服务商底层参数差异
class LlmClient:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def _tier_config(self, tier: ModelTier) -> LlmTierConfig:
        tier_map: dict[ModelTier, LlmTierConfig] = {
            "fast": self._settings.llm_fast,
            "vision": self._settings.llm_vision,
            "review": self._settings.llm_review,
        }
        return tier_map[tier]

    def _get_preset(self, provider: str | None) -> ProviderPreset | None:
        if provider is None:
            return None
        preset = PROVIDER_PRESETS.get(provider)
        if preset is None:
            supported = ", ".join(PROVIDER_PRESETS.keys())
            raise ValueError(f"不支持的模型服务商 {provider!r}，可选值: {supported}")
        return preset

    def resolve_route(self, tier: ModelTier) -> ModelRoute:
        tier_cfg = self._tier_config(tier)
        preset = self._get_preset(tier_cfg.provider)
        api_base = tier_cfg.base_url or (preset.default_base_url if preset else None)
        is_ollama = tier_cfg.provider == "ollama"
        has_api_key = tier_cfg.api_key is not None
        has_custom_base = tier_cfg.provider != "custom" or bool(api_base)
        configured = (
            bool(tier_cfg.model)
            and preset is not None
            and has_custom_base
            and ((not preset.requires_api_key) or has_api_key)
        )
        return ModelRoute(
            tier=tier,
            provider=tier_cfg.provider,
            model=tier_cfg.model,
            api_base=api_base,
            is_ollama=is_ollama,
            configured=configured,
        )

    def summary(self) -> dict[str, dict[str, object]]:
        tiers: tuple[ModelTier, ...] = ("fast", "vision", "review")
        result: dict[str, dict[str, object]] = {}
        for tier in tiers:
            route = self.resolve_route(tier)
            result[tier] = {
                "provider": route.provider,
                "model": route.model,
                "is_ollama": route.is_ollama,
                "configured": route.configured,
            }
        return result

    def build_completion_kwargs(
        self,
        tier: ModelTier,
        messages: list[dict[str, Any]],
        *,
        stream: bool = False,
        response_format: dict[str, Any] | None = None,
        temperature: float | None = None,
    ) -> dict[str, Any]:
        tier_cfg = self._tier_config(tier)
        route = self.resolve_route(tier)
        preset = self._get_preset(route.provider)
        if not route.model:
            raise ValueError(f"未配置 {tier} 模型，请检查 .env 中的模型设置")
        if preset is None:
            raise ValueError(f"未配置 {tier} 档位的服务商（provider）")
        if preset.name == "custom" and not route.api_base:
            raise ValueError(f"{tier} 档位使用 custom 服务商时必须配置 base_url")
        if preset.requires_api_key and tier_cfg.api_key is None:
            hint_envs = " / ".join((f"LLM_{tier.upper()}_API_KEY", *preset.api_key_envs))
            raise ValueError(
                f"{tier} 档位服务商 {preset.name} 缺少 API Key，请在 .env 中配置 {hint_envs}"
            )

        # [约束] 显式传入 custom_llm_provider，避免用户切换模型名格式时 LiteLLM 自动推断出错
        kwargs: dict[str, Any] = {
            "model": _normalize_model_for_preset(route.model, preset),
            "custom_llm_provider": preset.litellm_provider,
            "messages": messages,
            "stream": stream,
        }
        if route.api_base:
            kwargs["api_base"] = route.api_base
        if preset.requires_api_key and tier_cfg.api_key is not None:
            kwargs["api_key"] = tier_cfg.api_key.get_secret_value()
        if response_format is not None:
            kwargs["response_format"] = response_format
        if temperature is not None:
            kwargs["temperature"] = temperature
        return kwargs

    async def complete(
        self,
        tier: ModelTier,
        messages: list[dict[str, Any]],
        *,
        response_format: dict[str, Any] | None = None,
        temperature: float | None = None,
    ) -> Any:
        kwargs = self.build_completion_kwargs(
            tier,
            messages,
            stream=False,
            response_format=response_format,
            temperature=temperature,
        )
        return await litellm.acompletion(**kwargs)

    async def stream(
        self,
        tier: ModelTier,
        messages: list[dict[str, Any]],
        *,
        temperature: float | None = None,
    ) -> AsyncIterator[Any]:
        kwargs = self.build_completion_kwargs(
            tier,
            messages,
            stream=True,
            temperature=temperature,
        )
        response = await litellm.acompletion(**kwargs)
        async for chunk in response:
            yield chunk
