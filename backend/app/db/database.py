"""Thread-safe SQLite WAL database manager, migration runner, and FastAPI dependency."""

from __future__ import annotations

import json
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from pathlib import Path
from typing import TYPE_CHECKING, Any

from fastapi import Request

from app.core.time_utils import now_iso

if TYPE_CHECKING:
    from app.core.config import Settings

SCHEMA_PATH = Path(__file__).with_name("schema.sql")

MigrationFn = Callable[[sqlite3.Connection], None]
MIGRATIONS: list[tuple[int, str, MigrationFn]] = []


class Database:
    """Thread-safe SQLite WAL connection manager & schema/seed runner."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path: str = str(db_path)
        self.is_memory: bool = self.db_path == ":memory:"
        self.is_uri: bool = self.db_path.startswith("file:")
        self._memory_conn: sqlite3.Connection | None = None
        self._memory_lock = threading.RLock()
        self._local = threading.local()

        if not self.is_memory and not self.is_uri:
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

    def _open_connection(self) -> sqlite3.Connection:
        conn = sqlite3.connect(
            self.db_path,
            timeout=5.0,
            check_same_thread=False,
            isolation_level=None,
            uri=self.is_uri,
        )
        try:
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA busy_timeout = 5000;")
            conn.execute("PRAGMA synchronous = NORMAL;")
        except BaseException:
            conn.close()
            raise
        return conn

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Yield a configured SQLite connection (reusing any active per-thread transaction)."""
        if self.is_memory:
            with self._memory_lock:
                if self._memory_conn is None:
                    self._memory_conn = self._open_connection()
                yield self._memory_conn
            return

        active_conn: sqlite3.Connection | None = getattr(self._local, "tx_conn", None)
        if active_conn is not None:
            yield active_conn
            return

        conn = self._open_connection()
        try:
            yield conn
        finally:
            conn.close()

    def _run_transaction_on_conn(
        self,
        conn: sqlite3.Connection,
    ) -> Iterator[sqlite3.Connection]:
        if conn.in_transaction:
            sp_num = getattr(self._local, "sp_counter", 0) + 1
            self._local.sp_counter = sp_num
            sp_name = f"sp_{sp_num}"
            conn.execute(f"SAVEPOINT {sp_name}")
            try:
                yield conn
            except BaseException:
                if conn.in_transaction:
                    conn.execute(f"ROLLBACK TO SAVEPOINT {sp_name}")
                    conn.execute(f"RELEASE SAVEPOINT {sp_name}")
                raise
            else:
                if conn.in_transaction:
                    conn.execute(f"RELEASE SAVEPOINT {sp_name}")
            return

        conn.execute("BEGIN IMMEDIATE")
        try:
            yield conn
        except BaseException:
            if conn.in_transaction:
                conn.execute("ROLLBACK")
            raise
        else:
            if conn.in_transaction:
                conn.execute("COMMIT")

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        """Yield a connection inside an atomic BEGIN IMMEDIATE transaction (or SAVEPOINT if nested)."""
        if self.is_memory:
            with self.connection() as conn:
                yield from self._run_transaction_on_conn(conn)
            return

        active_conn: sqlite3.Connection | None = getattr(self._local, "tx_conn", None)
        if active_conn is not None:
            yield from self._run_transaction_on_conn(active_conn)
            return

        conn = self._open_connection()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._local.tx_conn = conn
            try:
                yield conn
            except BaseException:
                if conn.in_transaction:
                    conn.execute("ROLLBACK")
                raise
            else:
                if conn.in_transaction:
                    conn.execute("COMMIT")
        finally:
            if getattr(self._local, "tx_conn", None) is conn:
                self._local.tx_conn = None
            conn.close()

    def initialize(
        self,
        *,
        run_seed: bool = True,
        settings: Settings | None = None,
        seed_overrides: Mapping[str, Any] | None = None,
    ) -> None:
        """Enable WAL, apply schema.sql & pending migrations idempotently, and seed defaults."""
        schema_sql = SCHEMA_PATH.read_text(encoding="utf-8")

        with self.connection() as conn:
            if not self.is_memory:
                conn.execute("PRAGMA journal_mode = WAL;")

            conn.executescript(schema_sql)
            # Re-assert per-connection pragmas after executescript.
            conn.execute("PRAGMA foreign_keys = ON;")
            conn.execute("PRAGMA busy_timeout = 5000;")

            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version    INTEGER PRIMARY KEY,
                    name       TEXT    NOT NULL,
                    applied_at TEXT    NOT NULL
                );
                """
            )
            applied = {
                row["version"]
                for row in conn.execute("SELECT version FROM schema_migrations").fetchall()
            }
            if 1 not in applied:
                conn.execute(
                    "INSERT OR IGNORE INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                    (1, "001_initial_schema", now_iso()),
                )

            for version, name, migrate_fn in sorted(MIGRATIONS, key=lambda m: m[0]):
                if version not in applied:
                    conn.execute("BEGIN IMMEDIATE")
                    try:
                        migrate_fn(conn)
                        conn.execute(
                            "INSERT INTO schema_migrations (version, name, applied_at) VALUES (?, ?, ?)",
                            (version, name, now_iso()),
                        )
                        conn.execute("COMMIT")
                    except BaseException:
                        if conn.in_transaction:
                            conn.execute("ROLLBACK")
                        raise

        if run_seed:
            from app.db.seed import seed_defaults

            seed_defaults(self, settings=settings, overrides=seed_overrides)

    def check_health(self) -> bool:
        """Return True if SQLite responds cleanly to SELECT 1."""
        try:
            with self.connection() as conn:
                row = conn.execute("SELECT 1 AS ok").fetchone()
                return bool(row and row["ok"] == 1)
        except (sqlite3.Error, OSError):
            return False

    def close(self) -> None:
        """Close pinned :memory: connection if any."""
        with self._memory_lock:
            if self._memory_conn is not None:
                self._memory_conn.close()
                self._memory_conn = None

    def fetch_one(
        self,
        sql: str,
        params: Sequence[Any] | Mapping[str, Any] = (),
    ) -> sqlite3.Row | None:
        with self.connection() as conn:
            return conn.execute(sql, params).fetchone()

    def fetch_all(
        self,
        sql: str,
        params: Sequence[Any] | Mapping[str, Any] = (),
    ) -> list[sqlite3.Row]:
        with self.connection() as conn:
            return conn.execute(sql, params).fetchall()

    def get_setting(self, key: str, default: Any = None) -> Any:
        row = self.fetch_one("SELECT value_json FROM app_settings WHERE key = ?", (key,))
        if row is None:
            return default
        return json.loads(row["value_json"])

    def set_setting(
        self,
        key: str,
        value: Any,
        *,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        payload = json.dumps(value, ensure_ascii=False)
        timestamp = now_iso()
        sql = """
            INSERT INTO app_settings (key, value_json, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(key) DO UPDATE SET
                value_json = excluded.value_json,
                updated_at = excluded.updated_at
        """
        if conn is not None:
            conn.execute(sql, (key, payload, timestamp))
            return
        with self.transaction() as tx:
            tx.execute(sql, (key, payload, timestamp))

    def get_all_settings(self) -> dict[str, Any]:
        rows = self.fetch_all("SELECT key, value_json FROM app_settings")
        return {row["key"]: json.loads(row["value_json"]) for row in rows}


def get_db(request: Request) -> Database:
    """FastAPI dependency returning the app-scoped Database bound to app.state.db."""
    db: Database | None = getattr(request.app.state, "db", None)
    if db is None:
        raise RuntimeError("Database is not initialized on app.state.db")
    return db
