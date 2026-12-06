import sqlite3


def escape_fts5_query(raw_query: str) -> str:
    tokens = [token for token in raw_query.strip().split() if token]
    if not tokens:
        return ""
    # [约束] 按词拆解并转义双引号，避免用户输入直接拼接进 FTS5 MATCH 语法
    quoted = [f'"{token.replace(chr(34), chr(34) * 2)}"' for token in tokens]
    return " ".join(quoted)


# [导读] 词库全文检索：结合去重音 FTS5 匹配与中文子串兜底，按学习者画像隔离查询
def search_vocab_cards(
    conn: sqlite3.Connection,
    profile_id: str,
    query: str,
    limit: int = 50,
) -> list[dict[str, object]]:
    if not 1 <= limit <= 200:
        raise ValueError("limit 必须在 1 到 200 之间")

    raw_q = query.strip()
    fts_q = escape_fts5_query(raw_q)
    if not fts_q:
        return []

    rows = conn.execute(
        """
        SELECT
            vc.card_pk,
            vc.id,
            vc.profile_id,
            vc.term,
            vc.term_key,
            vc.sense_key,
            vc.card_type,
            vc.meaning_native,
            vc.example_sentence,
            vc.example_translation,
            vc.fsrs_due_at_us,
            vc.last_review_at_us,
            vc.mastery_override,
            vc.version
        FROM vocab_cards AS vc
        WHERE vc.profile_id = :profile_id
          AND vc.archived_at_us IS NULL
          AND (
              vc.card_pk IN (
                  SELECT rowid
                  FROM vocab_cards_fts
                  WHERE vocab_cards_fts MATCH :fts_q
              )
              OR instr(vc.meaning_native, :raw_q) > 0
          )
        ORDER BY vc.card_pk ASC
        LIMIT :limit;
        """,
        {
            "profile_id": profile_id,
            "fts_q": fts_q,
            "raw_q": raw_q,
            "limit": limit,
        },
    ).fetchall()
    return [dict(row) for row in rows]


def rebuild_vocab_fts(conn: sqlite3.Connection) -> None:
    conn.execute("INSERT INTO vocab_cards_fts(vocab_cards_fts) VALUES('rebuild');")


def check_vocab_fts_integrity(conn: sqlite3.Connection) -> None:
    conn.execute(
        "INSERT INTO vocab_cards_fts(vocab_cards_fts, rank) VALUES('integrity-check', 1);"
    )
