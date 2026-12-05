import hmac
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from urllib.parse import urlsplit
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from app.config import Settings, load_settings
from app.core.llm import LlmClient
from app.core.plugin_loader import (
    PackRegistry,
    is_input_registry_frozen,
    load_packs,
    load_trusted_input_plugins,
)
from app.db.engine import create_sqlmodel_engine, init_database

SESSION_COOKIE_NAME = "lang_agent_session"


def _extract_hostname(host_header: str | None) -> str | None:
    if not host_header:
        return None
    parsed = urlsplit(f"//{host_header.strip()}")
    return parsed.hostname.lower() if parsed.hostname else None


def _tokens_match(candidate: str, expected: str) -> bool:
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def _get_settings(request: Request) -> Settings:
    return request.app.state.settings


# [导读] 本地会话鉴权依赖：校验浏览器同源 Cookie 或请求头 Bearer 令牌
def require_local_auth(
    request: Request,
    settings: Settings = Depends(_get_settings),
) -> None:
    expected = settings.local_auth_token.get_secret_value()
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token and _tokens_match(cookie_token, expected):
        return

    auth_header = request.headers.get("authorization")
    if auth_header:
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() == "bearer" and token and _tokens_match(token.strip(), expected):
            return

    raise HTTPException(status_code=401, detail="未提供有效的本地会话凭证")


# [导读] FastAPI 应用工厂：在启动阶段装配数据库、语种包、输入插件和模型路由客户端
def create_app(settings: Settings | None = None) -> FastAPI:
    resolved_settings = settings if settings is not None else load_settings()

    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        db_info = init_database(resolved_settings.db_path)
        engine = create_sqlmodel_engine(resolved_settings.db_path)
        pack_registry = load_packs(resolved_settings.packs_dir)
        input_plugins = load_trusted_input_plugins(resolved_settings.trusted_input_plugins)
        llm_client = LlmClient(resolved_settings)

        app_instance.state.settings = resolved_settings
        app_instance.state.db_info = db_info
        app_instance.state.engine = engine
        app_instance.state.pack_registry = pack_registry
        app_instance.state.input_plugins = input_plugins
        app_instance.state.llm_client = llm_client
        try:
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="Lang-Agent API",
        version="0.1.0",
        lifespan=lifespan,
    )
    app.state.settings = resolved_settings

    # [约束] 仅放行本地回环 Host 与白名单 Origin，防止网页跨站请求本地 Agent 接口
    @app.middleware("http")
    async def verify_loopback_origin(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        hostname = _extract_hostname(request.headers.get("host"))
        if hostname is None or hostname not in resolved_settings.allowed_hosts:
            return JSONResponse(status_code=403, content={"detail": "禁止访问的 Host"})

        origin = request.headers.get("origin")
        if origin:
            normalized_origin = origin.strip().rstrip("/")
            if normalized_origin not in resolved_settings.allowed_origins:
                return JSONResponse(status_code=403, content={"detail": "禁止访问的 Origin"})

        return await call_next(request)

    @app.post("/api/v1/auth/session")
    def create_local_session(response: Response) -> dict[str, bool]:
        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=resolved_settings.local_auth_token.get_secret_value(),
            httponly=True,
            samesite="strict",
            secure=False,
            path="/",
        )
        return {"authenticated": True}

    @app.get("/api/v1/health", dependencies=[Depends(require_local_auth)])
    def get_health(request: Request) -> dict[str, object]:
        pack_registry: PackRegistry = request.app.state.pack_registry
        input_plugins = request.app.state.input_plugins
        llm_client: LlmClient = request.app.state.llm_client
        return {
            "status": "ok",
            "database": request.app.state.db_info,
            "packs_count": len(pack_registry.packs),
            "scenarios_count": len(pack_registry.scenarios),
            "plugins_count": len(input_plugins),
            "llm_routes": llm_client.summary(),
        }

    @app.get("/api/v1/packs", dependencies=[Depends(require_local_auth)])
    def get_packs(request: Request) -> dict[str, object]:
        pack_registry: PackRegistry = request.app.state.pack_registry
        packs_payload = []
        for loaded in pack_registry.packs.values():
            packs_payload.append(
                {
                    "id": loaded.manifest.id,
                    "language_key": loaded.manifest.language_key,
                    "locale": loaded.manifest.locale,
                    "display_name": loaded.manifest.display_name,
                    "pack_hash": loaded.pack_hash,
                    "features": loaded.manifest.features.model_dump(),
                    "default_coach_focus": list(loaded.manifest.default_coach_focus),
                    "scenarios": [
                        {
                            "id": scenario.id,
                            "title": scenario.title,
                            "cefr_range": list(scenario.cefr_range),
                            "max_rounds": scenario.max_rounds,
                            "stage_count": len(scenario.stages),
                            "fallback_vocab_count": len(scenario.fallback_vocab),
                            "persona_role": scenario.persona.role,
                        }
                        for scenario in loaded.scenarios
                    ],
                }
            )
        return {
            "packs": packs_payload,
            "disabled_packs": [
                {"dir_name": item.dir_name, "error": item.error}
                for item in pack_registry.disabled_packs
            ],
        }

    @app.get("/api/v1/plugins", dependencies=[Depends(require_local_auth)])
    def get_plugins(request: Request) -> dict[str, object]:
        input_plugins = request.app.state.input_plugins
        return {
            "frozen": is_input_registry_frozen(),
            "plugins": [
                {
                    "plugin_id": plugin.plugin_id,
                    "protocol_version": plugin.protocol_version,
                    "source_type": plugin.source_type,
                }
                for plugin in input_plugins.values()
            ],
        }

    return app


app = create_app()
