import sqlite3
from pathlib import Path
import pytest
from app.core.memory import create_initial_card_state, utc_now_us
from app.db.engine import immediate_transaction, init_database, open_sqlite_connection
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
        # 验证 TEXT PRIMARY KEY NOT NULL 与 STRICT 类型约束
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

            # 跨画像关联应被复合外键拦截
            with pytest.raises(sqlite3.IntegrityError):
                conn.execute(
                    """
                    INSERT INTO scene_cards (profile_id, scene_id, card_id, created_at_us)
                    VALUES ('p_fr', 's_en', 'c_arret', ?);
                    """,
                    (now_us,),
                )

            # 更新一条词卡以触发 vocab_cards_au 并重建 FTS5
            conn.execute(
                """
                UPDATE vocab_cards
                SET example_sentence = 'Rendez-vous devant la scène principale.'
                WHERE id = 'c_scene';
                """
            )
            rebuild_vocab_fts(conn)

        # VACUUM 必须在事务外执行，之后校验 FTS5 与 card_pk 一致性
        conn.execute("VACUUM;")
        check_vocab_fts_integrity(conn)

        arret_hits = search_vocab_cards(conn, "p_fr", "arret")
        assert [row["id"] for row in arret_hits] == ["c_arret"]

        scene_hits = search_vocab_cards(conn, "p_fr", "scene")
        assert [row["id"] for row in scene_hits] == ["c_scene"]

        livre_hits = search_vocab_cards(conn, "p_fr", "livre")
        assert {row["id"] for row in livre_hits} == {"c_livre_m", "c_livre_f"}

        zh_hits = search_vocab_cards(conn, "p_fr", "车站")
        assert [row["id"] for row in zh_hits] == ["c_arret"]
