"""
server/ranking_manager.py
Quản lý tính điểm, cập nhật bảng xếp hạng và lịch sử trận đấu.
"""

from __future__ import annotations

from typing import Any

from server.database import Database
from server.game_manager import GameSession


class RankingManager:
    """Điều phối cập nhật điểm số và truy vấn bảng xếp hạng từ SQLite."""

    def __init__(self, db: Database) -> None:
        self.db = db

    def record_game_result(self, session: GameSession) -> dict[str, dict[str, Any]]:
        """Lưu kết quả ván đấu (đảm bảo chỉ ghi đúng một lần cho mỗi ván)."""
        if getattr(session, "result_recorded", False):
            return {}
        setattr(session, "result_recorded", True)

        winner_symbol = session.board.winner or "DRAW"
        winner_name = session.winner_name or "DRAW"
        end_reason = session.end_reason or "UNKNOWN"
        moves_count = len(session.board.moves)

        return self.db.record_match_and_update_scores(
            player_x=session.player_x,
            player_o=session.player_o,
            winner_symbol=winner_symbol,
            winner_name=winner_name,
            end_reason=end_reason,
            moves_count=moves_count,
        )

    def get_ranking_data(self, limit: int = 50) -> dict[str, Any]:
        return {
            "leaderboard": self.db.get_leaderboard(limit=limit),
            "recent_matches": self.db.get_recent_matches(limit=20),
        }
