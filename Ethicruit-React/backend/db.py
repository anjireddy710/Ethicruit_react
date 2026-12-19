"""Storage layer for Ethicruit: PostgreSQL, MongoDB, or SQLite.

The backend is chosen from the DATABASE_URL setting:

    postgresql://user:password@host:5432/ethicruit   -> PostgreSQL (psycopg 3)
    mongodb+srv://user:password@cluster/ethicruit    -> MongoDB (pymongo)
    (unset)                                          -> SQLite file at DATABASE_PATH

All three expose the same small interface (find_all / insert / update / delete), so the
API code never talks to a driver directly. Records are plain dicts with an integer `id`.
Filtering and aggregation happen in Python, which is fine for a recruiting pipeline of
thousands of rows; add indexes or push queries down if it grows much larger.

The driver for PostgreSQL / MongoDB is imported only when that backend is selected, so a
SQLite-only install does not need psycopg or pymongo.
"""
import os
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path

ROOT = Path(__file__).resolve().parent

# Columns beyond the original Ethicruit schema. Added with ALTER TABLE if missing, so
# databases created by earlier revisions upgrade in place.
CANDIDATE_COLUMNS = {
    "name": "TEXT", "email": "TEXT", "skills": "TEXT", "parsed_resume": "TEXT",
    "created_at": "TEXT", "source": "TEXT", "phone": "TEXT", "location": "TEXT",
    "role": "TEXT", "date_of_joining": "TEXT", "linkedin_url": "TEXT",
}
INTERVIEW_COLUMNS = {
    "candidate_email": "TEXT", "interview_date": "TEXT", "interview_time": "TEXT",
    "candidate_name": "TEXT", "duration_min": "INTEGER", "mode": "TEXT", "location": "TEXT",
    "notes": "TEXT", "email_status": "TEXT", "calendar_event_id": "TEXT",
}
TABLES = {"candidates": CANDIDATE_COLUMNS, "interviews": INTERVIEW_COLUMNS}


class SQLStore:
    """Shared logic for SQL databases. Subclasses provide the connection and placeholder style."""

    backend = "sql"
    placeholder = "?"

    def __init__(self):
        self._init_schema()

    # --- to be implemented by subclasses -------------------------------------------------
    def _connect(self):
        raise NotImplementedError

    def _create_table_sql(self, table):
        raise NotImplementedError

    def _existing_columns(self, conn, table):
        raise NotImplementedError

    # --- shared ---------------------------------------------------------------------------
    @contextmanager
    def _conn(self):
        conn = self._connect()
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self):
        with self._conn() as conn:
            for table, columns in TABLES.items():
                conn.execute(self._create_table_sql(table))
                present = self._existing_columns(conn, table)
                for col, kind in columns.items():
                    if col not in present:
                        conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {kind}")

    def _ph(self, n):
        return ",".join([self.placeholder] * n)

    def find_all(self, table):
        with self._conn() as conn:
            rows = conn.execute(f"SELECT * FROM {table} ORDER BY id").fetchall()
        return [dict(r) for r in rows]

    def insert(self, table, data):
        cols = list(data)
        sql = (f"INSERT INTO {table} ({','.join(cols)}) VALUES ({self._ph(len(cols))}) "
               "RETURNING id")
        with self._conn() as conn:
            row = conn.execute(sql, [data[c] for c in cols]).fetchone()
        return int(row[0] if not isinstance(row, dict) else row["id"])

    def update(self, table, row_id, data):
        if not data:
            return
        cols = list(data)
        sets = ",".join(f"{c}={self.placeholder}" for c in cols)
        sql = f"UPDATE {table} SET {sets} WHERE id={self.placeholder}"
        with self._conn() as conn:
            conn.execute(sql, [data[c] for c in cols] + [row_id])

    def delete(self, table, row_id):
        with self._conn() as conn:
            conn.execute(f"DELETE FROM {table} WHERE id={self.placeholder}", (row_id,))


class SQLiteStore(SQLStore):
    backend = "sqlite"
    placeholder = "?"

    def __init__(self, path):
        self.path = str(path)
        super().__init__()

    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _create_table_sql(self, table):
        return f"CREATE TABLE IF NOT EXISTS {table} (id INTEGER PRIMARY KEY AUTOINCREMENT)"

    def _existing_columns(self, conn, table):
        return {r["name"] for r in conn.execute(f"PRAGMA table_info({table})")}


class PostgresStore(SQLStore):
    backend = "postgresql"
    placeholder = "%s"

    def __init__(self, url):
        import psycopg  # noqa: F401  (fail early with a clear error if missing)
        self.url = url
        super().__init__()

    def _connect(self):
        import psycopg
        from psycopg.rows import dict_row
        return psycopg.connect(self.url, row_factory=dict_row)

    def _create_table_sql(self, table):
        return f"CREATE TABLE IF NOT EXISTS {table} (id SERIAL PRIMARY KEY)"

    def _existing_columns(self, conn, table):
        rows = conn.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s",
            (table,),
        ).fetchall()
        return {r["column_name"] for r in rows}


class MongoStore:
    """MongoDB collections with the same integer `id` field; ids come from a counters collection."""

    backend = "mongodb"

    def __init__(self, url):
        from pymongo import MongoClient
        self.client = MongoClient(url, serverSelectionTimeoutMS=5000)
        self.db = self.client.get_default_database(default="ethicruit")

    def _next_id(self, table):
        from pymongo import ReturnDocument
        doc = self.db.counters.find_one_and_update(
            {"_id": table}, {"$inc": {"seq": 1}}, upsert=True,
            return_document=ReturnDocument.AFTER,
        )
        return int(doc["seq"])

    def find_all(self, table):
        return [d for d in self.db[table].find({}, {"_id": 0}).sort("id", 1)]

    def insert(self, table, data):
        new_id = self._next_id(table)
        self.db[table].insert_one({**data, "id": new_id})
        return new_id

    def update(self, table, row_id, data):
        if data:
            self.db[table].update_one({"id": row_id}, {"$set": data})

    def delete(self, table, row_id):
        self.db[table].delete_one({"id": row_id})


_lock = threading.Lock()
_store = None
_store_key = None


def configured_backend_url():
    """The active connection setting: DATABASE_URL if set, otherwise the SQLite file path."""
    url = os.getenv("DATABASE_URL", "").strip()
    if url:
        return url
    return os.getenv("DATABASE_PATH", str(ROOT / "recruitbot.db"))


def build_store(setting):
    lowered = setting.lower()
    if lowered.startswith(("postgresql://", "postgres://")):
        # psycopg accepts both spellings; normalise for clarity.
        return PostgresStore(setting)
    if lowered.startswith(("mongodb://", "mongodb+srv://")):
        return MongoStore(setting)
    return SQLiteStore(setting)


def get_store():
    """Return the shared store for the current configuration (created once per setting)."""
    global _store, _store_key
    setting = configured_backend_url()
    with _lock:
        if _store is None or _store_key != setting:
            _store = build_store(setting)
            _store_key = setting
        return _store


def backend_name():
    return get_store().backend
