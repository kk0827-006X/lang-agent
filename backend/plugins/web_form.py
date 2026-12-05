from app.core.plugin_loader import FetchPage, PluginContext, register_input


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
