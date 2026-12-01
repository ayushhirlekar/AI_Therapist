"""SQLite connection, schema and migrations.

Every connection enables foreign-key enforcement (off by default in SQLite)
and WAL journalling, so concurrent readers don't collide with the writer.
"""

import os
import sys
import sqlite3
from contextlib import contextmanager

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import console_utf8  # noqa: E402,F401  (configures stdout encoding on import)

DATABASE_PATH = os.path.join(os.path.dirname(__file__), '..', 'data', 'mental_health.db')
SCHEMA_PATH = os.path.join(os.path.dirname(__file__), 'schema.sql')


def get_db_connection():
    os.makedirs(os.path.dirname(DATABASE_PATH), exist_ok=True)
    conn = sqlite3.connect(DATABASE_PATH, timeout=10)
    conn.row_factory = sqlite3.Row
    # SQLite ships with FK enforcement OFF; without this, orphaned turns
    # are silently accepted.
    conn.execute('PRAGMA foreign_keys = ON')
    # WAL lets readers run while a write is in flight.
    conn.execute('PRAGMA journal_mode = WAL')
    return conn


@contextmanager
def _db():
    """Connection that always commits on success and always closes."""
    conn = get_db_connection()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_database():
    """Create tables if absent and apply column migrations.

    Safe to call on every startup. `CREATE TABLE IF NOT EXISTS` cannot add a
    column to a table that already exists, so new columns are applied
    separately below.
    """
    os.makedirs(os.path.dirname(DATABASE_PATH), exist_ok=True)
    with _db() as conn:
        with open(SCHEMA_PATH, 'r', encoding='utf-8') as f:
            conn.executescript(f.read())
        _migrate(conn)
    print('✅ Database ready', flush=True)


# Columns added after the first release, as (table, column, definition).
_MIGRATIONS = [
    ('sessions', 'emotion_summary', 'TEXT NULL'),
]


def _migrate(conn):
    for table, column, definition in _MIGRATIONS:
        existing = {
            row['name']
            for row in conn.execute(f'PRAGMA table_info({table})').fetchall()
        }
        if column not in existing:
            conn.execute(f'ALTER TABLE {table} ADD COLUMN {column} {definition}')
            print(f'   ↳ migrated: added {table}.{column}', flush=True)


# ---------------------------------------------------------------------------
# Queries live in store.py (SqliteStore), which is also where the Supabase
# backend lives. This module is only the connection, the schema and
# migrations, so both the app and the migration script share one definition.
# ---------------------------------------------------------------------------
