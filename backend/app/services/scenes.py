import json
import sqlite3
from typing import Annotated, Any

from fastapi import APIRouter, File, Form, Header, HTTPException, Query, Request, Response, UploadFile
from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict
from starlette.concurrency import run_in_threadpool

from app.config import Settings
from app.core.http_guards import format_etag, parse_if_match, require_idempotency_key
from app.core.ingestion import IngestionService
from app.core.jobs import JobRunner
from app.core.media import MAX_IMAGE_BYTES, resolve_managed_media_path
from app.core.memory import utc_now_us
from app.core.pack_schemas import NonBlankText
from app.db.engine import immediate_transaction, open_sqlite_connection
from app.services.vocab import serialize_vocab_card

router = APIRouter()


class ScenePatch(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    title: NonBlankText = ""
    archived: bool = False


@router.post("/scenes", status_code=202, tags=["scenes"])
async def create_scene(
    request: Request,
    response: Response,
    profile_id: Annotated[str, Form()],
    source_type: Annotated[str, Form()],
    title: Annotated[str, Form()],
    raw_text: Annotated[str, Form()] = "",
    file: Annotated[UploadFile | None, File()] = None,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    idem_key = require_idempotency_key(idempotency_key)
    media_bytes = await file.read(MAX_IMAGE_BYTES + 1) if file is not None else None
    ingestion: IngestionService = request.app.state.ingestion_service
    status_code, receipt = await run_in_threadpool(
        ingestion.ingest_scene, profile_id=profile_id, source_type=source_type, title=title,
        raw_text=raw_text, media_bytes=media_bytes, idempotency_key=idem_key,
    )
    job_runner: JobRunner = request.app.state.job_runner
    job_runner.enqueue_scene_extract(receipt["job_id"])
    response.status_code = status_code
    return receipt


def _get_scene(conn: sqlite3.Connection, scene_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM scenes WHERE id = ?", (scene_id,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="场景不存在")
    return row


def _serialize_scene(row: sqlite3.Row) -> dict[str, Any]:
    scene = dict(row)
    script_json = scene.pop("scenario_script_json")
    scene["scenario_script"] = json.loads(script_json) if script_json is not None else None
    scene["archived"] = scene["archived_at_us"] is not None
    return scene


@router.get("/scenes", tags=["scenes"])
def list_scenes(
    request: Request,
    profile_id: Annotated[str, Query(min_length=1)],
    include_archived: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> list[dict[str, Any]]:
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn:
        rows = conn.execute(
            """
            SELECT * FROM scenes
            WHERE profile_id = ? AND (? OR archived_at_us IS NULL)
            ORDER BY created_at_us DESC, id
            LIMIT ?
            """,
            (profile_id, include_archived, limit),
        ).fetchall()
    return [_serialize_scene(row) for row in rows]


@router.get("/scenes/{scene_id}", tags=["scenes"])
def get_scene(scene_id: str, request: Request, response: Response) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn:
        # [约束] 场景和词卡在同一读快照中查询，避免提炼提交时读到不同版本。
        conn.execute("BEGIN")
        scene = _serialize_scene(_get_scene(conn, scene_id))
        cards = conn.execute(
            """
            SELECT vc.*, sc.context_sentence
            FROM scene_cards sc
            JOIN vocab_cards vc ON vc.profile_id = sc.profile_id AND vc.id = sc.card_id
            WHERE sc.scene_id = ? AND sc.profile_id = ?
            ORDER BY vc.card_pk
            """,
            (scene_id, scene["profile_id"]),
        ).fetchall()
    scene["cards"] = [serialize_vocab_card(row) for row in cards]
    response.headers["ETag"] = format_etag(scene["version"])
    return scene


@router.patch("/scenes/{scene_id}", tags=["scenes"])
def patch_scene(
    scene_id: str,
    payload: ScenePatch,
    request: Request,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    version = parse_if_match(if_match)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="至少提供一个要修改的场景字段")
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        scene = _get_scene(conn, scene_id)
        if scene["version"] != version:
            raise HTTPException(status_code=412, detail="场景版本已更新")
        updated = conn.execute(
            """
            UPDATE scenes SET title = COALESCE(:title, title),
                archived_at_us = CASE :archived
                    WHEN 1 THEN COALESCE(archived_at_us, :now_us)
                    WHEN 0 THEN NULL
                    ELSE archived_at_us
                END,
                version = version + 1, updated_at_us = :now_us
            WHERE id = :scene_id AND version = :version
            RETURNING *
            """,
            {
                "title": changes.get("title"), "archived": changes.get("archived"),
                "scene_id": scene_id, "version": version, "now_us": utc_now_us(),
            },
        ).fetchone()
    result = _serialize_scene(updated)
    response.headers["ETag"] = format_etag(result["version"])
    return result


@router.get("/jobs/{job_id}", tags=["jobs"])
def get_job(job_id: str, request: Request) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn:
        row = conn.execute(
            """
            SELECT id, profile_id, job_type, status, result_json, error_message, attempts, created_at_us, updated_at_us
            FROM jobs WHERE id = ?
            """,
            (job_id,),
        ).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="任务不存在")
    job = dict(row)
    result_json = job.pop("result_json")
    job["result"] = json.loads(result_json) if result_json is not None else None
    return job


@router.get("/media/{asset_id}", response_class=FileResponse, tags=["media"])
def get_media(asset_id: str, request: Request) -> FileResponse:
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn:
        asset = conn.execute(
            "SELECT rel_path, mime_type FROM media_assets WHERE id = ? AND deleted_at_us IS NULL",
            (asset_id,),
        ).fetchone()
    if asset is None:
        raise HTTPException(status_code=404, detail="媒体不存在")
    try:
        path = resolve_managed_media_path(settings.data_dir, asset["rel_path"])
    except ValueError as exc:
        raise HTTPException(status_code=404, detail="媒体文件不可用") from exc
    if not path.is_file():
        raise HTTPException(status_code=404, detail="媒体文件不可用")
    return FileResponse(path, media_type=asset["mime_type"], headers={"X-Content-Type-Options": "nosniff"})
