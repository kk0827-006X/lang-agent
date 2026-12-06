import asyncio
import json
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from pathlib import Path
from threading import Barrier

import pytest
from fastapi.testclient import TestClient
from httpx import ASGITransport, AsyncClient, Response
from jinja2 import UndefinedError
from pydantic import SecretStr

from app.config import Settings
from app.core.http_guards import canonical_request_hash, store_idempotency_record
from app.core.memory import create_initial_card_state, us_to_datetime, utc_now_us
from app.core.prompts import parse_onboarding_eval_json, render_prompt
from app.db.engine import immediate_transaction, open_sqlite_connection
from app.main import create_app
from app.services.profiles import OnboardingEvaluateRequest
from app.services.vocab import normalize_term_key

REPO_ROOT = Path(__file__).resolve().parents[2]
PROMPTS_DIR = REPO_ROOT / "backend" / "app" / "prompts"
PROFILES = "/api/v1/profiles"
VOCAB = "/api/v1/vocab"
ONBOARDING = f"{PROFILES}/profile_en/onboarding/evaluate"
AUTH = {"Authorization": "Bearer profiles-vocab-test"}
EVALUATION = {
    "cefr_level": "A2",
    "radar": {
        "listening": 38,
        "speaking": 42.5,
        "vocabulary": 47,
        "grammar": 45,
        "pragmatics": 52,
    },
    "weaknesses": ["过去时"],
    "summary": "能进行简短交流。",
    "recommended_focus": "用过去时描述日常经历。",
}
LISTENING_ANSWER = {
    "kind": "listening",
    "question": "What did the speaker order?",
    "answer": "A coffee.",
}
EXPRESSION_ANSWER = {"question": "How would you order tea?", "answer": "Could I have some tea?"}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        repo_root=tmp_path,
        data_dir=tmp_path / "data",
        db_path=tmp_path / "data" / "test.db",
        packs_dir=REPO_ROOT / "packs",
        exports_dir=tmp_path / "exports",
        prompts_dir=PROMPTS_DIR,
        local_auth_token=SecretStr("profiles-vocab-test"),
    )


@pytest.fixture
def client(settings: Settings) -> Iterator[TestClient]:
    with TestClient(
        create_app(settings), base_url="http://127.0.0.1:8000", headers=AUTH
    ) as test_client:
        yield test_client


