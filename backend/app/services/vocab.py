import json
import sqlite3
import unicodedata
from typing import Annotated, Any, Literal
from uuid import uuid4

from fastapi import APIRouter, Header, HTTPException, Query, Request, Response
from pydantic import BaseModel, ConfigDict, field_validator

from app.config import Settings
from app.core.http_guards import (
    canonical_request_hash,
    format_etag,
    lookup_idempotency_record,
    parse_if_match,
    require_idempotency_key,
    store_idempotency_record,
)
from app.core.memory import FSRS_CODEC_VERSION, derive_ui_state, schedule_card_review, utc_now_us
from app.db.engine import immediate_transaction, open_sqlite_connection
from app.db.fts import search_vocab_cards

router = APIRouter(prefix="/vocab", tags=["vocab"])


class VocabPatch(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    meaning_native: str = ""
    example_sentence: str = ""
    example_translation: str = ""
    mastery_override: Literal["none", "mastered", "ignored"] = "none"
    archived: bool = False


class VocabReviewRequest(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    rating: Literal[1, 2, 3, 4]
    source: Literal["flashcard", "manual"] = "flashcard"

    @field_validator("rating", mode="before")
    @classmethod
    def require_integer_rating(cls, value: object) -> object:
        if type(value) is not int:
            raise ValueError("rating 必须是整数")
        return value


# [导读] 统一词卡去重键的引号和空白，同时保留决定拼写的法语重音符号。
def normalize_term_key(term: str) -> str:
    normalized = unicodedata.normalize("NFC", term).translate(str.maketrans("’‘`", "'''"))
    return " ".join(normalized.lower().split())


def _get_card(conn: sqlite3.Connection, card_id: str) -> sqlite3.Row:
    card = conn.execute("SELECT * FROM vocab_cards WHERE id = ?", (card_id,)).fetchone()
    if card is None:
        raise HTTPException(status_code=404, detail="词卡不存在")
    return card


def serialize_vocab_card(row: sqlite3.Row | dict[str, object]) -> dict[str, Any]:
    card: dict[str, Any] = dict(row)
    card["lang_meta"] = json.loads(card.pop("lang_meta_json"))
    card["ui_state"] = derive_ui_state(card.pop("fsrs_card_json"), card["last_review_at_us"])
    card["archived"] = card["archived_at_us"] is not None
    return card


@router.get("")
def list_vocab(
    request: Request,
    profile_id: Annotated[str, Query(min_length=1)],
    q: str | None = None,
    due_only: bool = False,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    cursor: Annotated[int | None, Query(ge=0, le=2**63 - 1)] = None,
) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    due_at_us = utc_now_us() if due_only else None
    after_card_pk = cursor if cursor is not None else 0
    with open_sqlite_connection(settings.db_path) as conn:
        if q is not None:
            rows = search_vocab_cards(
                conn, profile_id, q, limit, cursor=after_card_pk, due_at_us=due_at_us, lookahead=True,
            )
        else:
            rows = conn.execute(
                """
                SELECT * FROM vocab_cards
                WHERE profile_id = :profile_id AND archived_at_us IS NULL AND card_pk > :cursor
                  AND (
                      :due_at_us IS NULL
                      OR (mastery_override = 'none' AND fsrs_due_at_us <= :due_at_us)
                  )
                ORDER BY card_pk
                LIMIT :limit
                """,
                {
                    "profile_id": profile_id,
                    "cursor": after_card_pk,
                    "due_at_us": due_at_us,
                    "limit": limit + 1,
                },
            ).fetchall()
    return {
        "items": [serialize_vocab_card(row) for row in rows[:limit]],
        "next_cursor": rows[limit - 1]["card_pk"] if len(rows) > limit else None,
    }


@router.get("/{card_id}")
def get_card(card_id: str, request: Request, response: Response) -> dict[str, Any]:
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn:
        card = serialize_vocab_card(_get_card(conn, card_id))
    response.headers["ETag"] = format_etag(card["version"])
    return card


@router.patch("/{card_id}")
def patch_card(
    card_id: str,
    payload: VocabPatch,
    request: Request,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    version = parse_if_match(if_match)
    changes = payload.model_dump(exclude_unset=True)
    if not changes:
        raise HTTPException(status_code=422, detail="至少提供一个要修改的词卡字段")
    settings: Settings = request.app.state.settings
    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        card = _get_card(conn, card_id)
        if card["version"] != version:
            raise HTTPException(status_code=412, detail="词卡版本已更新")
        updated = conn.execute(
            """
            UPDATE vocab_cards SET
                meaning_native = COALESCE(:meaning_native, meaning_native),
                example_sentence = COALESCE(:example_sentence, example_sentence),
                example_translation = COALESCE(:example_translation, example_translation),
                mastery_override = COALESCE(:mastery_override, mastery_override),
                archived_at_us = CASE :archived
                    WHEN 1 THEN COALESCE(archived_at_us, :now_us)
                    WHEN 0 THEN NULL
                    ELSE archived_at_us
                END,
                version = version + 1,
                updated_at_us = :now_us
            WHERE id = :card_id AND version = :version
            RETURNING *
            """,
            {
                "meaning_native": changes.get("meaning_native"),
                "example_sentence": changes.get("example_sentence"),
                "example_translation": changes.get("example_translation"),
                "mastery_override": changes.get("mastery_override"),
                "archived": changes.get("archived"),
                "card_id": card_id,
                "version": version,
                "now_us": utc_now_us(),
            },
        ).fetchone()
        result = serialize_vocab_card(updated)
    response.headers["ETag"] = format_etag(result["version"])
    return result


# [导读] 在一个写事务内完成 FSRS 调度、词卡更新、评分日志和幂等回执。
@router.post("/{card_id}/review")
def review_card(
    card_id: str,
    payload: VocabReviewRequest,
    request: Request,
    response: Response,
    if_match: Annotated[str | None, Header()] = None,
    idempotency_key: Annotated[str | None, Header()] = None,
) -> dict[str, Any]:
    version = parse_if_match(if_match)
    idem_key = require_idempotency_key(idempotency_key)
    request_hash = canonical_request_hash(payload.model_dump(mode="json"))
    settings: Settings = request.app.state.settings

    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        card = _get_card(conn, card_id)
        profile_id = card["profile_id"]
        scope = json.dumps(["vocab_review", profile_id, card_id], ensure_ascii=False)
        receipt = lookup_idempotency_record(conn, scope, idem_key, request_hash)
        if receipt is not None:
            status_code, body = receipt
        else:
            body = _commit_review(conn, card, version, payload, scope, idem_key, request_hash)
            status_code = 200

    response.status_code = status_code
    response.headers["ETag"] = format_etag(body["card"]["version"])
    return body


def _commit_review(
    conn: sqlite3.Connection,
    card: sqlite3.Row,
    version: int,
    payload: VocabReviewRequest,
    scope: str,
    idem_key: str,
    request_hash: str,
) -> dict[str, Any]:
    if card["version"] != version:
        raise HTTPException(status_code=412, detail="词卡版本已更新")
    if card["fsrs_codec_version"] != FSRS_CODEC_VERSION:
        raise ValueError("当前应用无法读取该词卡的 FSRS 编码版本")
    outcome = schedule_card_review(card["fsrs_card_json"], payload.rating)
    updated = conn.execute(
        """
        UPDATE vocab_cards SET
            fsrs_card_json = ?, fsrs_due_at_us = ?, last_review_at_us = ?,
            version = version + 1, updated_at_us = ?
        WHERE id = ? AND version = ?
        RETURNING *
        """,
        (
            outcome.fsrs_card_json, outcome.fsrs_due_at_us, outcome.reviewed_at_us,
            outcome.reviewed_at_us, card["id"], version,
        ),
    ).fetchone()

    log_id = uuid4().hex
    # [约束] 日志键按词卡和版本区分，原请求键在对应作用域的回执中保存。
    log_key = canonical_request_hash([scope, idem_key, card["card_pk"], version])
    conn.execute(
        """
        INSERT INTO review_logs (
            id, profile_id, card_id, rating, source, fsrs_codec_version,
            fsrs_log_json, idempotency_key, reviewed_at_us
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            log_id, card["profile_id"], card["id"], payload.rating, payload.source,
            outcome.fsrs_codec_version, outcome.fsrs_log_json, log_key, outcome.reviewed_at_us,
        ),
    )
    body = {"card": serialize_vocab_card(updated), "review_log_id": log_id}
    store_idempotency_record(conn, scope, idem_key, request_hash, 200, body)
    return body
