import json
import sqlite3
from asyncio import Lock
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from weakref import WeakValueDictionary

from fastapi import APIRouter, Header, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.core.http_guards import (
    canonical_request_hash,
    format_etag,
    lookup_idempotency_record,
    parse_if_match,
    require_idempotency_key,
    store_idempotency_record,
)
from app.core.llm import LlmClient
from app.core.memory import utc_now_us
from app.core.pack_schemas import CefrLevel
from app.core.prompts import NonEmptyText, parse_onboarding_eval_json, render_prompt
from app.db.engine import immediate_transaction, open_sqlite_connection

router = APIRouter(prefix="/profiles", tags=["profiles"])

PROFILE_WITH_EVALUATION_SQL = """
    SELECT p.*, (
        SELECT json_extract(k.response_json, '$.evaluation')
        FROM idempotency_keys k
        WHERE k.scope = 'onboarding:' || p.id
        ORDER BY k.created_at_us DESC, k.rowid DESC
        LIMIT 1
    ) AS last_evaluation
    FROM user_profiles p
"""


class ProfilePatch(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    cefr_level: CefrLevel = "B1"
    interests: list[str] = Field(default_factory=list)
    weaknesses: list[str] = Field(default_factory=list)
    custom_instructions: str = ""
    onboarding_completed: bool = False


class OnboardingAnswer(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    question: NonEmptyText
    answer: NonEmptyText
    kind: Literal["listening", "expression"] = "expression"


class OnboardingEvaluateRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    interests: list[str]
    self_level: CefrLevel | None = None
    answers: list[OnboardingAnswer] = Field(min_length=2, max_length=8)
    custom_instructions: str = ""

    @model_validator(mode="after")
    def require_listening_and_expression(self) -> Self:
        if {answer.kind for answer in self.answers} != {"listening", "expression"}:
            raise ValueError("定级需要至少一条听力作答和一条表达作答")
        return self


# [导读] 首次启动为英语和法语分别创建学习画像，保留数据库中已有的设置。
def ensure_default_profiles(db_path: Path) -> None:
    now_us = utc_now_us()
    with open_sqlite_connection(db_path) as conn, immediate_transaction(conn):
        conn.execute(
            """
            INSERT OR IGNORE INTO user_profiles (id, language_key, locale, created_at_us, updated_at_us)
            VALUES ('profile_en', 'en', 'en-US', ?, ?), ('profile_fr', 'fr', 'fr-FR', ?, ?)
            """,
            (now_us, now_us, now_us, now_us),
        )


def _get_profile(
    conn: sqlite3.Connection, profile_id: str, *, include_evaluation: bool = False,
) -> sqlite3.Row:
    query = PROFILE_WITH_EVALUATION_SQL if include_evaluation else "SELECT p.* FROM user_profiles p"
    profile = conn.execute(f"{query} WHERE p.id = ?", (profile_id,)).fetchone()
    if profile is None:
        raise HTTPException(status_code=404, detail="学习者画像不存在")
    return profile


def _serialize_profile(row: sqlite3.Row) -> dict[str, Any]:
    profile = dict(row)
    profile["interests"] = json.loads(profile.pop("interests_json"))
    profile["weaknesses"] = json.loads(profile.pop("weaknesses_json"))
    profile["onboarding_completed"] = bool(profile["onboarding_completed"])
    if profile.get("last_evaluation") is not None:
        profile["last_evaluation"] = json.loads(profile["last_evaluation"])
    return profile


@router.get("")
def list_profiles(request: Request) -> list[dict[str, Any]]:
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn:
        return [
            _serialize_profile(row)
            for row in conn.execute(f"{PROFILE_WITH_EVALUATION_SQL} ORDER BY p.language_key")
        ]


@router.get("/{profile_id}")
def get_profile(profile_id: str, request: Request, response: Response) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn:
        profile = _serialize_profile(_get_profile(conn, profile_id, include_evaluation=True))
    response.headers["ETag"] = format_etag(profile["version"])
    return profile


def _update_profile(
    conn: sqlite3.Connection,
    profile_id: str,
    version: int,
    changes: dict[str, Any],
) -> dict[str, Any]:
    interests = changes.get("interests")
    weaknesses = changes.get("weaknesses")
    profile = conn.execute(
        """
        UPDATE user_profiles SET
            cefr_level = COALESCE(:cefr_level, cefr_level),
            interests_json = COALESCE(:interests_json, interests_json),
            weaknesses_json = COALESCE(:weaknesses_json, weaknesses_json),
            custom_instructions = COALESCE(:custom_instructions, custom_instructions),
            onboarding_completed = COALESCE(:onboarding_completed, onboarding_completed),
            version = version + 1,
            updated_at_us = :now_us
        WHERE id = :profile_id AND version = :version
        RETURNING *
        """,
        {
            "cefr_level": changes.get("cefr_level"),
            "interests_json": json.dumps(interests, ensure_ascii=False) if interests is not None else None,
            "weaknesses_json": json.dumps(weaknesses, ensure_ascii=False) if weaknesses is not None else None,
            "custom_instructions": changes.get("custom_instructions"),
            "onboarding_completed": changes.get("onboarding_completed"),
            "now_us": utc_now_us(),
            "profile_id": profile_id,
            "version": version,
        },
    ).fetchone()
    if profile is None:
        _get_profile(conn, profile_id)
        raise HTTPException(status_code=412, detail="画像版本已更新")
    return _serialize_profile(profile)


@router.patch("/{profile_id}")
def patch_profile(
    profile_id: str,
    payload: ProfilePatch,
    request: Request,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    version = parse_if_match(if_match)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="至少提供一个要修改的画像字段")
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        profile = _get_profile(conn, profile_id)
        if profile["version"] != version:
            raise HTTPException(status_code=412, detail="画像版本已更新")
        result = _update_profile(conn, profile_id, version, changes)
    response.headers["ETag"] = format_etag(result["version"])
    return result


def _prepare_onboarding(
    db_path: Path, profile_id: str, scope: str, idem_key: str, request_hash: str,
) -> tuple[int, dict[str, Any]] | sqlite3.Row:
    with open_sqlite_connection(db_path) as conn:
        receipt = lookup_idempotency_record(conn, scope, idem_key, request_hash)
        if receipt is not None:
            return receipt
        return _get_profile(conn, profile_id)


def _save_onboarding(
    db_path: Path,
    profile_id: str,
    version: int,
    scope: str,
    idem_key: str,
    request_hash: str,
    changes: dict[str, Any],
    evaluation: dict[str, Any],
) -> tuple[int, dict[str, Any]]:
    with open_sqlite_connection(db_path) as conn, immediate_transaction(conn):
        receipt = lookup_idempotency_record(conn, scope, idem_key, request_hash)
        if receipt is not None:
            return receipt
        profile = _update_profile(conn, profile_id, version, changes)
        body = {"profile": profile, "evaluation": evaluation}
        store_idempotency_record(conn, scope, idem_key, request_hash, 200, body)
        return 200, body


async def _evaluate_onboarding_once(
    settings: Settings, llm_client: LlmClient, profile_id: str, idem_key: str, payload: OnboardingEvaluateRequest,
) -> tuple[int, dict[str, Any]]:
    scope = f"onboarding:{profile_id}"
    request_data = payload.model_dump(mode="json")
    request_hash = canonical_request_hash(request_data)
    prepared = await run_in_threadpool(
        _prepare_onboarding, settings.db_path, profile_id, scope, idem_key, request_hash
    )
    if isinstance(prepared, tuple):
        return prepared

    # [约束] 读取画像的连接已关闭，渲染和模型调用都在写事务外执行。
    prompt = render_prompt(
        settings.prompts_dir,
        "onboarding_eval.j2",
        {"language_key": prepared["language_key"], "request_data": request_data},
    )
    completion = await llm_client.complete("review", [{"role": "system", "content": prompt}])
    content = completion.choices[0].message.content if completion.choices else None
    if not isinstance(content, str):
        raise HTTPException(status_code=502, detail="定级模型未返回文本结果")
    try:
        evaluation = parse_onboarding_eval_json(content).model_dump(mode="json")
    except ValueError as exc:
        raise HTTPException(status_code=502, detail="定级模型返回的结果格式有误") from exc
    changes = {
        "cefr_level": evaluation["cefr_level"],
        "interests": payload.interests,
        "weaknesses": evaluation["weaknesses"],
        "custom_instructions": payload.custom_instructions,
        "onboarding_completed": True,
    }
    return await run_in_threadpool(
        _save_onboarding, settings.db_path, profile_id, prepared["version"], scope,
        idem_key, request_hash, changes, evaluation,
    )


# [导读] 同一画像和请求键只允许一个定级请求执行，后续请求等候写入后的回执。
@router.post("/{profile_id}/onboarding/evaluate")
async def evaluate_onboarding(
    profile_id: str,
    payload: OnboardingEvaluateRequest,
    request: Request,
    response: Response,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    idem_key = require_idempotency_key(idempotency_key)
    locks: WeakValueDictionary[tuple[str, str], Lock] = request.app.state.onboarding_locks
    key = (profile_id, idem_key)
    # [约束] 取锁和登记之间没有 await，持锁者与等待者均持有引用。
    lock = locks.get(key)
    if lock is None:
        locks[key] = lock = Lock()
    async with lock:
        status_code, body = await _evaluate_onboarding_once(
            request.app.state.settings, request.app.state.llm_client, profile_id, idem_key, payload,
        )
    response.status_code = status_code
    response.headers["ETag"] = format_etag(body["profile"]["version"])
    return body
