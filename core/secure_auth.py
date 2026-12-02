"""
Secure authentication module for QuizForge.
- Master password for recovery
- Recovery codes (one-time)
- Admin password stored in SQLite (not config.json)
- PBKDF2-SHA256 hashing
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_ITERATIONS = 200_000
_SALT_LEN = 16
_RECOVERY_COUNT = 8


def _hash_password(password: str, salt: bytes) -> str:
    """PBKDF2-SHA256 hash."""
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, _ITERATIONS)
    return salt.hex() + ":" + dk.hex()


def _verify_hash(password: str, stored: str) -> bool:
    """Verify password against stored hash."""
    if not stored or ":" not in stored:
        return False
    salt_hex, _ = stored.split(":", 1)
    try:
        salt = bytes.fromhex(salt_hex)
    except ValueError:
        return False
    expected = _hash_password(password, salt)
    return hmac.compare_digest(expected, stored)


def _hash_code(code: str) -> str:
    """SHA256 hash for recovery codes."""
    return hashlib.sha256(code.encode()).hexdigest()


class SecureAuth:
    """Secure authentication manager."""

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self._init_db()

    def _conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        """Initialize auth tables."""
        with self._conn() as conn:
            conn.executescript("""
                CREATE TABLE IF NOT EXISTS admin_auth (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    password_hash TEXT NOT NULL,
                    master_hash TEXT NOT NULL,
                    created_at TEXT,
                    updated_at TEXT
                );
                CREATE TABLE IF NOT EXISTS recovery_codes (
                    id INTEGER PRIMARY KEY,
                    code_hash TEXT NOT NULL UNIQUE,
                    used INTEGER DEFAULT 0,
                    created_at TEXT
                );
                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT,
                    updated_at TEXT
                );
            """)

    def is_initialized(self) -> bool:
        """Check if admin account exists."""
        with self._conn() as conn:
            row = conn.execute("SELECT id FROM admin_auth WHERE id = 1").fetchone()
            return row is not None

    def initialize(self, password: str, master_password: str) -> list[str]:
        """
        First-time setup. Returns recovery codes (show once).
        """
        if self.is_initialized():
            raise ValueError("Admin already initialized")

        now = datetime.now(timezone.utc).isoformat()
        pwd_hash = _hash_password(password, secrets.token_bytes(_SALT_LEN))
        master_hash = _hash_password(master_password, secrets.token_bytes(_SALT_LEN))

        # Generate recovery codes
        codes = [secrets.token_hex(4).upper() for _ in range(_RECOVERY_COUNT)]

        with self._conn() as conn:
            conn.execute(
                "INSERT INTO admin_auth (id, password_hash, master_hash, created_at, updated_at) VALUES (1, ?, ?, ?, ?)",
                (pwd_hash, master_hash, now, now),
            )
            for code in codes:
                conn.execute(
                    "INSERT INTO recovery_codes (code_hash, created_at) VALUES (?, ?)",
                    (_hash_code(code), now),
                )

        logger.info("Admin initialized with recovery codes")
        return codes

    def verify_password(self, password: str) -> bool:
        """Verify admin password."""
        with self._conn() as conn:
            row = conn.execute("SELECT password_hash FROM admin_auth WHERE id = 1").fetchone()
            if not row:
                return False
            return _verify_hash(password, row["password_hash"])

    def verify_master(self, master_password: str) -> bool:
        """Verify master password."""
        with self._conn() as conn:
            row = conn.execute("SELECT master_hash FROM admin_auth WHERE id = 1").fetchone()
            if not row:
                return False
            return _verify_hash(master_password, row["master_hash"])

    def use_recovery_code(self, code: str) -> bool:
        """Use a recovery code (one-time). Returns True if valid."""
        code_hash = _hash_code(code.strip().upper())
        with self._conn() as conn:
            row = conn.execute(
                "SELECT id FROM recovery_codes WHERE code_hash = ? AND used = 0",
                (code_hash,),
            ).fetchone()
            if not row:
                return False
            conn.execute("UPDATE recovery_codes SET used = 1 WHERE id = ?", (row["id"],))
            return True

    def reset_password(self, new_password: str) -> None:
        """Reset admin password (after master/recovery verification)."""
        now = datetime.now(timezone.utc).isoformat()
        pwd_hash = _hash_password(new_password, secrets.token_bytes(_SALT_LEN))
        with self._conn() as conn:
            conn.execute(
                "UPDATE admin_auth SET password_hash = ?, updated_at = ? WHERE id = 1",
                (pwd_hash, now),
            )
        logger.info("Admin password reset")

    def get_setting(self, key: str, default: str = "") -> str:
        """Get setting from DB."""
        with self._conn() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_setting(self, key: str, value: str) -> None:
        """Set setting in DB."""
        now = datetime.now(timezone.utc).isoformat()
        with self._conn() as conn:
            conn.execute(
                "INSERT OR REPLACE INTO settings (key, value, updated_at) VALUES (?, ?, ?)",
                (key, value, now),
            )
