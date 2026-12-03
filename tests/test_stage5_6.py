"""
tests/test_stage5_6.py
Kiểm thử Giai đoạn 5 & 6 (Phòng chờ, Tạo/Vào phòng, Người xem, Quick Match, Mời đấu):
1. Cập nhật danh sách người chơi trực tuyến và trạng thái theo thời gian thực.
2. Tạo phòng, tham gia phòng (1/2 -> 2/2, WAITING -> PLAYING), vào xem (Spectator).
3. Ghép cặp ngẫu nhiên (Quick Match) và ngăn người đang chơi vào trận khác.
4. Mời đấu (INVITE / INVITE_ACCEPT / INVITE_DECLINE) và tự hủy lời mời chéo khi đã vào bàn.

Chạy: python -m tests.test_stage5_6
"""

from __future__ import annotations

import os
import queue
import sys
import tempfile
from pathlib import Path

from client.network import NetworkClient
from server.server import CaroServer
from shared.constants import ERR_INVALID_STATE, STATUS_IDLE, STATUS_PLAYING, STATUS_SPECTATING
from shared.protocol import MessageType


def _drain_until(client: NetworkClient, msg_type: str, predicate=None, timeout: float = 3.0) -> dict:
    import time

    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rem = max(0.05, deadline - time.monotonic())
        msg = client.incoming_queue.get(timeout=rem)
        if msg["type"] == msg_type:
            if predicate is None or predicate(msg["payload"]):
                return msg
    raise AssertionError(f"Không nhận được {msg_type} trong {timeout}s")


def _register_and_login(port: int, username: str, password: str = "pass1234") -> NetworkClient:
    c = NetworkClient()
    c.connect("127.0.0.1", port)
    _drain_until(c, MessageType.WELCOME)
    c.send(MessageType.REGISTER, {"username": username, "password": password})
    _drain_until(c, MessageType.REGISTER_OK)
    c.send(MessageType.LOGIN, {"username": username, "password": password})
    _drain_until(c, MessageType.LOGIN_OK)
    return c


def test_lobby_room_quickmatch_invite() -> None:
    tmp_dir = tempfile.mkdtemp(prefix="caro_test_s56_")
    db_path = Path(tmp_dir) / "test_s56.db"

    server = CaroServer(
        host="127.0.0.1",
        port=0,
        max_clients=20,
        enable_discovery=False,
        db_path=db_path,
    )
    server.start(blocking=False)
    port = server.bound_port

    p1 = p2 = p3 = None
    try:
        p1 = _register_and_login(port, "player1")
        p2 = _register_and_login(port, "player2")
        p3 = _register_and_login(port, "player3")

        # 1. Tạo phòng & Tham gia phòng & Vào xem
        p1.send(MessageType.CREATE_ROOM, {"room_name": "Phong Test"})
        r1 = _drain_until(p1, MessageType.ROOM_STATE, lambda pl: pl.get("room") is not None)
        room_id = r1["payload"]["room"]["room_id"]
        assert r1["payload"]["room"]["player_count"] == 1
        assert r1["payload"]["room"]["status"] == "WAITING"

        p2.send(MessageType.JOIN_ROOM, {"room_id": room_id})
        r2 = _drain_until(
            p2,
            MessageType.ROOM_STATE,
            lambda pl: pl.get("room") and pl["room"]["player_count"] == 2,
        )
        assert r2["payload"]["room"]["status"] == "PLAYING"

        # p3 vào xem phòng
        p3.send(MessageType.WATCH_ROOM, {"room_id": room_id})
        r3 = _drain_until(
            p3,
            MessageType.ROOM_STATE,
            lambda pl: pl.get("room") and "player3" in pl["room"]["spectators"],
        )
        assert r3["payload"]["room"]["spectator_count"] == 1

        # p1 đang chơi -> không thể tạo phòng khác hoặc quick match
        p1.send(MessageType.QUICK_MATCH, {})
        err = _drain_until(p1, MessageType.ERROR)
        assert err["payload"]["code"] == ERR_INVALID_STATE

        # Kiểm tra Lobby snapshot có đủ trạng thái
        p3.send(MessageType.GET_LOBBY, {})
        lob = _drain_until(p3, MessageType.LOBBY_STATE)
        statuses = {p["username"]: p["status"] for p in lob["payload"]["players"]}
        assert statuses["player1"] == STATUS_PLAYING
        assert statuses["player2"] == STATUS_PLAYING
        assert statuses["player3"] == STATUS_SPECTATING

        # Tất cả rời phòng -> trở về IDLE
        for c in (p1, p2, p3):
            c.send(MessageType.LEAVE_ROOM, {})
            _drain_until(c, MessageType.ROOM_STATE, lambda pl: pl.get("room") is None)

        # 2. Quick Match ghép p1 và p2
        p1.send(MessageType.QUICK_MATCH, {})
        _drain_until(
            p1,
            MessageType.LOBBY_STATE,
            lambda pl: any(p["username"] == "player1" and p["status"] == "IN_QUEUE" for p in pl["players"]),
        )
        p2.send(MessageType.QUICK_MATCH, {})
        qm1 = _drain_until(p1, MessageType.ROOM_STATE, lambda pl: pl.get("room") is not None)
        qm2 = _drain_until(p2, MessageType.ROOM_STATE, lambda pl: pl.get("room") is not None)
        assert qm1["payload"]["room"]["room_id"] == qm2["payload"]["room"]["room_id"]
        assert qm1["payload"]["room"]["status"] == "PLAYING"

        p1.send(MessageType.LEAVE_ROOM, {})
        p2.send(MessageType.LEAVE_ROOM, {})
        _drain_until(p1, MessageType.ROOM_STATE, lambda pl: pl.get("room") is None)
        _drain_until(p2, MessageType.ROOM_STATE, lambda pl: pl.get("room") is None)

        # 3. Mời đấu (p1 mời p2 và p3 cùng lúc; p2 nhận lời -> lời mời tới p3 tự hủy)
        p1.send(MessageType.INVITE, {"target": "player2"})
        _drain_until(p2, MessageType.INVITE_RECEIVED, lambda pl: pl.get("from") == "player1")
        p1.send(MessageType.INVITE, {"target": "player3"})
        _drain_until(p3, MessageType.INVITE_RECEIVED, lambda pl: pl.get("from") == "player1")

        p2.send(MessageType.INVITE_ACCEPT, {"from": "player1"})
        inv1 = _drain_until(p1, MessageType.ROOM_STATE, lambda pl: pl.get("room") is not None)
        inv2 = _drain_until(p2, MessageType.ROOM_STATE, lambda pl: pl.get("room") is not None)
        assert inv1["payload"]["room"]["room_id"] == inv2["payload"]["room"]["room_id"]

        # p3 thử chấp nhận lời mời cũ -> bị từ chối vì p1 đã vào trận
        p3.send(MessageType.INVITE_ACCEPT, {"from": "player1"})
        err3 = _drain_until(p3, MessageType.ERROR)
        assert err3["payload"]["code"] == ERR_INVALID_STATE
    finally:
        for c in (p1, p2, p3):
            if c is not None:
                c.close()
        server.stop()
        try:
            os.remove(db_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass


def main() -> int:
    try:
        test_lobby_room_quickmatch_invite()
        print("[Đạt] Phòng chờ, Tạo/Vào phòng, Người xem, Quick Match & Mời đấu")
        return 0
    except Exception as exc:
        print(f"[SAI] Phòng chờ & Ghép cặp: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
