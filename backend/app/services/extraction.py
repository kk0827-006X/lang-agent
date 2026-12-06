import json
import sqlite3
from pathlib import Path
from typing import Annotated, Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator

from app.core.memory import create_initial_card_state, utc_now_us
from app.core.pack_schemas import CardType, EnglishLangMetaV1, FrenchLangMetaV1, LanguageKey
from app.core.prompts import NonEmptyText, extract_json_object
from app.db.engine import immediate_transaction, open_sqlite_connection
from app.services.vocab import normalize_term_key

LANG_META_MODELS = {"en": EnglishLangMetaV1, "fr": FrenchLangMetaV1}


class ExtractedCard(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    term: NonEmptyText
    sense_key: NonEmptyText
    card_type: CardType
    meaning_native: NonEmptyText
    example_sentence: NonEmptyText
    example_translation: str
    context_sentence: str
    lang_meta: FrenchLangMetaV1 | EnglishLangMetaV1

    @field_validator("lang_meta", mode="before")
    @classmethod
    def validate_language_metadata(cls, value: object, info: ValidationInfo) -> object:
        if info.context is not None:
            return info.context["lang_meta_model"].model_validate(value)
        return value


class ScenarioStageDraft(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    name: NonEmptyText
    goal: NonEmptyText
    actor_instruction: NonEmptyText


class ScenarioScriptDraft(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    title: NonEmptyText
    persona_role: NonEmptyText
    persona_tone: NonEmptyText
    stages: Annotated[list[ScenarioStageDraft], Field(min_length=1, max_length=4)]


class SceneExtractionOutput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    extracted_summary: NonEmptyText
    cards: Annotated[list[ExtractedCard], Field(min_length=1, max_length=12)]
    scenario_script: ScenarioScriptDraft | None = None


def parse_scene_extraction_json(raw_text: str, language_key: LanguageKey) -> SceneExtractionOutput:
    output = SceneExtractionOutput.model_validate(
        extract_json_object(raw_text), context={"lang_meta_model": LANG_META_MODELS[language_key]},
    )
    metadata = [card.lang_meta for card in output.cards]
    if language_key == "fr":
        if not any(
            isinstance(meta, FrenchLangMetaV1)
            and (meta.register_contrast is not None or meta.part_of_speech == "noun")
            for meta in metadata
        ):
            raise ValueError("法语提炼至少需要一张带阴阳性或语域对照的词卡")
    elif not any(
        isinstance(meta, EnglishLangMetaV1)
        and (meta.collocations or meta.ipa_us or meta.ipa_uk or meta.variety_contrast)
        for meta in metadata
    ):
        raise ValueError("英语提炼至少需要一张带搭配、音标或美英表达对照的词卡")
    return output


def _find_or_create_card(
    conn: sqlite3.Connection, profile_id: str, card: ExtractedCard, now_us: int,
) -> str:
    term_key = normalize_term_key(card.term)
    existing = conn.execute(
        """
        SELECT id FROM vocab_cards
        WHERE profile_id = ? AND term_key = ? AND sense_key = ? AND card_type = ?
        """,
        (profile_id, term_key, card.sense_key, card.card_type),
    ).fetchone()
    if existing is not None:
        return existing["id"]

    card_id = uuid4().hex
    # [约束] 先取得 SQLite 分配的 card_pk，再在提交前写入以它为 ID 的 FSRS 状态。
    row = conn.execute(
        """
        INSERT INTO vocab_cards (
            id, profile_id, term, term_key, sense_key, card_type, meaning_native,
            example_sentence, example_translation, lang_meta_json, fsrs_card_json,
            fsrs_due_at_us, created_at_us, updated_at_us
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '{}', ?, ?, ?)
        RETURNING card_pk
        """,
        (
            card_id, profile_id, card.term, term_key, card.sense_key, card.card_type,
            card.meaning_native, card.example_sentence, card.example_translation,
            card.lang_meta.model_dump_json(exclude_none=True), now_us, now_us, now_us,
        ),
    ).fetchone()
    card_pk = row["card_pk"]
    fsrs_json, due_us = create_initial_card_state(card_pk)
    conn.execute(
        "UPDATE vocab_cards SET fsrs_card_json = ?, fsrs_due_at_us = ? WHERE card_pk = ?",
        (fsrs_json, due_us, card_pk),
    )
    return card_id


# [导读] 将提炼结果关联到场景，复用同义项现有词卡的复习进度。
def persist_scene_extraction(
    db_path: Path,
    scene_id: str,
    profile_id: str,
    output: SceneExtractionOutput,
    *,
    job_id: str | None = None,
) -> dict[str, Any]:
    script_json = output.scenario_script.model_dump_json() if output.scenario_script is not None else None
    with open_sqlite_connection(db_path) as conn, immediate_transaction(conn):
        now_us = utc_now_us()
        updated = conn.execute(
            """
            UPDATE scenes SET extracted_summary = ?, scenario_script_json = ?, extract_status = 'ready',
                version = version + 1, updated_at_us = ?
            WHERE id = ? AND profile_id = ?
            """,
            (output.extracted_summary, script_json, now_us, scene_id, profile_id),
        )
        if updated.rowcount != 1:
            raise ValueError("场景不存在或不属于当前画像")

        card_ids = []
        for card in output.cards:
            card_id = _find_or_create_card(conn, profile_id, card, now_us)
            conn.execute(
                """
                INSERT OR IGNORE INTO scene_cards (profile_id, scene_id, card_id, context_sentence, created_at_us)
                VALUES (?, ?, ?, ?, ?)
                """,
                (profile_id, scene_id, card_id, card.context_sentence, now_us),
            )
            card_ids.append(card_id)
        result = {
            "scene_id": scene_id,
            "card_ids": list(dict.fromkeys(card_ids)),
            "extracted_summary": output.extracted_summary,
        }
        if job_id is not None:
            # [约束] 任务成功状态与场景和词卡结果同一事务提交。
            updated_job = conn.execute(
                """
                UPDATE jobs SET status = 'succeeded', result_json = ?, error_message = NULL, updated_at_us = ?
                WHERE id = ? AND profile_id = ? AND job_type = 'scene_extract' AND status = 'running'
                    AND json_extract(payload_json, '$.scene_id') = ?
                """,
                (json.dumps(result, ensure_ascii=False), now_us, job_id, profile_id, scene_id),
            )
            if updated_job.rowcount != 1:
                raise ValueError("场景提炼任务未处于运行状态")
    return result
