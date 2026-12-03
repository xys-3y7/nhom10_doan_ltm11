"""
tests/run_all_tests.py
Bộ kiểm thử tự động tổng hợp cho dự án Caro Online (LTM11 - Nhóm 10).
Chạy bằng một lệnh duy nhất, hỗ trợ --host và --port, in kết quả Đạt / SAI cho từng ca kiểm thử.

Chạy:
  python -m tests.run_all_tests --host 127.0.0.1 --port 9010
"""

from __future__ import annotations

import argparse
import os
import sys
import tempfile
import time
from pathlib import Path

from client.network import NetworkClient
from server.database import hash_password, verify_password
from server.game_manager import CaroBoard, GameError
from server.server import CaroServer
from shared.constants import (
    DEFAULT_CLIENT_HOST,
    DEFAULT_PORT,
    ERR_ALREADY_LOGGED_IN,
    ERR_AUTH_FAILED,
    ERR_FORBIDDEN,
    ERR_INVALID_FORMAT,
    ERR_INVALID_MOVE,
    ERR_INVALID_STATE,
    ERR_NOT_AUTHENTICATED,
    ERR_NOT_YOUR_TURN,
    ERR_SERVER_FULL,
    ERR_USERNAME_EXISTS,
    INITIAL_SCORE,
    SCORE_DRAW,
    SCORE_WIN,
)
from shared.protocol import MessageBuffer, MessageType, ProtocolError, encode_message
from tests.test_stage2_3 import test_message_buffer_framing, test_multi_client_and_disconnect
from tests.test_stage4 import test_auth_flow, test_password_hashing
from tests.test_stage5_6 import test_lobby_room_quickmatch_invite
from tests.test_stage7_8 import (
    test_caro_board_rules,
    test_network_game_and_spectator,
    test_turn_timeout_and_reconnect,
)
from tests.test_stage9_10 import test_chat_and_ranking_persistence


def _check_external_ping(host: str, port: int) -> None:
    """Kiểm tra kết nối nhanh tới Server đang chạy (nếu có) theo --host, --port."""
    c = NetworkClient()
    try:
        c.connect(host, port, timeout=1.5)
        welcome = c.incoming_queue.get(timeout=2.0)
        assert welcome["type"] == MessageType.WELCOME
        c.send(MessageType.PING, {"ts": time.time()})
        pong = c.incoming_queue.get(timeout=2.0)
        assert pong["type"] == MessageType.PONG
    finally:
        c.close()


def _test_protocol_bad_json() -> None:
    import struct

    bad_json = struct.pack("!I", 5) + b"{bad}"
    try:
        MessageBuffer().feed(bad_json)
        raise AssertionError("Phải báo ProtocolError với JSON hỏng")
    except ProtocolError:
        pass


def _test_board_draw_full() -> None:
    # Kiểm tra bàn cờ 5x5 đầy ô mà không có 5 quân liên tiếp -> hòa (BOARD_FULL / DRAW)
    b = CaroBoard(size=5, win_length=5)
    # Mẫu xen kẽ không tạo 5 quân liên tiếp theo hàng/cột/chéo
    pattern = [
        ["X", "X", "O", "X", "O"],
        ["O", "O", "X", "O", "X"],
        ["X", "O", "X", "O", "X"],
        ["O", "X", "O", "X", "O"],
        ["X", "X", "O", "X", "O"],
    ]
    x_cells = [(r, c) for r in range(5) for c in range(5) if pattern[r][c] == "X"]
    o_cells = [(r, c) for r in range(5) for c in range(5) if pattern[r][c] == "O"]
    for i in range(max(len(x_cells), len(o_cells))):
        if i < len(x_cells):
            b.place_move(x_cells[i][0], x_cells[i][1], "X", "px")
        if i < len(o_cells):
            b.place_move(o_cells[i][0], o_cells[i][1], "O", "po")
    assert b.finished and b.winner == "DRAW"


def _test_board_out_of_bounds() -> None:
    b = CaroBoard()
    try:
        b.place_move(-1, 0, "X", "px")
        raise AssertionError("Phải báo ERR_INVALID_MOVE ngoài bàn cờ")
    except GameError as exc:
        assert exc.code == ERR_INVALID_MOVE

    try:
        b.place_move(15, 15, "X", "px")
        raise AssertionError("Phải báo ERR_INVALID_MOVE ngoài bàn cờ")
    except GameError as exc:
        assert exc.code == ERR_INVALID_MOVE


def _test_password_salted_verify() -> None:
    h = hash_password("TestPass!123")
    assert "$" in h
    assert verify_password("TestPass!123", h)
    assert not verify_password("WrongPass", h)


def main() -> int:
    parser = argparse.ArgumentParser(description="Bộ kiểm thử tự động Caro Online (LTM11)")
    parser.add_argument("--host", default=DEFAULT_CLIENT_HOST, help="IP Server kiểm thử")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help="Cổng Server kiểm thử")
    args = parser.parse_args()

    cases: list[tuple[str, object]] = [
        ("01. Đóng khung TCP (cắt gói, dính gói, vượt giới hạn, UTF-8 hỏng)", test_message_buffer_framing),
        ("02. Giải mã JSON hỏng trả ProtocolError", _test_protocol_bad_json),
        ("03. Đa Client đồng thời, --max-client, UDP Discovery & rớt mạng", test_multi_client_and_disconnect),
        ("04. Băm mật khẩu PBKDF2-HMAC-SHA256 có muối", _test_password_salted_verify),
        ("05. Kiểm tra hash_password tạo muối khác nhau", test_password_hashing),
        ("06. Đăng ký, đăng nhập, chặn trùng tài khoản & giải phóng phiên", test_auth_flow),
        ("07. Phòng chờ, tạo/vào phòng, người xem, Quick Match & mời đấu", test_lobby_room_quickmatch_invite),
        ("08. Luật Caro 15x15 (4 hướng, mép bàn, sai lượt, ô trùng)", test_caro_board_rules),
        ("09. Bàn cờ hòa khi đầy tất cả các ô", _test_board_draw_full),
        ("10. Chặn nước đi ngoài phạm vi bàn cờ", _test_board_out_of_bounds),
        ("11. Trận đấu qua mạng & Người xem vào giữa ván (bị chặn đánh)", test_network_game_and_spectator),
        ("12. Hết giờ lượt đi (TURN_TIMEOUT) & Rớt mạng vào lại kịp thời", test_turn_timeout_and_reconnect),
        ("13. Chat cách ly theo phòng & Bảng xếp hạng lưu bền SQLite", test_chat_and_ranking_persistence),
    ]

    # Thêm ca kiểm tra kết nối trực tiếp tới --host:--port nếu người dùng đang bật Server ngoài
    try:
        _check_external_ping(args.host, args.port)
        cases.append((f"14. Kết nối thực tế tới Server tại {args.host}:{args.port}", lambda: _check_external_ping(args.host, args.port)))
    except Exception:
        pass

    print(f"=== BẮT ĐẦU KIỂM THỬ CARO ONLINE LTM11 (target={args.host}:{args.port}) ===")
    passed = 0
    failed = 0
    for name, fn in cases:
        try:
            fn()
            passed += 1
            print(f"[Đạt] {name}")
        except Exception as exc:
            failed += 1
            print(f"[SAI] {name}: {exc}")

    print(f"=== KẾT QUẢ: {passed}/{len(cases)} Đạt, {failed} SAI ===")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
