"""SQLite. Все запросы короткие и выполняются в потоке цикла asyncio."""

import sqlite3
import time
from pathlib import Path

MIGRATIONS = [
    """
    CREATE TABLE settings(key TEXT PRIMARY KEY, value TEXT NOT NULL);
    CREATE TABLE events(id TEXT PRIMARY KEY, ts REAL NOT NULL);
    CREATE TABLE lots(
        id TEXT PRIMARY KEY, title TEXT NOT NULL, price REAL, description TEXT DEFAULT '',
        service_id TEXT, quantity INTEGER, raise_enabled INTEGER NOT NULL DEFAULT 0,
        interval_min INTEGER, last_raise REAL, next_raise REAL, last_result TEXT);
    CREATE TABLE orders(
        id INTEGER PRIMARY KEY, funpay_id TEXT NOT NULL UNIQUE, chat_id TEXT NOT NULL,
        buyer TEXT NOT NULL, lot_id TEXT NOT NULL, link TEXT DEFAULT '', quantity INTEGER,
        status TEXT NOT NULL, provider_id TEXT, price REAL, cost REAL, error TEXT DEFAULT '',
        created REAL NOT NULL, updated REAL NOT NULL);
    CREATE TABLE order_history(
        id INTEGER PRIMARY KEY, order_id INTEGER NOT NULL, status TEXT NOT NULL,
        note TEXT DEFAULT '', ts REAL NOT NULL);
    CREATE TABLE dialogs(
        id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL UNIQUE, buyer TEXT NOT NULL,
        lot_id TEXT, handed INTEGER NOT NULL DEFAULT 0, reason TEXT DEFAULT '',
        last_reply REAL DEFAULT 0, updated REAL NOT NULL);
    CREATE TABLE messages(
        id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL, direction TEXT NOT NULL,
        author TEXT NOT NULL, text TEXT NOT NULL, ts REAL NOT NULL);
    CREATE TABLE drafts(
        id INTEGER PRIMARY KEY, chat_id TEXT NOT NULL, question TEXT NOT NULL,
        text TEXT NOT NULL, status TEXT NOT NULL DEFAULT 'pending', ts REAL NOT NULL);
    CREATE TABLE kb(id INTEGER PRIMARY KEY, lot_id TEXT, topic TEXT NOT NULL, text TEXT NOT NULL);
    CREATE TABLE ratings(
        id INTEGER PRIMARY KEY, question TEXT NOT NULL, answer TEXT NOT NULL,
        good INTEGER NOT NULL, ts REAL NOT NULL);
    CREATE TABLE logs(
        id INTEGER PRIMARY KEY, level TEXT NOT NULL, source TEXT NOT NULL,
        text TEXT NOT NULL, ts REAL NOT NULL);
    """,
    """
    ALTER TABLE lots ADD COLUMN from_funpay INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE lots ADD COLUMN described_at REAL;
    """,
]

DEFAULT_SETTINGS = {
    # модули
    "emergency_stop": "0",
    "mod_orders": "1",
    "mod_messages": "1",
    "mod_lots": "1",
    "lot_sync": "1",
    # ИИ
    "auto_replies": "1",
    "reply_presale": "1",
    "reply_orders": "1",
    "draft_only": "1",
    "tone": "friendly",
    "length": "short",
    "sales": "low",
    # уведомления
    "n_order": "1",
    "n_message": "1",
    "n_execution": "1",
    "n_provider": "1",
    "n_handover": "1",
    "n_raise": "1",
    "n_connection": "1",
}


class Database:
    def __init__(self, path: Path | str):
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.migrate()

    def migrate(self) -> None:
        version = self.conn.execute("PRAGMA user_version").fetchone()[0]
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            self.conn.executescript(f"BEGIN;{script};PRAGMA user_version={number};COMMIT;")

    def run(self, sql: str, *args) -> sqlite3.Cursor:
        return self.conn.execute(sql, args)

    def all(self, sql: str, *args) -> list[sqlite3.Row]:
        return self.run(sql, *args).fetchall()

    def one(self, sql: str, *args) -> sqlite3.Row | None:
        return self.run(sql, *args).fetchone()

    def get(self, key: str) -> str:
        row = self.one("SELECT value FROM settings WHERE key=?", key)
        return row["value"] if row else DEFAULT_SETTINGS.get(key, "")

    def flag(self, key: str) -> bool:
        return self.get(key) == "1"

    def set(self, key: str, value: str) -> None:
        self.run(
            "INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            key, value,
        )

    def toggle(self, key: str) -> None:
        self.set(key, "0" if self.flag(key) else "1")

    def active(self, module: str) -> bool:
        return not self.flag("emergency_stop") and self.flag(module)

    def claim_event(self, event_id: str) -> bool:
        """True только при первой доставке события."""
        cur = self.run("INSERT OR IGNORE INTO events VALUES(?,?)", event_id, time.time())
        return cur.rowcount == 1

    def log(self, level: str, source: str, text: str) -> None:
        self.run("INSERT INTO logs(level,source,text,ts) VALUES(?,?,?,?)", level, source, text[:500], time.time())
        self.run("DELETE FROM logs WHERE id <= (SELECT MAX(id) FROM logs) - 2000")

    def backup(self, target: Path) -> None:
        target.parent.mkdir(parents=True, exist_ok=True)
        with sqlite3.connect(target) as dst:
            self.conn.backup(dst)
        dst.close()
