"""
tests/test_stage7_8.py
Kiểm thử Giai đoạn 7 & 8 (Bàn cờ Caro 15x15 & Hệ thống Người xem):
1. Logic thuần CaroBoard: đánh luân phiên, chặn sai lượt, chặn ô đã có quân, thắng đủ 4 hướng & mép bàn.
2. Trận đấu qua mạng: Quick Match -> MOVE/MOVED -> thắng 5 quân -> GAME_END.
3. Người xem (Spectator): vào giữa ván nhận đủ nước đã đi, nhận MOVED/GAME_END, bị chặn đánh quân (ERR_FORBIDDEN).
4. Hết giờ lượt đi (TURN_TIMEOUT).
5. Mất kết nối giữa ván: giữ bàn chờ trong thời gian ân hạn -> vào lại tiếp tục; quá hạn xử thua.

Chạy: python -m tests.test_stage7_8
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

from client.network import NetworkClient
from server.game_manager import CaroBoard, GameError
from server.server import CaroServer
from shared.constants import ERR_FORBIDDEN, ERR_INVALID_MOVE, ERR_NOT_YOUR_TURN
from shared.protocol import MessageType


def _drain_until(client: NetworkClient, msg_type: str, predicate=None, timeout: float = 4.0) -> dict:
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


def test_caro_board_rules() -> None:
    # Thắng 4 hướng (ngang, dọc, chéo chính, chéo phụ) và ở mép bàn
    directions = [
        [(0, 0), (0, 1), (0, 2), (0, 3), (0, 4)],       # Ngang ở mép trên
        [(10, 14), (11, 14), (12, 14), (13, 14), (14, 14)],  # Dọc ở mép phải
        [(0, 0), (1, 1), (2, 2), (3, 3), (4, 4)],       # Chéo chính
        [(14, 0), (13, 1), (12, 2), (11, 3), (10, 4)],  # Chéo phụ từ góc dưới trái
    ]
    for idx, line in enumerate(directions):
        b = CaroBoard()
        # Các nước đi xen kẽ của O ở hàng/cột khác
        o_moves = [(7, i) for i in range(5)]
        if idx == 0:
            o_moves = [(8, i) for i in range(5)]
        for step in range(5):
            rx, cx = line[step]
            b.place_move(rx, cx, "X", "px")
            if step < 4:
                assert not b.finished
                ro, co = o_moves[step]
                b.place_move(ro, co, "O", "po")
        assert b.finished and b.winner == "X", f"Hướng {idx} phải thắng"

    # Kiểm tra đánh sai lượt và đánh vào ô đã có quân
    b2 = CaroBoard()
    b2.place_move(7, 7, "X", "px")
    try:
        b2.place_move(7, 8, "X", "px")
        raise AssertionError("Phải báo ERR_NOT_YOUR_TURN")
    except GameError as exc:
        assert exc.code == ERR_NOT_YOUR_TURN

    try:
        b2.place_move(7, 7, "O", "po")
        raise AssertionError("Phải báo ERR_INVALID_MOVE")
    except GameError as exc:
        assert exc.code == ERR_INVALID_MOVE


def test_network_game_and_spectator() -> None:
    tmp_dir = tempfile.mkdtemp(prefix="caro_test_s78_")
    db_path = Path(tmp_dir) / "test_s78.db"

    server = CaroServer(
        host="127.0.0.1",
        port=0,
        max_clients=20,
        enable_discovery=False,
        db_path=db_path,
    )
    server.start(blocking=False)
    port = server.bound_port

    px = po = spec = None
    try:
        px = _register_and_login(port, "caro_x")
        po = _register_and_login(port, "caro_o")
        spec = _register_and_login(port, "caro_spec")

        # Ghép cặp Quick Match: caro_x (X) vs caro_o (O)
        px.send(MessageType.QUICK_MATCH, {})
        _drain_until(
            px,
            MessageType.LOBBY_STATE,
            lambda pl: any(p["username"] == "caro_x" and p["status"] == "IN_QUEUE" for p in pl["players"]),
        )
        po.send(MessageType.QUICK_MATCH, {})
        gs_x = _drain_until(px, MessageType.GAME_START)
        _drain_until(po, MessageType.GAME_START)
        room_id = gs_x["payload"]["room"]["room_id"]

        # Đánh 2 nước đầu trước khi người xem vào
        px.send(MessageType.MOVE, {"row": 5, "col": 5})
        _drain_until(px, MessageType.MOVED)
        _drain_until(po, MessageType.MOVED)

        po.send(MessageType.MOVE, {"row": 6, "col": 5})
        _drain_until(px, MessageType.MOVED)
        _drain_until(po, MessageType.MOVED)

        # Người xem vào giữa ván -> phải nhận đủ 2 nước đã đi
        spec.send(MessageType.WATCH_ROOM, {"room_id": room_id})
        gs_spec = _drain_until(spec, MessageType.GAME_START)
        assert len(gs_spec["payload"]["game"]["moves"]) == 2

        # Người xem cố đánh quân -> ERR_FORBIDDEN
        spec.send(MessageType.MOVE, {"row": 7, "col": 7})
        err_spec = _drain_until(spec, MessageType.ERROR)
        assert err_spec["payload"]["code"] == ERR_FORBIDDEN

        # Đánh tiếp cho đến khi X thắng 5 quân ngang (5,5)..(5,9)
        for col in range(6, 10):
            px.send(MessageType.MOVE, {"row": 5, "col": col})
            _drain_until(px, MessageType.MOVED)
            _drain_until(po, MessageType.MOVED)
            _drain_until(spec, MessageType.MOVED)
            if col < 9:
                po.send(MessageType.MOVE, {"row": 6, "col": col})
                _drain_until(px, MessageType.MOVED)
                _drain_until(po, MessageType.MOVED)
                _drain_until(spec, MessageType.MOVED)

        end_x = _drain_until(px, MessageType.GAME_END)
        end_spec = _drain_until(spec, MessageType.GAME_END)
        assert end_x["payload"]["winner"] == "X"
        assert end_x["payload"]["end_reason"] == "FIVE_IN_ROW"
        assert end_spec["payload"]["winner"] == "X"
    finally:
        for c in (px, po, spec):
            if c is not None:
                c.close()
        server.stop()
        try:
            os.remove(db_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass


def test_turn_timeout_and_reconnect() -> None:
    tmp_dir = tempfile.mkdtemp(prefix="caro_test_s78_t_")
    db_path = Path(tmp_dir) / "test_s78_t.db"

    server = CaroServer(
        host="127.0.0.1",
        port=0,
        max_clients=20,
        enable_discovery=False,
        db_path=db_path,
        turn_timeout=1.2,
        reconnect_grace=1.5,
    )
    server.start(blocking=False)
    port = server.bound_port

    p1 = p2 = p1_re = None
    try:
        p1 = _register_and_login(port, "re_x")
        p2 = _register_and_login(port, "re_o")

        p1.send(MessageType.QUICK_MATCH, {})
        _drain_until(
            p1,
            MessageType.LOBBY_STATE,
            lambda pl: any(p["username"] == "re_x" and p["status"] == "IN_QUEUE" for p in pl["players"]),
        )
        p2.send(MessageType.QUICK_MATCH, {})
        _drain_until(p1, MessageType.GAME_START)
        _drain_until(p2, MessageType.GAME_START)

        # p1 đánh 1 nước
        p1.send(MessageType.MOVE, {"row": 4, "col": 4})
        _drain_until(p1, MessageType.MOVED)
        _drain_until(p2, MessageType.MOVED)

        # p1 rớt mạng đột ngột
        if p1._sock is not None:
            p1._sock.close()
            p1._connected = False
            p1._stop_event.set()

        disc = _drain_until(p2, MessageType.PLAYER_DISCONNECTED)
        assert disc["payload"]["username"] == "re_x"

        # p1 kết nối lại trong thời gian ân hạn -> nhận lại ván đấu với 1 nước đã đi
        p1_re = NetworkClient()
        p1_re.connect("127.0.0.1", port)
        _drain_until(p1_re, MessageType.WELCOME)
        p1_re.send(MessageType.LOGIN, {"username": "re_x", "password": "pass1234"})
        _drain_until(p1_re, MessageType.LOGIN_OK)
        gs_re = _drain_until(p1_re, MessageType.GAME_START)
        assert len(gs_re["payload"]["game"]["moves"]) == 1
        _drain_until(p2, MessageType.PLAYER_RECONNECTED)

        # Đợi quá turn_timeout (1.2s) khi đang là lượt p2 -> p2 bị xử thua TURN_TIMEOUT
        end_msg = _drain_until(p1_re, MessageType.GAME_END, timeout=3.5)
        assert end_msg["payload"]["end_reason"] == "TURN_TIMEOUT"
        assert end_msg["payload"]["winner"] == "X"
    finally:
        for c in (p1, p2, p1_re):
            if c is not None:
                c.close()
        server.stop()
        try:
            os.remove(db_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass


def main() -> int:
    tests = [
        ("Logic thuần CaroBoard (4 hướng, mép bàn, sai lượt, ô trùng)", test_caro_board_rules),
        ("Trận đấu Caro qua mạng & Người xem (Spectator)", test_network_game_and_spectator),
        ("Hết giờ lượt đi (TURN_TIMEOUT) & Mất kết nối vào lại", test_turn_timeout_and_reconnect),
    ]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"[Đạt] {name}")
        except Exception as exc:
            failed += 1
            print(f"[SAI] {name}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
