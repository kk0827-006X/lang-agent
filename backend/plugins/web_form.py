from app.core.plugin_loader import FetchPage, PluginContext, register_input


# [导读] 桌面网页图文表单输入源占位插件，注册进 INPUT_REGISTRY 作为一期的标准输入标识
@register_input
class WebFormInputPlugin:
    protocol_version = "1.0"
    plugin_id = "web_form"
    source_type = "diary"

    async def fetch(
        self,
        ctx: PluginContext,
        cursor: str | None,
        limit: int = 20,
    ) -> FetchPage:
        raise NotImplementedError("web_form 由 POST /api/v1/scenes 主动推送，不支持拉取")
