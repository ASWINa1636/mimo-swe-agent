"""Persistent, atomic OpenRouter request reservations shared with prior smoke tests."""
import sqlite3
import time
from contextlib import closing
from pathlib import Path


class Quota:
    def __init__(self, path, daily=50, rpm=20):
        if not 1 <= daily <= 50 or not 1 <= rpm <= 20:
            raise ValueError('Free-tier limits: daily 1..50, rpm 1..20')
        self.path, self.daily, self.rpm = Path(path), daily, rpm
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.execute('CREATE TABLE IF NOT EXISTS calls (ts REAL NOT NULL)')
            db.execute('CREATE INDEX IF NOT EXISTS calls_ts ON calls(ts)')

    def reserve(self, now=None):
        now = time.time() if now is None else now
        with closing(sqlite3.connect(self.path, timeout=3)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM calls WHERE ts <= ?', (now - 86400,))
            if db.execute('SELECT COUNT(*) FROM calls').fetchone()[0] >= self.daily:
                return 'daily_cap'
            if db.execute('SELECT COUNT(*) FROM calls WHERE ts > ?', (now - 60,)).fetchone()[0] >= self.rpm:
                return 'minute_cap'
            db.execute('INSERT INTO calls VALUES (?)', (now,))
            return None

    def used(self, now=None):
        now = time.time() if now is None else now
        with closing(sqlite3.connect(self.path, timeout=3)) as db:
            return db.execute('SELECT COUNT(*) FROM calls WHERE ts > ?', (now - 86400,)).fetchone()[0]
