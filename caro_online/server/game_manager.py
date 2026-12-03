"""
server/game_manager.py
Quản lý logic bàn cờ Caro 15x15 (Server-authoritative):
- Kiểm tra lượt đi, ô trống, thắng (5 quân liên tiếp theo 4 hướng) và hòa.
- Đồng hồ mỗi lượt (mặc định 30 giây, hết giờ xử thua).
- Giữ ván 60 giây khi người chơi mất kết nối đột ngột để cho phép vào lại.
- Hỗ trợ xin hòa, đầu hàng, chơi lại (rematch) và đồng bộ trạng thái cho người xem.
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Any

from shared.constants import (
    BOARD_SIZE,
    RECONNECT_GRACE_SECONDS,
    TURN_TIMEOUT_SECONDS,
    WIN_LENGTH,
)


class GameError(Exception):
    """Lỗi nghiệp vụ khi thao tác trên bàn cờ."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class CaroBoard:
    """Lớp logic bàn cờ Caro 15x15 thuần (không phụ thuộc socket)."""

    def __init__(self, size: int = BOARD_SIZE, win_length: int = WIN_LENGTH) -> None:
        self.size = size
        self.win_length = win_length
        self.grid: list[list[str | None]] = [[None] * size for _ in range(size)]
        self.current_turn: str = "X"
        self.moves: list[dict[str, Any]] = []
        self.finished: bool = False
        self.winner: str | None = None  # "X" | "O" | "DRAW" | None
        self.winning_cells: list[tuple[int, int]] = []

    def place_move(self, row: int, col: int, symbol: str, player: str) -> dict[str, Any]:
        """Đặt một quân cờ và kiểm tra kết quả. Trả về thông tin nước đi."""
        if self.finished:
            raise GameError("ERR_INVALID_STATE", "Ván đấu đã kết thúc.")
        if symbol not in ("X", "O"):
            raise GameError("ERR_FORBIDDEN", "Bạn không phải người chơi trong bàn này.")
        if symbol != self.current_turn:
            raise GameError("ERR_NOT_YOUR_TURN", "Chưa đến lượt của bạn.")
        if not (0 <= row < self.size and 0 <= col < self.size):
            raise GameError("ERR_INVALID_MOVE", "Tọa độ nước đi nằm ngoài bàn cờ.")
        if self.grid[row][col] is not None:
            raise GameError("ERR_INVALID_MOVE", "Ô này đã có quân cờ.")

        self.grid[row][col] = symbol
        move_info = {
            "row": row,
            "col": col,
            "symbol": symbol,
            "player": player,
            "move_number": len(self.moves) + 1,
        }
        self.moves.append(move_info)

        win_line = self._check_win(row, col, symbol)
        if win_line:
            self.finished = True
            self.winner = symbol
            self.winning_cells = win_line
        elif len(self.moves) >= self.size * self.size:
            self.finished = True
            self.winner = "DRAW"
        else:
            self.current_turn = "O" if symbol == "X" else "X"

        return move_info

    def _check_win(self, row: int, col: int, symbol: str) -> list[tuple[int, int]]:
        """Kiểm tra xem nước đi tại (row, col) có tạo thành 5 quân liên tiếp không."""
        directions = [(0, 1), (1, 0), (1, 1), (1, -1)]
        for dr, dc in directions:
            line = [(row, col)]
            # Đi về phía dương
            r, c = row + dr, col + dc
            while 0 <= r < self.size and 0 <= c < self.size and self.grid[r][c] == symbol:
                line.append((r, c))
                r += dr
                c += dc
            # Đi về phía âm
            r, c = row - dr, col - dc
            while 0 <= r < self.size and 0 <= c < self.size and self.grid[r][c] == symbol:
                line.insert(0, (r, c))
                r -= dr
                c -= dc

            if len(line) >= self.win_length:
                return line
        return []


