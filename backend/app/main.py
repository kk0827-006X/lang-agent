import hmac
import os
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.responses import JSONResponse

from app.config import Settings, load_settings
from app.core.llm import LlmClient
from app.core.plugin_loader import (
    PackRegistry,
    load_packs,
    load_trusted_input_plugins,
)
from app.db.engine import create_sqlmodel_engine, init_database

SESSION_COOKIE_NAME = "lang_agent_session"


def _extract_hostname(host_header: str | None) -> str | None:
    if not host_header or any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 for ch in host_header):
        return None
    try:
        parsed = urlsplit(f"//{host_header}")
        port = parsed.port
        hostname = parsed.hostname
    except ValueError:
        return None
    if (
        not hostname
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path
        or "?" in host_header
        or "#" in host_header
        or (port is None and host_header.endswith(":"))
    ):
        return None
    if host_header.startswith("["):
        suffix = host_header.partition("]")[2]
        if suffix and not suffix.startswith(":"):
            return None
    return hostname.lower()


def _tokens_match(candidate: str, expected: str) -> bool:
    return hmac.compare_digest(candidate.encode("utf-8"), expected.encode("utf-8"))


def _get_bearer_token(request: Request) -> str | None:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() == "bearer":
        return token.strip() or None
    return None


def _get_settings(request: Request) -> Settings:
    return request.app.state.settings


def _write_local_auth_token(settings: Settings) -> None:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    target_path = settings.data_dir / ".local_auth_token"
    # [约束] 先在同目录写入仅当前用户可读写的临时文件，再原子替换凭证文件。
    token_file = NamedTemporaryFile(
        mode="w", encoding="utf-8", dir=settings.data_dir, prefix=".local_auth_token.", delete=False
    )
    temp_path = Path(token_file.name)
    try:
        with token_file:
            os.fchmod(token_file.fileno(), 0o600)
            token_file.write(settings.local_auth_token.get_secret_value())
        temp_path.replace(target_path)
    finally:
        temp_path.unlink(missing_ok=True)


# [导读] 本地会话鉴权依赖：校验浏览器同源 Cookie 或请求头 Bearer 令牌
def require_local_auth(
    request: Request,
    settings: Settings = Depends(_get_settings),
) -> None:
    expected = settings.local_auth_token.get_secret_value()
    cookie_token = request.cookies.get(SESSION_COOKIE_NAME)
    if cookie_token and _tokens_match(cookie_token, expected):
        return

    bearer_token = _get_bearer_token(request)
    if bearer_token and _tokens_match(bearer_token, expected):
        return

    raise HTTPException(status_code=401, detail="未提供有效的本地会话凭证")


# [导读] FastAPI 应用工厂：在启动阶段装配数据库、语种包、输入插件和模型路由客户端
def create_app(settings: Settings | None = None) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app_instance: FastAPI) -> AsyncIterator[None]:
        resolved_settings = settings if settings is not None else load_settings()
        db_info = init_database(resolved_settings.db_path)
        pack_registry = load_packs(resolved_settings.packs_dir)
        input_plugins = load_trusted_input_plugins(resolved_settings.trusted_input_plugins)
        llm_client = LlmClient(resolved_settings)
        _write_local_auth_token(resolved_settings)
        engine = create_sqlmodel_engine(resolved_settings.db_path)

        try:
            app_instance.state.settings = resolved_settings
            app_instance.state.db_info = db_info
            app_instance.state.engine = engine
            app_instance.state.pack_registry = pack_registry
            app_instance.state.input_plugins = input_plugins
            app_instance.state.llm_client = llm_client
            yield
        finally:
            engine.dispose()

    app = FastAPI(
        title="Lang-Agent API",
        version="0.1.0",
        lifespan=lifespan,
    )
    # [约束] 仅放行本地回环 Host 与白名单 Origin，防止网页跨站请求本地 Agent 接口
    @app.middleware("http")
    async def verify_loopback_origin(
        request: Request,
        call_next: Callable[[Request], Awaitable[Response]],
    ) -> Response:
        request_settings = _get_settings(request)
        hostname = _extract_hostname(request.headers.get("host"))
        if hostname is None or hostname not in request_settings.allowed_hosts:
            return JSONResponse(status_code=403, content={"detail": "禁止访问的 Host"})

        origin = request.headers.get("origin")
        if origin is not None and origin not in request_settings.allowed_origins:
            return JSONResponse(status_code=403, content={"detail": "禁止访问的 Origin"})

        return await call_next(request)

    @app.post("/api/v1/auth/session")
    def create_local_session(
        request: Request,
        response: Response,
        settings: Settings = Depends(_get_settings),
    ) -> dict[str, bool]:
        if request.headers.get("origin") not in settings.allowed_origins:
            raise HTTPException(status_code=403, detail="禁止访问的 Origin")

        expected = settings.local_auth_token.get_secret_value()
        candidates = (
            request.headers.get("x-local-bootstrap-token"),
            _get_bearer_token(request),
        )
        if not any(candidate and _tokens_match(candidate, expected) for candidate in candidates):
            raise HTTPException(status_code=401, detail="未提供有效的本地启动凭证")

        response.set_cookie(
            key=SESSION_COOKIE_NAME,
            value=expected,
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
            "frozen": True,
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
