"""
server/room_manager.py
Quản lý danh sách phòng chơi Caro:
- Tạo phòng, tham gia phòng (Player O), vào xem (Spectator), rời phòng.
- Đảm bảo thread-safe với RLock.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Room:
    """Thông tin một phòng chơi Caro."""

    room_id: str
    name: str
    player_x: str | None = None
    player_o: str | None = None
    spectators: list[str] = field(default_factory=list)
    status: str = "WAITING"  # WAITING | PLAYING | FINISHED
    game: Any | None = None

    @property
    def player_count(self) -> int:
        count = 0
        if self.player_x:
            count += 1
        if self.player_o:
            count += 1
        return count

    @property
    def spectator_count(self) -> int:
        return len(self.spectators)

    def members(self) -> list[str]:
        """Danh sách tất cả thành viên (người chơi + người xem) trong phòng."""
        res: list[str] = []
        if self.player_x:
            res.append(self.player_x)
        if self.player_o:
            res.append(self.player_o)
        res.extend(self.spectators)
        return res

    def to_summary(self) -> dict[str, Any]:
        return {
            "room_id": self.room_id,
            "name": self.name,
            "player_x": self.player_x,
            "player_o": self.player_o,
            "player_count": self.player_count,
            "spectator_count": self.spectator_count,
            "status": self.status,
        }

    def to_detail(self) -> dict[str, Any]:
        data = self.to_summary()
        data["spectators"] = list(self.spectators)
        return data


class RoomManager:
    """Quản lý toàn bộ các phòng đang hoạt động trên Server."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._rooms: dict[str, Room] = {}
        self._user_room: dict[str, str] = {}
        self._next_id = 1

    def create_room(
        self,
        player_x: str,
        room_name: str | None = None,
        player_o: str | None = None,
    ) -> Room:
        with self._lock:
            room_id = f"R{self._next_id:03d}"
            self._next_id += 1
            clean_name = (room_name or f"Bàn {self._next_id - 1} - {player_x}").strip()[:40]
            status = "PLAYING" if (player_x and player_o) else "WAITING"
            room = Room(
                room_id=room_id,
                name=clean_name,
                player_x=player_x,
                player_o=player_o,
                status=status,
            )
            self._rooms[room_id] = room
            self._user_room[player_x] = room_id
            if player_o:
                self._user_room[player_o] = room_id
            return room

    def join_room(self, username: str, room_id: str) -> Room:
        with self._lock:
            room = self._rooms.get(room_id)
            if room is None:
                raise ValueError("Phòng không tồn tại hoặc đã đóng.")
            if room.player_x is not None and room.player_o is not None:
                raise ValueError("Phòng đã đủ 2 người chơi.")
            if room.player_x is None:
                room.player_x = username
            else:
                room.player_o = username
            if room.player_x and room.player_o:
                room.status = "PLAYING"
            self._user_room[username] = room_id
            return room

    def watch_room(self, username: str, room_id: str) -> Room:
        with self._lock:
            room = self._rooms.get(room_id)
            if room is None:
                raise ValueError("Phòng không tồn tại hoặc đã đóng.")
            if username not in room.spectators:
                room.spectators.append(username)
            self._user_room[username] = room_id
            return room

    def leave_room(self, username: str) -> tuple[Room | None, str | None, list[str]]:
        """
        Cho người dùng rời phòng hiện tại.
        Trả về: (room_hoặc_None_nếu_đã_xóa, vai_trò_đã_rời, danh_sách_người_bị_ảnh_hưởng_khi_đóng_phòng).
        """
        with self._lock:
            room_id = self._user_room.pop(username, None)
            if room_id is None:
                return None, None, []
            room = self._rooms.get(room_id)
            if room is None:
                return None, None, []

            role_left: str | None = None
            if room.player_x == username:
                room.player_x = None
                role_left = "X"
            elif room.player_o == username:
                room.player_o = None
                role_left = "O"
            elif username in room.spectators:
                room.spectators.remove(username)
                role_left = "SPECTATOR"

            # Nếu không còn người chơi nào (hoặc phòng đang chờ mà chủ phòng thoát), đóng phòng
            if room.player_count == 0:
                displaced = list(room.spectators)
                for spec in displaced:
                    self._user_room.pop(spec, None)
                room.spectators.clear()
                self._rooms.pop(room_id, None)
                return None, role_left, displaced

            if room.player_count < 2 and room.status == "WAITING":
                pass
            return room, role_left, []

    def get_room(self, room_id: str) -> Room | None:
        with self._lock:
            return self._rooms.get(room_id)

    def get_user_room(self, username: str) -> Room | None:
        with self._lock:
            room_id = self._user_room.get(username)
            if room_id is None:
                return None
            return self._rooms.get(room_id)

    def list_rooms(self) -> list[dict[str, Any]]:
        with self._lock:
            return [r.to_summary() for r in self._rooms.values()]
