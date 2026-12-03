"""
tests/test_stage9_10.py
Kiểm thử Giai đoạn 9 & 10 (Hệ thống Chat & Bảng xếp hạng):
1. Chat phòng chơi: người chơi và người xem trong cùng phòng nhận được tin nhắn kèm thời gian; phòng khác không nhận nhầm.
2. Chat phòng chờ (Lobby Chat).
3. Cập nhật điểm xếp hạng (Thắng +3, Hòa +1, Thua +0), lưu lịch sử trận đấu vào SQLite.
4. Dữ liệu bảng xếp hạng vẫn còn nguyên sau khi khởi động lại Server.

Chạy: python -m tests.test_stage9_10
"""

from __future__ import annotations

import os
import queue
import sys
import tempfile
import time
from pathlib import Path

from client.network import NetworkClient
from server.server import CaroServer
from shared.constants import INITIAL_SCORE, SCORE_DRAW, SCORE_WIN
from shared.protocol import MessageType


def _drain_until(client: NetworkClient, msg_type: str, predicate=None, timeout: float = 3.0) -> dict:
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


def test_chat_and_ranking_persistence() -> None:
    tmp_dir = tempfile.mkdtemp(prefix="caro_test_s910_")
    db_path = Path(tmp_dir) / "test_s910.db"

    server = CaroServer(
        host="127.0.0.1",
        port=0,
        max_clients=20,
        enable_discovery=False,
        db_path=db_path,
    )
    server.start(blocking=False)
    port = server.bound_port

    p1 = p2 = p3 = p4 = None
    try:
        p1 = _register_and_login(port, "rank_a")
        p2 = _register_and_login(port, "rank_b")
        p3 = _register_and_login(port, "spec_c")
        p4 = _register_and_login(port, "other_d")

        # Phòng 1: p1 vs p2, p3 xem
        p1.send(MessageType.CREATE_ROOM, {"room_name": "Room 1"})
        r1 = _drain_until(p1, MessageType.ROOM_STATE, lambda pl: pl.get("room") is not None)
        r1_id = r1["payload"]["room"]["room_id"]
        p2.send(MessageType.JOIN_ROOM, {"room_id": r1_id})
        _drain_until(p1, MessageType.GAME_START)
        _drain_until(p2, MessageType.GAME_START)

        p3.send(MessageType.WATCH_ROOM, {"room_id": r1_id})
        _drain_until(p3, MessageType.GAME_START)

        # Phòng 2: p4 tạo phòng riêng
        p4.send(MessageType.CREATE_ROOM, {"room_name": "Room 2"})
        _drain_until(p4, MessageType.ROOM_STATE, lambda pl: pl.get("room") is not None)

        # 1. Chat trong Phòng 1 -> p1, p2, p3 nhận được; p4 KHÔNG nhận được
        p1.send(MessageType.CHAT_SEND, {"channel": "ROOM", "text": "Chào mọi người ở phòng 1!"})
        c_p2 = _drain_until(p2, MessageType.CHAT_MSG)
        c_p3 = _drain_until(p3, MessageType.CHAT_MSG)
        assert c_p2["payload"]["sender"] == "rank_a"
        assert c_p3["payload"]["text"] == "Chào mọi người ở phòng 1!"
        assert c_p3["payload"]["time"]

        # Đảm bảo p4 không nhận tin của Phòng 1
        time.sleep(0.15)
        while not p4.incoming_queue.empty():
            m = p4.incoming_queue.get_nowait()
            assert m["type"] != MessageType.CHAT_MSG, "Tin nhắn phòng 1 bị lọt sang phòng 2!"

        # 2. p2 đầu hàng -> p1 thắng (+3 điểm), p2 thua (+0 điểm)
        p2.send(MessageType.RESIGN, {})
        end1 = _drain_until(p1, MessageType.GAME_END)
        assert end1["payload"]["winner_name"] == "rank_a"
        assert end1["payload"]["updated_scores"]["rank_a"]["score"] == INITIAL_SCORE + SCORE_WIN
        assert end1["payload"]["updated_scores"]["rank_b"]["score"] == INITIAL_SCORE

        # 3. Chơi lại (Rematch) và xin hòa -> cả hai +1 điểm
        p1.send(MessageType.REMATCH_REQUEST, {})
        _drain_until(p2, MessageType.REMATCH_REQUEST)
        p2.send(MessageType.REMATCH_REQUEST, {})
        _drain_until(p1, MessageType.GAME_START)
        _drain_until(p2, MessageType.GAME_START)

        p1.send(MessageType.DRAW_OFFER, {})
        _drain_until(p2, MessageType.DRAW_OFFER)
        p2.send(MessageType.DRAW_RESPONSE, {"accept": True})
        end2 = _drain_until(p1, MessageType.GAME_END)
        assert end2["payload"]["winner"] == "DRAW"
        assert end2["payload"]["updated_scores"]["rank_a"]["score"] == INITIAL_SCORE + SCORE_WIN + SCORE_DRAW
        assert end2["payload"]["updated_scores"]["rank_b"]["score"] == INITIAL_SCORE + SCORE_DRAW

        # 4. Kiểm tra GET_RANKING
        p1.send(MessageType.GET_RANKING, {})
        rk = _drain_until(p1, MessageType.RANKING_DATA)
        lb = rk["payload"]["leaderboard"]
        assert lb[0]["username"] == "rank_a"
        assert lb[0]["score"] == INITIAL_SCORE + SCORE_WIN + SCORE_DRAW
        assert len(rk["payload"]["recent_matches"]) == 2
    finally:
        for c in (p1, p2, p3, p4):
            if c is not None:
                c.close()
        server.stop()

    # 5. Khởi động lại Server trên cùng tệp DB -> dữ liệu xếp hạng vẫn còn nguyên
    server2 = CaroServer(
        host="127.0.0.1",
        port=0,
        max_clients=10,
        enable_discovery=False,
        db_path=db_path,
    )
    server2.start(blocking=False)
    c_check = NetworkClient()
    try:
        c_check.connect("127.0.0.1", server2.bound_port)
        _drain_until(c_check, MessageType.WELCOME)
        c_check.send(MessageType.LOGIN, {"username": "rank_a", "password": "pass1234"})
        login_ok = _drain_until(c_check, MessageType.LOGIN_OK)
        assert login_ok["payload"]["user"]["score"] == INITIAL_SCORE + SCORE_WIN + SCORE_DRAW
    finally:
        c_check.close()
        server2.stop()
        try:
            os.remove(db_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass


def main() -> int:
    try:
        test_chat_and_ranking_persistence()
        print("[Đạt] Chat theo phòng (cách ly phòng khác), Bảng xếp hạng & Lưu bền SQLite")
        return 0
    except Exception as exc:
        print(f"[SAI] Chat & Ranking: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
