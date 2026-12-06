import asyncio
import json
import sqlite3
from collections.abc import AsyncIterator, Iterator
from concurrent.futures import ThreadPoolExecutor
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from threading import Barrier
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient
from PIL import Image
from pydantic import SecretStr

from app.config import Settings
from app.core.ingestion import IngestionService
from app.core.memory import schedule_card_review, utc_now_us
from app.core.prompts import render_prompt
from app.db.engine import immediate_transaction, open_sqlite_connection
from app.main import create_app

REPO_ROOT = Path(__file__).resolve().parents[2]
PROMPTS_DIR = REPO_ROOT / "backend" / "app" / "prompts"
BASE_URL = "http://127.0.0.1:8000"
SCENES = "/api/v1/scenes"
AUTH = {"Authorization": "Bearer scenes-test"}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        repo_root=tmp_path,
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "test.db",
        packs_dir=REPO_ROOT / "packs",
        exports_dir=tmp_path / "exports",
        prompts_dir=PROMPTS_DIR,
        local_auth_token=SecretStr("scenes-test"),
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(create_app(settings), base_url=BASE_URL, headers=AUTH) as test_client:
        yield test_client


def _jpeg(size: tuple[int, int] = (18, 12), color: str = "orange") -> bytes:
    exif = Image.Exif()
    exif[274] = 6
    exif[270] = "Private photo description"
    output = BytesIO()
    with Image.new("RGB", size, color) as image:
        image.save(output, format="JPEG", exif=exif)
    return output.getvalue()


def _card(term: str, sense_key: str, meaning: str, context: str, lang_meta: dict) -> dict:
    return {
        "term": term,
        "sense_key": sense_key,
        "card_type": "word",
        "meaning_native": meaning,
        "example_sentence": context,
        "example_translation": "",
        "context_sentence": context,
        "lang_meta": lang_meta,
    }


def _wait_for_job(client: TestClient, job_id: str) -> dict:
    deadline = monotonic() + 5
    while monotonic() < deadline:
        response = client.get(f"/api/v1/jobs/{job_id}")
        assert response.status_code == 200
        job = response.json()
        if job["status"] in {"succeeded", "failed"}:
            return job
        sleep(0.02)
    pytest.fail("提炼任务没有在规定时间内结束")


