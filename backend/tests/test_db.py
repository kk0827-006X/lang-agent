import sqlite3
from pathlib import Path

import pytest

from app.core.memory import create_initial_card_state, utc_now_us
from app.db.engine import (
    create_sqlmodel_engine,
    immediate_transaction,
    init_database,
    open_sqlite_connection,
)
from app.db.fts import check_vocab_fts_integrity, rebuild_vocab_fts, search_vocab_cards


def test_init_database_pragmas_and_strict_tables(tmp_path: Path) -> None:
    db_path = tmp_path / "test.db"
    info = init_database(db_path)

    assert info["strict"] is True
    assert info["fts5"] is True
    assert info["journal_mode"] == "wal"

    with open_sqlite_connection(db_path) as conn:
        assert conn.execute("PRAGMA journal_mode;").fetchone()[0].lower() == "wal"
        assert conn.execute("PRAGMA foreign_keys;").fetchone()[0] == 1
        assert conn.execute("PRAGMA busy_timeout;").fetchone()[0] == 5000
        assert conn.execute("PRAGMA synchronous;").fetchone()[0] == 1

        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table';"
            ).fetchall()
        }
        expected_tables = {
            "user_profiles",
            "media_assets",
            "scenes",
            "vocab_cards",
            "scene_cards",
            "speaking_sessions",
            "speaking_turns",
            "review_logs",
            "error_logs",
            "jobs",
            "idempotency_keys",
            "export_records",
            "vocab_cards_fts",
        }
        assert expected_tables.issubset(tables)

        now_us = utc_now_us()
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO user_profiles (id, language_key, created_at_us, updated_at_us)
                VALUES (NULL, 'en', ?, ?);
                """,
                (now_us, now_us),
            )

        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                """
                INSERT INTO user_profiles (id, language_key, version, created_at_us, updated_at_us)
                VALUES ('p_bad', 'en', 'not_int', ?, ?);
                """,
                (now_us, now_us),
            )


def test_sqlmodel_engine_configures_each_connection(tmp_path: Path) -> None:
    engine = create_sqlmodel_engine(tmp_path / "sqlmodel.db")
    try:
        with engine.connect() as first, engine.connect() as second:
            for conn in (first, second):
                assert conn.exec_driver_sql("PRAGMA journal_mode").scalar_one() == "wal"
                assert conn.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
                assert conn.exec_driver_sql("PRAGMA busy_timeout").scalar_one() == 5000
                assert conn.exec_driver_sql("PRAGMA synchronous").scalar_one() == 1
    finally:
        engine.dispose()


def test_immediate_transaction_rolls_back_on_exception(tmp_path: Path) -> None:
    db_path = tmp_path / "rollback.db"
    init_database(db_path)
    now_us = utc_now_us()
    with open_sqlite_connection(db_path) as conn:
        with pytest.raises(sqlite3.IntegrityError):
            with immediate_transaction(conn):
                conn.execute(
                    """
                    INSERT INTO user_profiles (id, language_key, created_at_us, updated_at_us)
                    VALUES ('p_en', 'en', ?, ?);
                    """,
                    (now_us, now_us),
                )
                assert conn.execute("SELECT COUNT(*) FROM user_profiles").fetchone()[0] == 1
                conn.execute("UPDATE user_profiles SET id = NULL;")

        assert not conn.in_transaction
        assert conn.execute("SELECT COUNT(*) FROM user_profiles").fetchone()[0] == 0


@pytest.mark.parametrize("limit", [-1, 0, 201])
@pytest.mark.parametrize("query", ["coffee", ""])
def test_vocab_search_rejects_out_of_range_limit(tmp_path: Path, limit: int, query: str) -> None:
    db_path = tmp_path / "limit.db"
    init_database(db_path)
    with open_sqlite_connection(db_path) as conn:
        with pytest.raises(ValueError, match="limit"):
            search_vocab_cards(conn, "p_en", query, limit=limit)


def test_composite_fk_and_fts5_vacuum_integrity(tmp_path: Path) -> None:
    db_path = tmp_path / "fts_vacuum.db"
    init_database(db_path)
    now_us = utc_now_us()

    with open_sqlite_connection(db_path) as conn:
        with immediate_transaction(conn):
            conn.execute(
                """
                INSERT INTO user_profiles (id, language_key, locale, created_at_us, updated_at_us)
                VALUES ('p_fr', 'fr', 'fr-FR', ?, ?),
                       ('p_en', 'en', 'en-US', ?, ?);
                """,
                (now_us, now_us, now_us, now_us),
            )
            conn.execute(
                """
                INSERT INTO scenes (id, profile_id, source_type, title, created_at_us, updated_at_us)
                VALUES ('s_en', 'p_en', 'diary', 'Coffee note', ?, ?);
                """,
                (now_us, now_us),
            )

            cards = [
                ("c_arret", "p_fr", "l'arrêt", "arret", "default", "phrase", "车站", "À l'arrêt de bus."),
                ("c_scene", "p_fr", "la scène", "scene", "default", "phrase", "场景", "Une scène animée."),
                ("c_livre_m", "p_fr", "le livre", "livre", "book", "word", "书", "Je lis le livre."),
                ("c_livre_f", "p_fr", "la livre", "livre", "pound", "word", "磅", "Une livre de beurre."),
            ]
            for idx, (cid, pid, term, term_key, sense_key, ctype, meaning, example) in enumerate(cards, start=1):
                fsrs_json, due_us = create_initial_card_state(idx)
                conn.execute(
                    """
                    INSERT INTO vocab_cards (
                        id, profile_id, term, term_key, sense_key, card_type,
                        meaning_native, example_sentence, fsrs_card_json, fsrs_due_at_us,
                        created_at_us, updated_at_us
                    )
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                    """,
                    (
                        cid,
                        pid,
                        term,
                        term_key,
                        sense_key,
                        ctype,
                        meaning,
                        example,
                        fsrs_json,
                        due_us,
                        now_us,
                        now_us,
                    ),
                )

            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO scene_cards (profile_id, scene_id, card_id, created_at_us)
                    VALUES ('p_fr', 's_en', 'c_arret', ?);
                    """,
                    (now_us,),
                )

            for field in ("card_pk", "rowid", "_rowid_", "oid"):
                with pytest.raises(sqlite3.IntegrityError, match=r"vocab_cards\.card_pk is immutable"):
                    conn.execute(f"UPDATE vocab_cards SET {field} = {field} + 100 WHERE id = 'c_scene';")

            conn.execute(
                """
                UPDATE vocab_cards
                SET example_sentence = 'Rendez-vous devant la scène principale.'
                WHERE id = 'c_scene';
                """
            )
            assert search_vocab_cards(conn, "p_fr", "animée") == []
            hits = search_vocab_cards(conn, "p_fr", "principale", limit=1)
            assert [row["id"] for row in hits] == ["c_scene"]

            deleted_rowid = conn.execute(
                "SELECT card_pk FROM vocab_cards WHERE id = 'c_livre_f';"
            ).fetchone()[0]
            assert conn.execute(
                "SELECT rowid FROM vocab_cards_fts WHERE vocab_cards_fts MATCH 'beurre';"
            ).fetchone()[0] == deleted_rowid
            conn.execute("DELETE FROM vocab_cards WHERE id = 'c_livre_f';")
            assert conn.execute(
                "SELECT rowid FROM vocab_cards_fts WHERE vocab_cards_fts MATCH 'beurre';"
            ).fetchall() == []
            check_vocab_fts_integrity(conn)
            rebuild_vocab_fts(conn)

        # [约束] VACUUM 必须在事务外执行。
        conn.execute("VACUUM;")
        check_vocab_fts_integrity(conn)

        arret_hits = search_vocab_cards(conn, "p_fr", "arret")
        assert [row["id"] for row in arret_hits] == ["c_arret"]

        scene_hits = search_vocab_cards(conn, "p_fr", "scene")
        assert [row["id"] for row in scene_hits] == ["c_scene"]

        livre_hits = search_vocab_cards(conn, "p_fr", "livre", limit=200)
        assert [row["id"] for row in livre_hits] == ["c_livre_m"]

        zh_hits = search_vocab_cards(conn, "p_fr", "车站")
        assert [row["id"] for row in zh_hits] == ["c_arret"]