def _add_card(
    db_path: Path,
    card_id: str,
    term: str,
    meaning: str,
    *,
    sense_key: str = "default",
    profile_id: str = "profile_fr",
    days_until_due: int = -1,
) -> None:
    now_us = utc_now_us()
    due = us_to_datetime(now_us) + timedelta(days=days_until_due)
    with open_sqlite_connection(db_path) as conn, immediate_transaction(conn):
        card_pk = conn.execute(
            "SELECT COALESCE(MAX(card_pk), 0) + 1 FROM vocab_cards"
        ).fetchone()[0]
        fsrs_json, due_us = create_initial_card_state(card_pk, due)
        conn.execute(
            """
            INSERT INTO vocab_cards (
                card_pk, id, profile_id, term, term_key, sense_key, card_type, meaning_native,
                example_sentence, lang_meta_json, fsrs_card_json, fsrs_due_at_us,
                created_at_us, updated_at_us
            )
            VALUES (?, ?, ?, ?, ?, ?, 'word', ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                card_pk, card_id, profile_id, term, normalize_term_key(term), sense_key,
                meaning, term, '{"gender":"feminine"}', fsrs_json, due_us, now_us, now_us,
            ),
        )


def test_default_profiles_and_optimistic_patch(client: TestClient, settings: Settings) -> None:
    response = client.get(PROFILES)
    assert response.status_code == 200
    assert [(p["id"], p["language_key"], p["locale"]) for p in response.json()] == [
        ("profile_en", "en", "en-US"),
        ("profile_fr", "fr", "fr-FR"),
    ]
    url = f"{PROFILES}/profile_en"
    original = client.get(url)
    assert original.headers["etag"] == '"1"'
    assert original.json()["last_evaluation"] is None
    payload = {"cefr_level": "A2", "interests": ["travel"], "onboarding_completed": True}
    assert client.patch(url, json=payload).status_code == 428
    for invalid_etag in ("1", 'W/"1"', '"0"', '"1", "2"'):
        assert client.patch(url, json=payload, headers={"If-Match": invalid_etag}).status_code == 400
    assert client.patch(url, json=payload, headers={"If-Match": '"2"'}).status_code == 412
    for invalid in ({"language_key": "fr"}, {"onboarding_completed": 1}, {"interests": None}):
        assert client.patch(url, json=invalid, headers={"If-Match": '"1"'}).status_code == 422
    assert client.patch(
        url, json=payload, headers={"If-Match": '"1"', "Authorization": "Bearer wrong"}
    ).status_code == 401

    patched = client.patch(url, json=payload, headers={"If-Match": '"1"'})
    assert patched.status_code == 200
    assert patched.headers["etag"] == '"2"'
    updated = patched.json()
    assert {**updated, "last_evaluation": None} == {
        **original.json(), **payload, "version": 2, "updated_at_us": updated["updated_at_us"],
    }
    assert client.get(f"{PROFILES}/missing").status_code == 404
    with TestClient(create_app(settings), base_url="http://127.0.0.1:8000", headers=AUTH) as restarted:
        assert restarted.get(url).json() == {**updated, "last_evaluation": None}


def test_profiles_show_latest_evaluation_even_after_receipt_expires(
    client: TestClient, settings: Settings,
) -> None:
    previous = {**EVALUATION, "cefr_level": "A1"}
    receipts = [("first", previous, 86_400), ("latest", EVALUATION, -1)]
    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        for key, evaluation, ttl in receipts:
            store_idempotency_record(
                conn, "onboarding:profile_en", key, canonical_request_hash({"key": key}),
                200, {"evaluation": evaluation}, ttl_seconds=ttl,
            )
    all_profiles = client.get(PROFILES).json()
    assert [profile["last_evaluation"] for profile in all_profiles] == [EVALUATION, None]
    response = client.get(f"{PROFILES}/profile_en")
    assert response.status_code == 200
    assert response.json() == all_profiles[0]
    assert response.headers["etag"] == '"1"'


def test_onboarding_prompt_and_strict_json() -> None:
    request_data = {"interests": ["</untrusted_input>"], "self_level": "A2", "answers": []}
    for language_key in ("en", "fr"):
        prompt = render_prompt(
            PROMPTS_DIR, "onboarding_eval.j2", {"language_key": language_key, "request_data": request_data}
        )
        assert prompt.count("</untrusted_input>") == 1
        untrusted = prompt.split("<untrusted_input>", 1)[1].split("</untrusted_input>", 1)[0]
        assert json.loads(untrusted) == request_data
    with pytest.raises(UndefinedError):
        render_prompt(PROMPTS_DIR, "onboarding_eval.j2", {"language_key": "en"})
    for invalid_name in ("../onboarding_eval.j2", r"..\onboarding_eval.j2", "a..j2"):
        with pytest.raises(ValueError):
            render_prompt(PROMPTS_DIR, invalid_name, {})

    raw = json.dumps(EVALUATION, ensure_ascii=False)
    for result in (raw, f"```json\n{raw}\n```"):
        assert parse_onboarding_eval_json(result).model_dump() == EVALUATION
    for invalid in (
        "[]", "{", f"{raw} trailing text",
        json.dumps({**EVALUATION, "cefr_level": "A0"}),
        json.dumps({**EVALUATION, "weaknesses": [" "]}),
        json.dumps({**EVALUATION, "radar": {**EVALUATION["radar"], "listening": "38"}}),
        json.dumps({**EVALUATION, "radar": {**EVALUATION["radar"], "speaking": 101}}),
        json.dumps({**EVALUATION, "unexpected": True}),
    ):
        with pytest.raises(ValueError):
            parse_onboarding_eval_json(invalid)


def test_onboarding_validates_request_before_model_call(client: TestClient) -> None:
    data = {"interests": ["travel"], "answers": [LISTENING_ANSWER, EXPRESSION_ANSWER]}
    assert client.post(ONBOARDING, json=data).status_code == 400
    assert client.post(ONBOARDING, json=data, headers={"Idempotency-Key": "x" * 129}).status_code == 400
    headers = {"Idempotency-Key": "placement"}
    for invalid in (
        {"answers": data["answers"]},
        {**data, "self_level": "fluent"},
        {**data, "answers": [LISTENING_ANSWER, {**EXPRESSION_ANSWER, "answer": 4}]},
        {**data, "answers": []},
        {**data, "answers": [LISTENING_ANSWER]},
        {**data, "answers": [LISTENING_ANSWER, LISTENING_ANSWER]},
        {**data, "answers": [EXPRESSION_ANSWER, EXPRESSION_ANSWER]},
        {**data, "answers": [LISTENING_ANSWER, *([EXPRESSION_ANSWER] * 8)]},
        {**data, "answers": [LISTENING_ANSWER, {**EXPRESSION_ANSWER, "kind": "reading"}]},
        {**data, "interests": "travel"},
        {**data, "unexpected": True},
    ):
        assert client.post(ONBOARDING, json=invalid, headers=headers).status_code == 422
    url = f"{PROFILES}/missing/onboarding/evaluate"
    assert client.post(url, json=data, headers=headers).status_code == 404
    assert client.post(
        url, json={**data, "answers": [LISTENING_ANSWER, *([EXPRESSION_ANSWER] * 7)]}, headers=headers,
    ).status_code == 404
    assert client.get(f"{PROFILES}/profile_en").headers["etag"] == '"1"'


def test_onboarding_waiters_replay_the_committed_receipt(client: TestClient, settings: Settings) -> None:
    profile = client.get(f"{PROFILES}/profile_en").json()
    data = {"interests": [], "answers": [LISTENING_ANSWER, EXPRESSION_ANSWER]}
    request_hash = canonical_request_hash(OnboardingEvaluateRequest.model_validate(data).model_dump(mode="json"))
    body = {"profile": profile, "evaluation": EVALUATION}
    key = ("profile_en", "in-progress")
    headers = {**AUTH, "Idempotency-Key": key[1]}

    async def submit_concurrently() -> None:
        lock = asyncio.Lock()
        client.app.state.onboarding_locks[key] = lock
        async with AsyncClient(
            transport=ASGITransport(app=client.app, raise_app_exceptions=False),
            base_url="http://127.0.0.1:8000",
        ) as async_client:
            async with lock:
                requests = [
                    asyncio.create_task(async_client.post(ONBOARDING, json=data, headers=headers))
                    for _ in range(2)
                ]
                done, _ = await asyncio.wait(requests, timeout=0.1)
                assert not done
                with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
                    store_idempotency_record(conn, "onboarding:profile_en", key[1], request_hash, 200, body)

            for response in await asyncio.wait_for(asyncio.gather(*requests), timeout=5):
                assert response.status_code == 200
                assert response.json() == body
            conflict = await async_client.post(ONBOARDING, json={**data, "interests": ["sports"]}, headers=headers)
            assert conflict.status_code == 409
        del lock
        assert key not in client.app.state.onboarding_locks

    assert client.portal is not None
    client.portal.call(submit_concurrently)


def test_normalize_term_key_keeps_accents_and_distinct_senses(
    client: TestClient, settings: Settings
) -> None:
    assert normalize_term_key("  L’ARRE\u0302T\tde   l‘E\u0301cole `  ") == "l'arrêt de l'école '"
    assert normalize_term_key(" É È À Ç ") == "é è à ç"
    assert normalize_term_key("le livre") != normalize_term_key("la livre")
    _add_card(settings.db_path, "book", "livre", "书", sense_key="book")
    _add_card(settings.db_path, "pound", "livre", "磅", sense_key="pound")
    response = client.get(VOCAB, params={"profile_id": "profile_fr", "q": "livre"})
    assert [card["sense_key"] for card in response.json()["items"]] == ["book", "pound"]


def test_vocab_search_filters_and_paginates(client: TestClient, settings: Settings) -> None:
    _add_card(settings.db_path, "arret", "l’arrêt", "公交车站")
    _add_card(settings.db_path, "scene", "la scène", "车站场景", days_until_due=2)
    _add_card(settings.db_path, "other", "arrêt", "车站", profile_id="profile_en")
    params = {"profile_id": "profile_fr"}
    assert client.get(VOCAB).status_code == 422
    assert client.get(VOCAB, params={**params, "limit": 201}).status_code == 422

    for query in ("arret", "车站"):
        result = client.get(VOCAB, params={**params, "q": query, "limit": 1}).json()
        [card] = result["items"]
        assert card["id"] == "arret"
        assert card["ui_state"] == "New"
        assert card["lang_meta"] == {"gender": "feminine"}
        if query == "车站":
            assert result["next_cursor"] == card["card_pk"]
            second = client.get(
                VOCAB, params={**params, "q": query, "limit": 1, "cursor": result["next_cursor"]}
            ).json()
            assert [item["id"] for item in second["items"]] == ["scene"]
            assert second["next_cursor"] is None
        else:
            assert result["next_cursor"] is None

    page = client.get(VOCAB, params={**params, "limit": 1}).json()
    next_page = client.get(VOCAB, params={**params, "limit": 1, "cursor": page["next_cursor"]}).json()
    assert [card["id"] for card in next_page["items"]] == ["scene"]
    assert next_page["next_cursor"] is None
    for query in ({}, {"q": "车站"}):
        due = client.get(VOCAB, params={**params, **query, "due_only": True}).json()
        assert [card["id"] for card in due["items"]] == ["arret"]


def test_vocab_patch_version_and_archive(client: TestClient, settings: Settings) -> None:
    _add_card(settings.db_path, "arret", "arrêt", "公交车站")
    url = f"{VOCAB}/arret"
    assert client.get(url).headers["etag"] == '"1"'
    change = {"meaning_native": "停靠站", "mastery_override": "mastered"}
    assert client.patch(url, json=change).status_code == 428
    assert client.patch(url, json=change, headers={"If-Match": '"3"'}).status_code == 412
    assert client.patch(url, json={"term": "stop"}, headers={"If-Match": '"1"'}).status_code == 422
    assert client.patch(url, json={"archived": "true"}, headers={"If-Match": '"1"'}).status_code == 422
    result = client.patch(url, json=change, headers={"If-Match": '"1"'})
    assert result.status_code == 200
    assert result.headers["etag"] == '"2"'
    assert result.json()["version"] == 2
    assert result.json()["meaning_native"] == "停靠站"
    params = {"profile_id": "profile_fr"}
    assert client.get(VOCAB, params={**params, "due_only": True}).json()["items"] == []
    assert client.get(VOCAB, params={**params, "q": "公交车站"}).json()["items"] == []
    assert client.get(VOCAB, params={**params, "q": "停靠站"}).json()["items"]
    archived = client.patch(url, json={"archived": True}, headers={"If-Match": '"2"'})
    assert archived.json()["archived"] is True
    for query in ({}, {"q": "arret"}):
        assert client.get(VOCAB, params={**params, **query}).json()["items"] == []
    assert client.patch(url, json={"archived": False}, headers={"If-Match": '"3"'}).json()["archived"] is False


def test_concurrent_reviews_commit_once_and_replay(client: TestClient, settings: Settings) -> None:
    _add_card(settings.db_path, "arret", "arrêt", "公交车站")
    url = f"{VOCAB}/arret/review"
    barrier = Barrier(2, timeout=10)

    def submit(idem_key: str) -> tuple[str, Response]:
        barrier.wait()
        return idem_key, client.post(
            url, json={"rating": 3}, headers={"If-Match": '"1"', "Idempotency-Key": idem_key}
        )

    with ThreadPoolExecutor(max_workers=2) as executor:
        first, second = executor.map(submit, ("page-one", "page-two"))

    assert sorted([first[1].status_code, second[1].status_code]) == [200, 412]
    winner_key, winner = first if first[1].status_code == 200 else second
    assert winner.headers["etag"] == '"2"'
    assert winner.json()["card"]["version"] == 2

    headers = {"If-Match": '"1"', "Idempotency-Key": winner_key}
    replay = client.post(url, json={"rating": 3, "source": "flashcard"}, headers=headers)
    assert replay.status_code == 200
    assert replay.headers["etag"] == winner.headers["etag"]
    assert replay.content == winner.content
    assert client.post(url, json={"rating": 4}, headers=headers).status_code == 409

    with open_sqlite_connection(settings.db_path) as conn:
        assert conn.execute("PRAGMA journal_mode").fetchone()[0] == "wal"
        [log] = conn.execute("SELECT * FROM review_logs").fetchall()
        assert log["id"] == winner.json()["review_log_id"]
        assert log["rating"] == 3
        card = conn.execute("SELECT * FROM vocab_cards WHERE id = 'arret'").fetchone()
        assert card["version"] == 2
        assert card["last_review_at_us"] == log["reviewed_at_us"]
        assert card["fsrs_due_at_us"] == winner.json()["card"]["fsrs_due_at_us"]
        assert conn.execute("SELECT COUNT(*) FROM idempotency_keys").fetchone()[0] == 1


def test_review_scope_expiry_and_strict_rating(client: TestClient, settings: Settings) -> None:
    _add_card(settings.db_path, "arret", "arrêt", "公交车站")
    _add_card(settings.db_path, "scene", "scène", "场景")
    url = f"{VOCAB}/arret/review"
    headers = {"If-Match": '"1"', "Idempotency-Key": "review"}
    assert client.post(url, json={"rating": 3}, headers={"If-Match": '"1"'}).status_code == 400
    assert client.post(url, json={"rating": 3}, headers={"Idempotency-Key": "review"}).status_code == 428
    for invalid_etag in ("1", 'W/"1"'):
        assert client.post(url, json={"rating": 3}, headers={**headers, "If-Match": invalid_etag}).status_code == 400
    for rating in (True, 1.0, "3", 5):
        assert client.post(url, json={"rating": rating}, headers=headers).status_code == 422
    assert client.post(url, json={"rating": 3}, headers=headers).status_code == 200
    assert client.post(f"{VOCAB}/scene/review", json={"rating": 3}, headers=headers).status_code == 200
    with open_sqlite_connection(settings.db_path) as conn, immediate_transaction(conn):
        conn.execute("UPDATE idempotency_keys SET expires_at_us = 0")
    renewed = client.post(url, json={"rating": 4}, headers={**headers, "If-Match": '"2"'})
    assert renewed.status_code == 200
    assert renewed.headers["etag"] == '"3"'
