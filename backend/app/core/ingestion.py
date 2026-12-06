import json
import sqlite3
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import HTTPException

from app.core.http_guards import (
    canonical_request_hash,
    lookup_idempotency_record,
    require_idempotency_key,
    store_idempotency_record,
)
from app.core.media import StoredMedia, sanitize_and_store_image
from app.core.memory import utc_now_us
from app.db.engine import immediate_transaction, open_sqlite_connection


# [导读] 为输入源统一保存媒体、场景和待处理任务，重复提交时返回原回执。
class IngestionService:
    def __init__(self, db_path: Path, data_dir: Path) -> None:
        self.db_path = db_path
        self.data_dir = data_dir

    def ingest_scene(
        self,
        *,
        profile_id: str,
        source_type: str,
        title: str,
        raw_text: str = "",
        media_bytes: bytes | None = None,
        idempotency_key: str | None = None,
    ) -> tuple[int, dict[str, Any]]:
        idem_key = require_idempotency_key(idempotency_key)
        if source_type not in {"photo", "diary"}:
            raise HTTPException(status_code=422, detail="场景来源必须是 photo 或 diary")
        if not title.strip():
            raise HTTPException(status_code=422, detail="场景标题不能为空")
        if source_type == "photo" and media_bytes is None:
            raise HTTPException(status_code=422, detail="照片场景必须上传图片")
        if source_type == "diary" and not raw_text.strip():
            raise HTTPException(status_code=422, detail="日记场景必须提供正文")

        scope = f"scene_create:{profile_id}"
        request_hash = canonical_request_hash({
            "source_type": source_type,
            "title": title,
            "raw_text": raw_text,
            "image_sha256": sha256(media_bytes).hexdigest() if media_bytes is not None else None,
        })
        with open_sqlite_connection(self.db_path) as conn:
            receipt = lookup_idempotency_record(conn, scope, idem_key, request_hash)
            if receipt is not None:
                return receipt
            self._require_profile(conn, profile_id)

        scene_id, job_id = uuid4().hex, uuid4().hex
        media = None
        asset_id = None
        if media_bytes is not None:
            asset_id = uuid4().hex
            try:
                media = sanitize_and_store_image(media_bytes, self.data_dir, profile_id, asset_id)
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc

        body = {"scene_id": scene_id, "job_id": job_id, "status": "queued", "media_asset_id": asset_id}
        committed = False
        try:
            with open_sqlite_connection(self.db_path) as conn, immediate_transaction(conn):
                receipt = lookup_idempotency_record(conn, scope, idem_key, request_hash)
                if receipt is not None:
                    return receipt
                self._require_profile(conn, profile_id)
                now_us = utc_now_us()
                if media is not None:
                    self._insert_media(conn, profile_id, asset_id, media, now_us)
                conn.execute(
                    """
                    INSERT INTO scenes (
                        id, profile_id, source_type, title, raw_text, media_asset_id, created_at_us, updated_at_us
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (scene_id, profile_id, source_type, title, raw_text, asset_id, now_us, now_us),
                )
                # [约束] 任务记录长期保留，客户端键只在幂等回执的有效期内占用。
                conn.execute(
                    """
                    INSERT INTO jobs (
                        id, profile_id, job_type, payload_json, idempotency_key, created_at_us, updated_at_us
                    ) VALUES (?, ?, 'scene_extract', ?, ?, ?, ?)
                    """,
                    (
                        job_id, profile_id, json.dumps({"scene_id": scene_id}),
                        canonical_request_hash([idem_key, job_id]), now_us, now_us,
                    ),
                )
                store_idempotency_record(conn, scope, idem_key, request_hash, 202, body)
            committed = True
        finally:
            if media is not None and not committed:
                media.path.unlink()
        return 202, body

    @staticmethod
    def _require_profile(conn: sqlite3.Connection, profile_id: str) -> None:
        if conn.execute("SELECT 1 FROM user_profiles WHERE id = ?", (profile_id,)).fetchone() is None:
            raise HTTPException(status_code=404, detail="学习者画像不存在")

    @staticmethod
    def _insert_media(
        conn: sqlite3.Connection, profile_id: str, asset_id: str, media: StoredMedia, now_us: int,
    ) -> None:
        conn.execute(
            """
            INSERT INTO media_assets (
                id, profile_id, kind, mime_type, byte_size, width_px, height_px,
                sha256, rel_path, exif_stripped, created_at_us
            ) VALUES (?, ?, 'image', ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                asset_id, profile_id, media.mime_type, media.byte_size, media.width_px, media.height_px,
                media.sha256, media.rel_path, media.exif_stripped, now_us,
            ),
        )