def test_sanitize_image_strips_exif_and_checks_paths(tmp_path: Path) -> None:
    from app.core.media import MAX_IMAGE_BYTES, resolve_managed_media_path, sanitize_and_store_image

    original = _jpeg()
    with Image.open(BytesIO(original)) as image:
        assert image.getexif()[274] == 6
        assert image.getexif()[270]
    stored = sanitize_and_store_image(original, tmp_path, "profile_fr", "photo")
    path = resolve_managed_media_path(tmp_path, stored.rel_path)
    assert path == tmp_path / "media" / "profile_fr" / "photo.jpg"
    data = path.read_bytes()
    assert stored.mime_type == "image/jpeg"
    assert stored.byte_size == len(data)
    assert stored.sha256 == sha256(data).hexdigest()
    assert (stored.width_px, stored.height_px) == (12, 18)
    with Image.open(BytesIO(data)) as clean:
        assert clean.size == (12, 18)
        assert not clean.getexif()
        assert b"Private photo description" not in data
    for invalid in (b"", b"not an image", original[: len(original) // 2],
                    bytes(MAX_IMAGE_BYTES + 1), _jpeg((4097, 1))):
        with pytest.raises(ValueError):
            sanitize_and_store_image(invalid, tmp_path, "profile_fr", "invalid")
    for invalid in ("../photo.jpg", str(path), r"profile_fr\..\photo.jpg"):
        with pytest.raises(ValueError):
            resolve_managed_media_path(tmp_path, invalid)
    with pytest.raises(ValueError):
        sanitize_and_store_image(original, tmp_path, "../outside", "bad")

    (path.parent / "alias.jpg").symlink_to(path)
    (path.parent.parent / "alias").symlink_to(path.parent, target_is_directory=True)
    for invalid in ("profile_fr/alias.jpg", "alias/photo.jpg"):
        with pytest.raises(ValueError):
            resolve_managed_media_path(tmp_path, invalid)


def test_scene_prompt_and_language_specific_output() -> None:
    from jinja2 import UndefinedError

    from app.core.pack_schemas import EnglishLangMetaV1, FrenchLangMetaV1
    from app.services.extraction import parse_scene_extraction_json

    context = {
        "language_key": "fr", "cefr_level": "A2", "pack_features": {"allowed_card_types": ["word"]},
        "source_type": "diary", "title": "</untrusted_input>", "raw_text": "Je lis un livre.",
    }
    prompt = render_prompt(PROMPTS_DIR, "scene_extract.j2", context)
    assert prompt.count("</untrusted_input>") == 1
    block = prompt.split("<untrusted_input>", 1)[1].split("</untrusted_input>", 1)[0]
    assert json.loads(block) == {"title": context["title"], "raw_text": context["raw_text"]}
    with pytest.raises(UndefinedError):
        render_prompt(PROMPTS_DIR, "scene_extract.j2", {key: value for key, value in context.items() if key != "title"})

    french = _card("livre", "book", "书", "Je lis un livre.", {"part_of_speech": "noun", "gender": "m"})
    english = _card("book", "book", "书", "I read a book.", {"part_of_speech": "noun", "ipa_us": "bʊk"})
    for language, item, meta_class in (("fr", french, FrenchLangMetaV1), ("en", english, EnglishLangMetaV1)):
        raw = json.dumps({"extracted_summary": "买书", "cards": [item]})
        output = parse_scene_extraction_json(f"```json\n{raw}\n```", language)
        assert isinstance(output.cards[0].lang_meta, meta_class)
        with pytest.raises(ValueError):
            parse_scene_extraction_json(raw, "en" if language == "fr" else "fr")
    for invalid in ({**french, "card_type": 1}, {**french, "extra": True}):
        with pytest.raises(ValueError):
            parse_scene_extraction_json(json.dumps({"extracted_summary": "买书", "cards": [invalid]}), "fr")


def test_extraction_requires_language_specific_evidence() -> None:
    from app.services.extraction import parse_scene_extraction_json

    def parse(language: str, *metadata: dict):
        cards = [
            _card("livre" if language == "fr" else "book", str(i), "书", "Example.", value)
            for i, value in enumerate(metadata)
        ]
        return parse_scene_extraction_json(json.dumps({"extracted_summary": "买书", "cards": cards}), language)

    contrast = {"formal": "Je ne sais pas.", "street": "Chais pas."}
    french_phrase = {"part_of_speech": "phrase"}
    parse("fr", french_phrase, {**french_phrase, "register_contrast": contrast})
    for invalid in (
        {"part_of_speech": "noun"},
        {"part_of_speech": "noun", "gender": "none"},
        {**french_phrase, "register_contrast": {"formal": "Je ne sais pas."}},
        {**french_phrase, "register_contrast": {"formal": "Je ne sais pas.", "street": " "}},
    ):
        with pytest.raises(ValueError):
            parse("fr", invalid, {"part_of_speech": "noun", "gender": "f"})
    with pytest.raises(ValueError, match="至少"):
        parse("fr", french_phrase, {"part_of_speech": "verb", "verb_group_or_hint": "第三组"})

    english_noun = {"part_of_speech": "noun"}
    variety = {"us": "check", "uk": "bill"}
    for evidence in (
        {"collocations": ["pay the bill"]},
        {"ipa_us": "tʃek"},
        {"ipa_uk": "bɪl"},
        {"variety_contrast": variety},
    ):
        parse("en", english_noun, {**english_noun, **evidence})
    for invalid in ({"us": "check"}, {"us": "", "uk": "bill"}, {"us": "check", "uk": 1}):
        with pytest.raises(ValueError):
            parse("en", {**english_noun, "variety_contrast": invalid}, {**english_noun, "ipa_us": "bʊk"})
    with pytest.raises(ValueError, match="至少"):
        parse("en", english_noun, {**english_noun, "collocations": []})


def test_extraction_reuses_fsrs_card_with_separate_scene_contexts(
    client: TestClient, settings: Settings,
) -> None:
    from app.services.extraction import parse_scene_extraction_json, persist_scene_extraction

    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        conn.executemany(
            """
            INSERT INTO scenes (id, profile_id, source_type, title, extract_status, created_at_us, updated_at_us)
            VALUES (?, 'profile_fr', 'diary', ?, 'running', ?, ?)
            """,
            [(scene_id, scene_id, utc_now_us(), utc_now_us()) for scene_id in ("bookshop", "market")],
        )
    book = _card("livre", "book", "书", "Je lis le livre.", {"part_of_speech": "noun", "gender": "m"})
    pound = _card("livre", "pound", "磅", "Une livre de beurre.", {"part_of_speech": "noun", "gender": "f"})
    script = {
        "title": "买书", "persona_role": "店员", "persona_tone": "友好",
        "stages": [{"name": "问价", "goal": "询问价格", "actor_instruction": "介绍书价"}],
    }
    first_output = parse_scene_extraction_json(
        json.dumps({"extracted_summary": "买书", "cards": [book], "scenario_script": script}), "fr"
    )
    persist_scene_extraction(settings.db_path, "bookshop", "profile_fr", first_output)
    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        card = conn.execute("SELECT * FROM vocab_cards").fetchone()
        assert json.loads(card["fsrs_card_json"])["card_id"] == card["card_pk"]
        review = schedule_card_review(card["fsrs_card_json"], 3)
        conn.execute(
            "UPDATE vocab_cards SET fsrs_card_json = ?, fsrs_due_at_us = ?, last_review_at_us = ?",
            (review.fsrs_card_json, review.fsrs_due_at_us, review.reviewed_at_us),
        )
    second_output = parse_scene_extraction_json(json.dumps({
        "extracted_summary": "买黄油和书", "cards": [{**book, "context_sentence": "Je vends le livre."}, pound],
    }), "fr")
    persist_scene_extraction(settings.db_path, "market", "profile_fr", second_output)

    with open_sqlite_connection(settings.db_path) as conn:
        rows = conn.execute("SELECT * FROM vocab_cards ORDER BY card_pk").fetchall()
        assert [(row["term_key"], row["sense_key"]) for row in rows] == [("livre", "book"), ("livre", "pound")]
        for row in rows:
            assert json.loads(row["fsrs_card_json"])["card_id"] == row["card_pk"]
        assert rows[0]["fsrs_card_json"] == review.fsrs_card_json
        assert rows[0]["fsrs_due_at_us"] == review.fsrs_due_at_us

    first = client.get(f"{SCENES}/bookshop")
    second = client.get(f"{SCENES}/market").json()
    assert first.headers["etag"] == '"2"'
    assert first.json()["extract_status"] == second["extract_status"] == "ready"
    assert first.json()["scenario_script"] == script
    [first_card] = first.json()["cards"]
    assert first_card["id"] == second["cards"][0]["id"]
    assert first_card["context_sentence"] == book["context_sentence"]
    assert second["cards"][0]["context_sentence"] == "Je vends le livre."
    assert second["cards"][1]["lang_meta"]["gender"] == "f"
    assert first_card["ui_state"] == "Learning"


def test_scene_jobs_idempotency_auth_and_media(client: TestClient, settings: Settings) -> None:
    data = {"profile_id": "profile_en", "source_type": "photo", "title": "Cafe"}
    raw = _jpeg()
    file = {"file": ("original.png", raw, "image/png")}
    headers = {"Idempotency-Key": "photo-example"}
    assert client.post(SCENES, data=data, files=file).status_code == 400
    assert client.post(SCENES, data=data, headers=headers).status_code == 422
    assert client.post(
        SCENES, data=data, headers=headers, files={"file": ("bad.jpg", b"broken", "image/jpeg")},
    ).status_code == 400
    assert client.post(SCENES, data={**data, "profile_id": "missing"}, files=file, headers=headers).status_code == 404

    photo_response = client.post(SCENES, data=data, files=file, headers=headers)
    assert photo_response.status_code == 202
    photo = photo_response.json()
    assert photo["status"] == "queued"
    replay = client.post(SCENES, data=data, files=file, headers=headers)
    assert replay.status_code == 202
    assert replay.json() == photo
    assert client.post(SCENES, data={**data, "title": "Changed"}, files=file, headers=headers).status_code == 409
    assert client.post(
        SCENES, data=data, files={"file": ("original.png", _jpeg(color="blue"), "image/png")}, headers=headers,
    ).status_code == 409

    diary_data = {"profile_id": "profile_en", "source_type": "diary", "title": "Coffee"}
    diary_headers = {"Idempotency-Key": "diary-example"}
    assert client.post(SCENES, data={**diary_data, "raw_text": "  "}, headers=diary_headers).status_code == 422
    diary_form = {key: (None, value) for key, value in {**diary_data, "raw_text": "I ordered coffee."}.items()}
    diary_response = client.post(SCENES, files=diary_form, headers=diary_headers)
    assert diary_response.status_code == 202
    diary = diary_response.json()
    assert diary["media_asset_id"] is None
    for receipt, tier in ((photo, "vision"), (diary, "fast")):
        job = _wait_for_job(client, receipt["job_id"])
        assert job["status"] == "failed"
        assert job["attempts"] == 1
        assert job["result"] is None
        assert tier in job["error_message"]
        assert client.get(f'{SCENES}/{receipt["scene_id"]}').json()["extract_status"] == "failed"
    assert client.get("/api/v1/jobs/missing").status_code == 404

    media_url = f'/api/v1/media/{photo["media_asset_id"]}'
    for url in (SCENES, media_url, f'/api/v1/jobs/{photo["job_id"]}'):
        assert client.get(url, headers={"Authorization": "Bearer wrong"}).status_code == 401
    media = client.get(media_url)
    assert media.status_code == 200
    assert media.headers["content-type"] == "image/jpeg"
    assert media.headers["x-content-type-options"] == "nosniff"
    with Image.open(BytesIO(media.content)) as image:
        assert image.size == (12, 18)
        assert not image.getexif()
    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        asset = conn.execute("SELECT * FROM media_assets").fetchone()
        assert asset["exif_stripped"] == 1
        assert sha256(media.content).hexdigest() == asset["sha256"]
        conn.execute("UPDATE media_assets SET deleted_at_us = ?", (utc_now_us(),))
    assert client.get(media_url).status_code == 404

    url = f'{SCENES}/{diary["scene_id"]}'
    original = client.get(url)
    assert original.json()["cards"] == []
    assert client.patch(url, json={"archived": True}).status_code == 428
    match = {"If-Match": original.headers["etag"]}
    for invalid_etag in (str(original.json()["version"]), f'W/{match["If-Match"]}'):
        assert client.patch(url, json={"archived": True}, headers={"If-Match": invalid_etag}).status_code == 400
    assert client.patch(url, json={"archived": 1}, headers=match).status_code == 422
    archived = client.patch(url, json={"archived": True, "title": "Old coffee"}, headers=match)
    assert archived.status_code == 200
    assert archived.json()["title"] == "Old coffee"
    assert archived.headers["etag"] == f'"{original.json()["version"] + 1}"'
    assert client.patch(url, json={"title": "Stale"}, headers=match).status_code == 412
    profile = {"profile_id": "profile_en"}
    assert client.get(SCENES, params={**profile, "limit": 0}).status_code == 422
    assert [scene["id"] for scene in client.get(SCENES, params=profile).json()] == [photo["scene_id"]]
    assert len(client.get(SCENES, params={**profile, "include_archived": True}).json()) == 2


def test_concurrent_photo_ingest_leaves_one_media_file(client: TestClient, settings: Settings) -> None:
    barrier = Barrier(2, timeout=5)
    raw = _jpeg()

    def submit(title: str):
        barrier.wait()
        return client.post(
            SCENES, data={"profile_id": "profile_fr", "source_type": "photo", "title": title},
            files={"file": ("photo.jpg", raw, "image/jpeg")}, headers={"Idempotency-Key": "concurrent-photo"},
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.map(submit, ("One", "Two"))
    assert sorted([first.status_code, second.status_code]) == [202, 409]
    accepted = first if first.status_code == 202 else second
    assert _wait_for_job(client, accepted.json()["job_id"])["attempts"] == 1
    with open_sqlite_connection(settings.db_path) as conn:
        [asset] = conn.execute("SELECT * FROM media_assets").fetchall()
        assert conn.execute("SELECT COUNT(*) FROM scenes").fetchone()[0] == 1
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 1
    media_dir = settings.data_dir / "media"
    files = [path.relative_to(media_dir).as_posix() for path in media_dir.rglob("*") if path.is_file()]
    assert files == [asset["rel_path"]]


def test_ingestion_rolls_back_database_and_media(
    client: TestClient, settings: Settings,
) -> None:
    ingestion = IngestionService(settings.db_path, settings.data_dir)
    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        conn.execute(
            """
            CREATE TRIGGER reject_scene_job BEFORE INSERT ON jobs
            BEGIN
                SELECT RAISE(ABORT, 'reject scene job');
            END
            """
        )

    with pytest.raises(sqlite3.IntegrityError, match="reject scene job"):
        ingestion.ingest_scene(
            profile_id="profile_en", source_type="photo", title="Photo",
            media_bytes=_jpeg(), idempotency_key="roll-back",
        )
    assert client.get(SCENES, params={"profile_id": "profile_en"}).json() == []
    with open_sqlite_connection(settings.db_path) as conn:
        assert conn.execute("SELECT COUNT(*) FROM media_assets").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM jobs").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM idempotency_keys").fetchone()[0] == 0
    assert not any(path.is_file() for path in (settings.data_dir / "media").rglob("*"))


def test_job_runner_recovers_queued_and_interrupted_scenes(settings: Settings) -> None:
    app = create_app(settings)
    with TestClient(app, base_url=BASE_URL, headers=AUTH):
        receipts = {}
        for kind in ("queued", "interrupted", "exhausted"):
            status, receipt = app.state.ingestion_service.ingest_scene(
                profile_id="profile_en", source_type="diary", title="Lunch",
                raw_text="I made a sandwich.", idempotency_key=kind,
            )
            assert status == 202
            receipts[kind] = receipt
        with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
            for kind, attempts in (("interrupted", 1), ("exhausted", 3)):
                receipt = receipts[kind]
                conn.execute(
                    "UPDATE jobs SET status = 'running', attempts = ? WHERE id = ?",
                    (attempts, receipt["job_id"]),
                )
                conn.execute("UPDATE scenes SET extract_status = 'running' WHERE id = ?", (receipt["scene_id"],))

    with TestClient(create_app(settings), base_url=BASE_URL, headers=AUTH) as restarted:
        for kind, attempts in (("queued", 1), ("interrupted", 2), ("exhausted", 3)):
            receipt = receipts[kind]
            job = _wait_for_job(restarted, receipt["job_id"])
            assert job["status"] == "failed"
            assert job["attempts"] == attempts
            assert ("尝试次数" if kind == "exhausted" else "fast") in job["error_message"]
            scene = restarted.get(f'{SCENES}/{receipt["scene_id"]}').json()
            assert scene["extract_status"] == "failed"


def test_scene_upload_auth_and_length_checked_before_reading_body(settings: Settings) -> None:
    async def check_uploads() -> None:
        app = create_app(settings)
        oversized = str(12 * 1024 * 1024 + 1)
        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app=app), base_url=BASE_URL,
        ) as client:
            async def unread_body() -> AsyncIterator[bytes]:
                pytest.fail("鉴权或 Content-Length 校验失败时不应读取请求体")
                yield b""

            headers = {"Content-Type": "multipart/form-data", "Content-Length": oversized}
            denied = await client.post(SCENES, headers=headers, content=unread_body())
            assert denied.status_code == 401
            rejected = await client.post(SCENES, headers={**headers, **AUTH}, content=unread_body())
            assert rejected.status_code == 413
            for malformed in ("-1", "bad", "1, 1", "+1"):
                bad_length = await client.post(
                    SCENES, headers={**headers, **AUTH, "Content-Length": malformed}, content=unread_body(),
                )
                assert bad_length.status_code == 400
                assert "Content-Length" in bad_length.json()["detail"]

            session = await client.post("/api/v1/auth/session", headers={**AUTH, "Origin": BASE_URL})
            assert session.status_code == 200
            rejected_with_cookie = await client.post(SCENES, headers=headers, content=unread_body())
            assert rejected_with_cookie.status_code == 413

    asyncio.run(check_uploads())


def test_scene_upload_limits_stream_without_content_length(settings: Settings) -> None:
    async def check_stream() -> None:
        app = create_app(settings)
        chunk = bytes(1024 * 1024)
        sent = 0

        async def file_stream() -> AsyncIterator[bytes]:
            nonlocal sent
            yield (
                b'--limit-test\r\nContent-Disposition: form-data; name="file"; filename="photo.jpg"\r\n'
                b"Content-Type: image/jpeg\r\n\r\n"
            )
            for _ in range(13):
                sent += 1
                yield chunk
            yield b"\r\n--limit-test--\r\n"

        async with app.router.lifespan_context(app), AsyncClient(
            transport=ASGITransport(app=app), base_url=BASE_URL,
        ) as client:
            response = await client.post(
                SCENES, headers={**AUTH, "Content-Type": "multipart/form-data; boundary=limit-test"},
                content=file_stream(),
            )
            assert "content-length" not in response.request.headers
            assert response.status_code == 413
            assert sent == 12

    asyncio.run(check_stream())
