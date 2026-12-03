"""
server/database.py
Quản lý cơ sở dữ liệu SQLite (database/caro.db) theo mô hình thread-safe:
- Lưu trữ tài khoản người chơi (mật khẩu băm bằng hashlib.pbkdf2_hmac + muối 16 byte).
- Lưu trữ điểm xếp hạng, số trận thắng/thua/hòa và lịch sử trận đấu.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from shared.constants import INITIAL_SCORE, SCORE_DRAW, SCORE_LOSS, SCORE_WIN

DEFAULT_DB_PATH = Path(__file__).resolve().parent.parent / "database" / "caro.db"
PBKDF2_ITERATIONS = 100_000


def hash_password(password: str) -> str:
    """Băm mật khẩu bằng PBKDF2-HMAC-SHA256 kèm muối ngẫu nhiên 16 byte."""
    salt = os.urandom(16)
    digest = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Kiểm tra mật khẩu nhập vào có khớp với chuỗi salt$hash lưu trong DB không."""
    try:
        salt_hex, digest_hex = stored_hash.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False

    actual = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        salt,
        PBKDF2_ITERATIONS,
    )
    return hmac.compare_digest(actual, expected)


class Database:
    """Lớp truy xuất SQLite an toàn đa luồng cho Caro Online."""

    def __init__(self, db_path: str | Path = DEFAULT_DB_PATH) -> None:
        self.db_path = Path(db_path)
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)

        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            cur = self._conn.cursor()
            cur.execute("PRAGMA journal_mode=WAL;")
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS users (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    username TEXT UNIQUE NOT NULL,
                    password_hash TEXT NOT NULL,
                    score INTEGER NOT NULL DEFAULT 1000,
                    wins INTEGER NOT NULL DEFAULT 0,
                    losses INTEGER NOT NULL DEFAULT 0,
                    draws INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL
                )
                """
            )
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS matches (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    player_x TEXT NOT NULL,
                    player_o TEXT NOT NULL,
                    winner TEXT NOT NULL,
                    end_reason TEXT NOT NULL,
                    moves_count INTEGER NOT NULL DEFAULT 0,
                    played_at TEXT NOT NULL
                )
                """
            )
            self._conn.commit()

    def create_user(self, username: str, password: str) -> tuple[bool, str]:
        """Tạo tài khoản mới. Trả về (thành_công, thông_báo)."""
        now_iso = datetime.now(timezone.utc).isoformat()
        pw_hash = hash_password(password)
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO users (username, password_hash, score, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (username, pw_hash, INITIAL_SCORE, now_iso),
                )
                self._conn.commit()
                return True, "Đăng ký tài khoản thành công."
            except sqlite3.IntegrityError:
                return False, "Tên tài khoản đã tồn tại."

    def authenticate_user(self, username: str, password: str) -> dict[str, Any] | None:
        """Xác thực đăng nhập. Trả về thông tin người dùng nếu đúng, ngược lại None."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT id, username, password_hash, score, wins, losses, draws, created_at
                FROM users
                WHERE username = ?
                """,
                (username,),
            ).fetchone()

        if row is None:
            return None
        if not verify_password(password, row["password_hash"]):
            return None

        return {
            "id": row["id"],
            "username": row["username"],
            "score": row["score"],
            "wins": row["wins"],
            "losses": row["losses"],
            "draws": row["draws"],
        }

    def get_user_stats(self, username: str) -> dict[str, Any] | None:
        """Lấy thông tin điểm và thành tích của một người chơi."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT username, score, wins, losses, draws
                FROM users
                WHERE username = ?
                """,
                (username,),
            ).fetchone()
        if row is None:
            return None
        return dict(row)

    def get_leaderboard(self, limit: int = 50) -> list[dict[str, Any]]:
        """Lấy bảng xếp hạng sắp xếp theo điểm giảm dần."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT username, score, wins, losses, draws
                FROM users
                ORDER BY score DESC, wins DESC, username ASC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def record_match_and_update_scores(
        self,
        player_x: str,
        player_o: str,
        winner_symbol: str,
        winner_name: str,
        end_reason: str,
        moves_count: int,
    ) -> dict[str, dict[str, Any]]:
        """Lưu lịch sử trận đấu và cập nhật điểm/thành tích cho cả hai người chơi trong một giao dịch."""
        now_iso = datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO matches (player_x, player_o, winner, end_reason, moves_count, played_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (player_x, player_o, winner_name, end_reason, moves_count, now_iso),
            )

            if winner_symbol == "DRAW":
                for uname in (player_x, player_o):
                    self._conn.execute(
                        """
                        UPDATE users
                        SET draws = draws + 1,
                            score = MAX(0, score + ?)
                        WHERE username = ?
                        """,
                        (SCORE_DRAW, uname),
                    )
            else:
                loser_name = player_o if winner_name == player_x else player_x
                self._conn.execute(
                    """
                    UPDATE users
                    SET wins = wins + 1,
                        score = MAX(0, score + ?)
                    WHERE username = ?
                    """,
                    (SCORE_WIN, winner_name),
                )
                self._conn.execute(
                    """
                    UPDATE users
                    SET losses = losses + 1,
                        score = MAX(0, score + ?)
                    WHERE username = ?
                    """,
                    (SCORE_LOSS, loser_name),
                )

            self._conn.commit()

            updated: dict[str, dict[str, Any]] = {}
            for uname in (player_x, player_o):
                stats = self.get_user_stats(uname)
                if stats is not None:
                    updated[uname] = stats
            return updated

    def get_recent_matches(self, limit: int = 20) -> list[dict[str, Any]]:
        """Lấy danh sách các trận đấu gần nhất."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, player_x, player_o, winner, end_reason, moves_count, played_at
                FROM matches
                ORDER BY id DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
        return [dict(r) for r in rows]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