@dataclass
class GameSession:
    """Trạng thái một ván đấu Caro gắn với một phòng."""

    room_id: str
    player_x: str
    player_o: str
    turn_timeout: float = TURN_TIMEOUT_SECONDS
    board: CaroBoard = field(default_factory=CaroBoard)
    turn_deadline: float = field(default_factory=lambda: time.monotonic() + TURN_TIMEOUT_SECONDS)
    end_reason: str | None = None
    winner_name: str | None = None
    draw_offer_from: str | None = None
    rematch_votes: set[str] = field(default_factory=set)
    disconnected_deadlines: dict[str, float] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.turn_deadline = time.monotonic() + self.turn_timeout

    def symbol_of(self, username: str) -> str | None:
        if username == self.player_x:
            return "X"
        if username == self.player_o:
            return "O"
        return None

    def opponent_of(self, username: str) -> str | None:
        if username == self.player_x:
            return self.player_o
        if username == self.player_o:
            return self.player_x
        return None

    def name_for_symbol(self, symbol: str) -> str | None:
        if symbol == "X":
            return self.player_x
        if symbol == "O":
            return self.player_o
        return None

    @property
    def turn_remaining(self) -> float:
        if self.board.finished:
            return 0.0
        return max(0.0, round(self.turn_deadline - time.monotonic(), 1))

    def to_state_dict(self) -> dict[str, Any]:
        return {
            "room_id": self.room_id,
            "size": self.board.size,
            "player_x": self.player_x,
            "player_o": self.player_o,
            "current_turn": self.board.current_turn,
            "turn_remaining": self.turn_remaining,
            "turn_timeout": self.turn_timeout,
            "moves": list(self.board.moves),
            "finished": self.board.finished,
            "winner": self.board.winner,
            "winner_name": self.winner_name,
            "end_reason": self.end_reason,
            "winning_cells": [list(cell) for cell in self.board.winning_cells],
            "disconnected_players": list(self.disconnected_deadlines.keys()),
        }


