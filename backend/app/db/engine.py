import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlmodel import create_engine

SCHEMA_PATH = Path(__file__).resolve().with_name("schema.sql")


def configure_sqlite_connection(conn: sqlite3.Connection) -> None:
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    conn.execute("PRAGMA busy_timeout = 5000;")
    conn.execute("PRAGMA synchronous = NORMAL;")


def check_sqlite_capabilities(conn: sqlite3.Connection) -> dict[str, object]:
    try:
        conn.execute("CREATE TEMP TABLE _strict_probe (id TEXT PRIMARY KEY NOT NULL) STRICT;")
        conn.execute("DROP TABLE _strict_probe;")
    except sqlite3.Error as exc:
        raise RuntimeError(
            f"SQLite {sqlite3.sqlite_version} 不支持 STRICT 表，无法启动: {exc}"
        ) from exc

    try:
        conn.execute("CREATE VIRTUAL TABLE temp._fts5_probe USING fts5(x);")
        conn.execute("DROP TABLE temp._fts5_probe;")
    except sqlite3.Error as exc:
        raise RuntimeError(
            f"SQLite {sqlite3.sqlite_version} 未启用 FTS5 扩展，无法启动: {exc}"
        ) from exc

    return {
        "sqlite_version": sqlite3.sqlite_version,
        "strict": True,
        "fts5": True,
    }


@contextmanager
def open_sqlite_connection(db_path: Path) -> Iterator[sqlite3.Connection]:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    # 使用 isolation_level=None 手动控制 BEGIN IMMEDIATE 短事务
    conn = sqlite3.connect(db_path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    try:
        configure_sqlite_connection(conn)
        yield conn
    finally:
        conn.close()


@contextmanager
def immediate_transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE;")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK;")
        raise
    else:
        conn.execute("COMMIT;")


def create_sqlmodel_engine(db_path: Path) -> Engine:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    engine = create_engine(
        f"sqlite:///{db_path}",
        connect_args={"check_same_thread": False},
    )

    @event.listens_for(engine, "connect")
    def _on_connect(dbapi_conn: object, _connection_record: object) -> None:
        if isinstance(dbapi_conn, sqlite3.Connection):
            configure_sqlite_connection(dbapi_conn)

    return engine


def init_database(db_path: Path) -> dict[str, object]:
    schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")
    with open_sqlite_connection(db_path) as conn:
        capabilities = check_sqlite_capabilities(conn)
        conn.executescript(schema_sql)
        configure_sqlite_connection(conn)
        journal_mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        if str(journal_mode).lower() != "wal":
            raise RuntimeError(f"SQLite journal_mode 必须为 wal，当前为: {journal_mode}")
    return {
        **capabilities,
        "journal_mode": str(journal_mode).lower(),
        "db_path": str(db_path),
    }
