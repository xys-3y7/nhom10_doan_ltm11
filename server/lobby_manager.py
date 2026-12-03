"""
server/lobby_manager.py
Quản lý phòng chờ (Lobby), trạng thái người chơi trực tuyến và ghép cặp (Matchmaking):
- Danh sách người chơi trực tuyến và trạng thái (IDLE, IN_QUEUE, IN_ROOM, PLAYING, SPECTATING).
- Ghép cặp ngẫu nhiên (Quick Match) và Mời đấu trực tiếp (Invite/Accept/Decline).
- Mọi thao tác chuyển trạng thái được bảo vệ trong cùng một Lock để tránh ghép trùng hoặc kẹt lời mời.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from typing import Any

from server.room_manager import Room, RoomManager
from shared.constants import (
    STATUS_IDLE,
    STATUS_IN_ROOM,
    STATUS_PLAYING,
    STATUS_QUEUE,
    STATUS_SPECTATING,
)


class LobbyError(Exception):
    """Lỗi nghiệp vụ trong phòng chờ hoặc ghép cặp."""


class LobbyManager:
    """Điều phối người chơi trực tuyến, hàng đợi ghép cặp và phòng chơi."""

    def __init__(self, room_manager: RoomManager) -> None:
        self._lock = threading.RLock()
        self.room_manager = room_manager
        self._players: dict[str, dict[str, Any]] = {}
        self._quick_queue: deque[str] = deque()
        # (inviter, target) -> timestamp
        self._pending_invites: dict[tuple[str, str], float] = {}

    def player_online(self, username: str, score: int, room_id: str | None = None) -> None:
        with self._lock:
            status = STATUS_PLAYING if room_id else STATUS_IDLE
            self._players[username] = {
                "username": username,
                "score": score,
                "status": status,
                "room_id": room_id,
            }

    def player_soft_disconnect(self, username: str) -> None:
        """Xóa khỏi danh sách online khi rớt mạng giữa ván nhưng giữ nguyên chỗ trong phòng chờ vào lại."""
        with self._lock:
            self._remove_from_queue_locked(username)
            self._clear_invites_for_locked(username)
            self._players.pop(username, None)

    def update_player_score(self, username: str, score: int) -> None:
        with self._lock:
            if username in self._players:
                self._players[username]["score"] = score

    def player_offline(self, username: str) -> tuple[Room | None, str | None, list[str]]:
        """Xóa người chơi khỏi Lobby, hàng đợi, lời mời và rời phòng nếu đang ở trong phòng."""
        with self._lock:
            self._remove_from_queue_locked(username)
            self._clear_invites_for_locked(username)
            room, role_left, displaced = self.room_manager.leave_room(username)
            for spec in displaced:
                if spec in self._players:
                    self._players[spec]["status"] = STATUS_IDLE
                    self._players[spec]["room_id"] = None
            self._players.pop(username, None)
            return room, role_left, displaced

    def get_lobby_snapshot(self) -> dict[str, Any]:
        with self._lock:
            players_list = sorted(
                (dict(p) for p in self._players.values()),
                key=lambda x: (-x["score"], x["username"]),
            )
            rooms_list = self.room_manager.list_rooms()
            return {"players": players_list, "rooms": rooms_list}

    def create_room(self, username: str, room_name: str | None = None) -> Room:
        with self._lock:
            self._ensure_idle_locked(username)
            self._remove_from_queue_locked(username)
            self._clear_invites_for_locked(username)

            room = self.room_manager.create_room(player_x=username, room_name=room_name)
            self._set_player_state_locked(username, STATUS_IN_ROOM, room.room_id)
            return room

    def join_room(self, username: str, room_id: str) -> Room:
        with self._lock:
            self._ensure_idle_locked(username)
            self._remove_from_queue_locked(username)
            self._clear_invites_for_locked(username)

            try:
                room = self.room_manager.join_room(username, room_id)
            except ValueError as exc:
                raise LobbyError(str(exc)) from exc

            if room.player_count == 2:
                if room.player_x:
                    self._set_player_state_locked(room.player_x, STATUS_PLAYING, room.room_id)
                if room.player_o:
                    self._set_player_state_locked(room.player_o, STATUS_PLAYING, room.room_id)
            else:
                self._set_player_state_locked(username, STATUS_IN_ROOM, room.room_id)
            return room

    def watch_room(self, username: str, room_id: str) -> Room:
        with self._lock:
            self._ensure_idle_locked(username)
            self._remove_from_queue_locked(username)
            self._clear_invites_for_locked(username)

            try:
                room = self.room_manager.watch_room(username, room_id)
            except ValueError as exc:
                raise LobbyError(str(exc)) from exc

            self._set_player_state_locked(username, STATUS_SPECTATING, room.room_id)
            return room

    def leave_room(self, username: str) -> tuple[Room | None, str | None, list[str]]:
        with self._lock:
            room, role_left, displaced = self.room_manager.leave_room(username)
            self._set_player_state_locked(username, STATUS_IDLE, None)
            for spec in displaced:
                self._set_player_state_locked(spec, STATUS_IDLE, None)
            return room, role_left, displaced

    def quick_match(self, username: str) -> tuple[bool, Room | None]:
        """
        Tham gia ghép cặp ngẫu nhiên.
        Trả về (True, Room) nếu ghép thành công ngay, hoặc (False, None) nếu đang xếp hàng chờ.
        """
        with self._lock:
            p = self._players.get(username)
            if p is None:
                raise LobbyError("Người chơi không trực tuyến.")
            if p["status"] == STATUS_QUEUE:
                return False, None
            self._ensure_idle_locked(username)

            # Tìm đối thủ hợp lệ trong hàng đợi
            opponent: str | None = None
            while self._quick_queue:
                candidate = self._quick_queue.popleft()
                cand_info = self._players.get(candidate)
                if (
                    candidate != username
                    and cand_info is not None
                    and cand_info["status"] == STATUS_QUEUE
                ):
                    opponent = candidate
                    break

            if opponent is None:
                self._quick_queue.append(username)
                self._set_player_state_locked(username, STATUS_QUEUE, None)
                return False, None

            # Ghép thành công opponent (X) và username (O)
            self._clear_invites_for_locked(opponent)
            self._clear_invites_for_locked(username)
            room = self.room_manager.create_room(
                player_x=opponent,
                player_o=username,
                room_name=f"Quick: {opponent} vs {username}",
            )
            self._set_player_state_locked(opponent, STATUS_PLAYING, room.room_id)
            self._set_player_state_locked(username, STATUS_PLAYING, room.room_id)
            return True, room

    def cancel_quick_match(self, username: str) -> None:
        with self._lock:
            self._remove_from_queue_locked(username)
            p = self._players.get(username)
            if p is not None and p["status"] == STATUS_QUEUE:
                self._set_player_state_locked(username, STATUS_IDLE, None)

    def invite_player(self, inviter: str, target: str) -> None:
        with self._lock:
            if inviter == target:
                raise LobbyError("Không thể tự mời chính mình.")
            self._ensure_idle_locked(inviter)
            target_info = self._players.get(target)
            if target_info is None:
                raise LobbyError(f"Người chơi '{target}' hiện không trực tuyến.")
            if target_info["status"] != STATUS_IDLE:
                raise LobbyError(f"Người chơi '{target}' đang bận ({target_info['status']}).")

            self._pending_invites[(inviter, target)] = time.monotonic()

    def accept_invite(self, target: str, inviter: str) -> Room:
        with self._lock:
            key = (inviter, target)
            if key not in self._pending_invites:
                raise LobbyError("Lời mời không tồn tại hoặc đã bị hủy.")
            del self._pending_invites[key]

            self._ensure_idle_locked(target)
            inviter_info = self._players.get(inviter)
            if inviter_info is None or inviter_info["status"] != STATUS_IDLE:
                raise LobbyError(f"Người mời '{inviter}' hiện không còn rảnh.")

            # Hủy mọi lời mời khác và rút khỏi hàng đợi nếu có
            self._remove_from_queue_locked(inviter)
            self._remove_from_queue_locked(target)
            self._clear_invites_for_locked(inviter)
            self._clear_invites_for_locked(target)

            room = self.room_manager.create_room(
                player_x=inviter,
                player_o=target,
                room_name=f"Thách đấu: {inviter} vs {target}",
            )
            self._set_player_state_locked(inviter, STATUS_PLAYING, room.room_id)
            self._set_player_state_locked(target, STATUS_PLAYING, room.room_id)
            return room

    def decline_invite(self, target: str, inviter: str) -> bool:
        with self._lock:
            return self._pending_invites.pop((inviter, target), None) is not None

    def _ensure_idle_locked(self, username: str) -> None:
        p = self._players.get(username)
        if p is None:
            raise LobbyError("Tài khoản chưa đăng nhập.")
        if p["status"] != STATUS_IDLE:
            raise LobbyError("Bạn đang ở trong phòng hoặc hàng đợi, không thể thực hiện thao tác này.")

    def _set_player_state_locked(
        self, username: str, status: str, room_id: str | None
    ) -> None:
        if username in self._players:
            self._players[username]["status"] = status
            self._players[username]["room_id"] = room_id

    def _remove_from_queue_locked(self, username: str) -> None:
        try:
            self._quick_queue.remove(username)
        except ValueError:
            pass

    def _clear_invites_for_locked(self, username: str) -> None:
        to_delete = [
            key
            for key in self._pending_invites
            if key[0] == username or key[1] == username
        ]
        for key in to_delete:
            del self._pending_invites[key]
