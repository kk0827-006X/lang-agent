from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Literal
import litellm
from app.config import Settings

ModelTier = Literal["fast", "vision", "review"]


@dataclass(frozen=True, slots=True)
class ModelRoute:
    tier: ModelTier
    model: str | None
    api_base: str | None
    is_ollama: bool
    configured: bool


class LlmClient:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def resolve_route(self, tier: ModelTier) -> ModelRoute:
        model_map: dict[ModelTier, str | None] = {
            "fast": self._settings.llm_fast_model,
            "vision": self._settings.llm_vision_model,
            "review": self._settings.llm_review_model,
        }
        model = model_map[tier]
        is_ollama = bool(
            model and (model.startswith("ollama/") or model.startswith("ollama_chat/"))
        )
        api_base = (
            self._settings.ollama_api_base
            if is_ollama
            else self._settings.llm_base_url
        )
        has_api_key = self._settings.llm_api_key is not None
        configured = bool(model) and (is_ollama or has_api_key)
        return ModelRoute(
            tier=tier,
            model=model,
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
        route = self.resolve_route(tier)
        if not route.model:
            raise ValueError(f"未配置 {tier} 模型，请检查 .env 中的模型设置")
        if not route.is_ollama and self._settings.llm_api_key is None:
            raise ValueError(f"模型 {route.model} 缺少 LLM_API_KEY")

        kwargs: dict[str, Any] = {
            "model": route.model,
            "messages": messages,
            "stream": stream,
        }
        if route.api_base:
            kwargs["api_base"] = route.api_base
        if not route.is_ollama and self._settings.llm_api_key is not None:
            kwargs["api_key"] = self._settings.llm_api_key.get_secret_value()
            # 指向自定义 OpenAI 兼容端点且未带 provider 前缀时显式指定 openai
            if self._settings.llm_base_url and "/" not in route.model:
                kwargs["custom_llm_provider"] = "openai"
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
