import json
import re
import sqlite3
from hashlib import sha256
from typing import Any

from fastapi import HTTPException

from app.core.memory import utc_now_us


def parse_if_match(header_value: str | None) -> int:
    if header_value is None:
        raise HTTPException(status_code=428, detail="缺少 If-Match")

    match = re.fullmatch(r'"([0-9]+)"', header_value.strip(" \t"))
    if match is None:
        raise HTTPException(status_code=400, detail="If-Match 必须是双引号包裹的正整数版本")
    try:
        version = int(match[1])
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="If-Match 必须是正整数版本") from exc
    if version < 1:
        raise HTTPException(status_code=400, detail="If-Match 必须是正整数版本")
    return version


def format_etag(version: int) -> str:
    return f'"{version}"'


def require_idempotency_key(header_value: str | None) -> str:
    idem_key = header_value.strip() if header_value is not None else ""
    if not 1 <= len(idem_key) <= 128:
        raise HTTPException(status_code=400, detail="Idempotency-Key 必须为 1 到 128 个字符")
    return idem_key


def canonical_request_hash(payload: object) -> str:
    canonical_json = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(canonical_json.encode("utf-8")).hexdigest()


# [导读] 从 SQLite 取回重复请求的原始回执，并拒绝使用同一键提交不同内容。
def lookup_idempotency_record(
    conn: sqlite3.Connection,
    scope: str,
    idem_key: str,
    request_hash: str,
) -> tuple[int, dict[str, Any]] | None:
    record = conn.execute(
        """
        SELECT request_hash, status_code, response_json FROM idempotency_keys
        WHERE scope = ? AND idem_key = ? AND expires_at_us > ?
        """,
        (scope, idem_key, utc_now_us()),
    ).fetchone()
    if record is None:
        return None
    if record["request_hash"] != request_hash:
        raise HTTPException(status_code=409, detail="该 Idempotency-Key 已用于不同请求")
    return record["status_code"], json.loads(record["response_json"])


# [约束] 调用方在业务写入的同一事务中保存回执，活跃回执不可覆盖。
def store_idempotency_record(
    conn: sqlite3.Connection,
    scope: str,
    idem_key: str,
    request_hash: str,
    status_code: int,
    response_body: dict[str, Any],
    ttl_seconds: int = 86400,
) -> None:
    now_us = utc_now_us()
    conn.execute(
        "DELETE FROM idempotency_keys WHERE scope = ? AND idem_key = ? AND expires_at_us <= ?",
        (scope, idem_key, now_us),
    )
    conn.execute(
        """
        INSERT INTO idempotency_keys (
            scope, idem_key, request_hash, status_code, response_json, created_at_us, expires_at_us
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (
            scope, idem_key, request_hash, status_code, json.dumps(response_body, ensure_ascii=False),
            now_us, now_us + ttl_seconds * 1_000_000,
        ),
    )