class GameManager:
    """Quản lý toàn bộ các ván Caro đang diễn ra trên Server."""

    def __init__(
        self,
        default_turn_timeout: float = TURN_TIMEOUT_SECONDS,
        default_reconnect_grace: float = RECONNECT_GRACE_SECONDS,
    ) -> None:
        self._lock = threading.RLock()
        self._sessions: dict[str, GameSession] = {}
        self.default_turn_timeout = default_turn_timeout
        self.default_reconnect_grace = default_reconnect_grace

    def start_game(
        self,
        room_id: str,
        player_x: str,
        player_o: str,
        turn_timeout: float | None = None,
    ) -> GameSession:
        with self._lock:
            timeout = turn_timeout if turn_timeout is not None else self.default_turn_timeout
            session = GameSession(
                room_id=room_id,
                player_x=player_x,
                player_o=player_o,
                turn_timeout=timeout,
            )
            self._sessions[room_id] = session
            return session

    def get_session(self, room_id: str) -> GameSession | None:
        with self._lock:
            return self._sessions.get(room_id)

    def remove_session(self, room_id: str) -> None:
        with self._lock:
            self._sessions.pop(room_id, None)

    def make_move(
        self, room_id: str, username: str, row: int, col: int
    ) -> tuple[GameSession, dict[str, Any]]:
        with self._lock:
            session = self._sessions.get(room_id)
            if session is None:
                raise GameError("ERR_ROOM_NOT_FOUND", "Không tìm thấy ván đấu.")

            symbol = session.symbol_of(username)
            if symbol is None:
                raise GameError(
                    "ERR_FORBIDDEN",
                    "Người xem không được phép đánh quân trên bàn cờ.",
                )

            move_info = session.board.place_move(row, col, symbol, username)
            session.draw_offer_from = None

            if session.board.finished:
                if session.board.winner == "DRAW":
                    session.end_reason = "BOARD_FULL"
                    session.winner_name = "DRAW"
                else:
                    session.end_reason = "FIVE_IN_ROW"
                    session.winner_name = session.name_for_symbol(session.board.winner or "")
            else:
                session.turn_deadline = time.monotonic() + session.turn_timeout

            return session, move_info

    def resign(self, room_id: str, username: str) -> GameSession:
        with self._lock:
            session = self._sessions.get(room_id)
            if session is None:
                raise GameError("ERR_ROOM_NOT_FOUND", "Không tìm thấy ván đấu.")
            symbol = session.symbol_of(username)
            if symbol is None:
                raise GameError("ERR_FORBIDDEN", "Chỉ người chơi mới có thể đầu hàng.")
            if session.board.finished:
                raise GameError("ERR_INVALID_STATE", "Ván đấu đã kết thúc.")

            winner_symbol = "O" if symbol == "X" else "X"
            session.board.finished = True
            session.board.winner = winner_symbol
            session.winner_name = session.name_for_symbol(winner_symbol)
            session.end_reason = "RESIGN"
            return session

    def offer_draw(self, room_id: str, username: str) -> tuple[GameSession, str]:
        with self._lock:
            session = self._sessions.get(room_id)
            if session is None:
                raise GameError("ERR_ROOM_NOT_FOUND", "Không tìm thấy ván đấu.")
            if session.symbol_of(username) is None:
                raise GameError("ERR_FORBIDDEN", "Chỉ người chơi mới có thể xin hòa.")
            if session.board.finished:
                raise GameError("ERR_INVALID_STATE", "Ván đấu đã kết thúc.")
            if session.draw_offer_from == username:
                raise GameError("ERR_INVALID_STATE", "Bạn đã gửi lời đề nghị hòa rồi.")

            session.draw_offer_from = username
            opponent = session.opponent_of(username)
            assert opponent is not None
            return session, opponent

    def respond_draw(
        self, room_id: str, username: str, accept: bool
    ) -> tuple[GameSession, str | None]:
        with self._lock:
            session = self._sessions.get(room_id)
            if session is None:
                raise GameError("ERR_ROOM_NOT_FOUND", "Không tìm thấy ván đấu.")
            if session.symbol_of(username) is None:
                raise GameError("ERR_FORBIDDEN", "Chỉ người chơi mới có thể phản hồi xin hòa.")
            if session.board.finished:
                raise GameError("ERR_INVALID_STATE", "Ván đấu đã kết thúc.")
            if session.draw_offer_from is None or session.draw_offer_from == username:
                raise GameError("ERR_INVALID_STATE", "Không có lời đề nghị hòa hợp lệ.")

            offerer = session.draw_offer_from
            session.draw_offer_from = None
            if accept:
                session.board.finished = True
                session.board.winner = "DRAW"
                session.winner_name = "DRAW"
                session.end_reason = "DRAW_AGREED"
            return session, offerer

    def request_rematch(
        self, room_id: str, username: str
    ) -> tuple[bool, GameSession]:
        """Ghi nhận yêu cầu chơi lại. Trả về (cả_2_đồng_ý, session)."""
        with self._lock:
            session = self._sessions.get(room_id)
            if session is None:
                raise GameError("ERR_ROOM_NOT_FOUND", "Không tìm thấy ván đấu.")
            if session.symbol_of(username) is None:
                raise GameError("ERR_FORBIDDEN", "Chỉ người chơi mới có thể yêu cầu chơi lại.")
            if not session.board.finished:
                raise GameError("ERR_INVALID_STATE", "Ván đấu chưa kết thúc.")

            session.rematch_votes.add(username)
            if {session.player_x, session.player_o}.issubset(session.rematch_votes):
                # Đổi lượt X/O để công bằng ở ván mới
                new_session = self.start_game(
                    room_id=room_id,
                    player_x=session.player_o,
                    player_o=session.player_x,
                    turn_timeout=session.turn_timeout,
                )
                return True, new_session
            return False, session

    def mark_disconnected(
        self, room_id: str, username: str, grace_seconds: float | None = None
    ) -> GameSession | None:
        with self._lock:
            session = self._sessions.get(room_id)
            if session is None or session.board.finished:
                return None
            if session.symbol_of(username) is None:
                return None
            grace = grace_seconds if grace_seconds is not None else self.default_reconnect_grace
            session.disconnected_deadlines[username] = time.monotonic() + grace
            return session

    def mark_reconnected(self, username: str) -> tuple[str, GameSession] | None:
        with self._lock:
            now = time.monotonic()
            for room_id, session in self._sessions.items():
                if session.board.finished:
                    continue
                deadline = session.disconnected_deadlines.get(username)
                if deadline is not None and now <= deadline:
                    del session.disconnected_deadlines[username]
                    return room_id, session
            return None

    def check_timeouts(self) -> list[tuple[GameSession, list[str]]]:
        """
        Quét định kỳ các ván quá hạn lượt (30s) hoặc quá hạn rớt mạng (60s).
        Trả về danh sách (session_vừa_kết_thúc, danh_sách_người_mất_kết_nối_quá_hạn).
        """
        now = time.monotonic()
        ended: list[tuple[GameSession, list[str]]] = []
        with self._lock:
            for session in self._sessions.values():
                if session.board.finished:
                    continue

                # 1. Kiểm tra quá hạn rớt mạng (60s)
                expired_users = [
                    u for u, dl in session.disconnected_deadlines.items() if now >= dl
                ]
                if expired_users:
                    loser = expired_users[0]
                    loser_sym = session.symbol_of(loser)
                    winner_sym = "O" if loser_sym == "X" else "X"
                    session.board.finished = True
                    session.board.winner = winner_sym
                    session.winner_name = session.name_for_symbol(winner_sym)
                    session.end_reason = "DISCONNECT_TIMEOUT"
                    ended.append((session, expired_users))
                    continue

                # 2. Kiểm tra quá hạn lượt (30s)
                if now >= session.turn_deadline:
                    loser_sym = session.board.current_turn
                    winner_sym = "O" if loser_sym == "X" else "X"
                    session.board.finished = True
                    session.board.winner = winner_sym
                    session.winner_name = session.name_for_symbol(winner_sym)
                    session.end_reason = "TURN_TIMEOUT"
                    ended.append((session, []))
        return ended
