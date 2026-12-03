"""
tests/test_stage4.py
Kiểm thử Giai đoạn 4 (Đăng ký & Đăng nhập):
1. Băm mật khẩu PBKDF2-HMAC-SHA256 có muối trong SQLite.
2. Đăng ký tài khoản hợp lệ, trùng tên, sai định dạng.
3. Đăng nhập sai mật khẩu, chưa đăng nhập đã gửi lệnh nghiệp vụ.
4. Đăng nhập thành công và chặn đăng nhập đồng thời trên 2 kết nối.
5. Giải phóng phiên khi LOGOUT hoặc ngắt kết nối đột ngột.

Chạy: python -m tests.test_stage4
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from pathlib import Path

from client.network import NetworkClient
from server.database import Database, hash_password, verify_password
from server.server import CaroServer
from shared.constants import (
    ERR_ALREADY_LOGGED_IN,
    ERR_AUTH_FAILED,
    ERR_INVALID_FORMAT,
    ERR_NOT_AUTHENTICATED,
    ERR_USERNAME_EXISTS,
)
from shared.protocol import MessageType


def _recv_type(client: NetworkClient, expected: str | None = None, timeout: float = 3.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rem = max(0.05, deadline - time.monotonic())
        msg = client.incoming_queue.get(timeout=rem)
        if expected is None or msg["type"] == expected:
            return msg
    raise AssertionError(f"Mong đợi {expected}, nhưng không nhận được trong {timeout}s")


def test_password_hashing() -> None:
    h1 = hash_password("secret123")
    h2 = hash_password("secret123")
    assert h1 != h2, "Hai lần băm cùng mật khẩu phải khác nhau do muối ngẫu nhiên"
    assert verify_password("secret123", h1)
    assert not verify_password("wrong", h1)


def test_auth_flow() -> None:
    tmp_dir = tempfile.mkdtemp(prefix="caro_test_db_")
    db_path = Path(tmp_dir) / "test_caro.db"

    server = CaroServer(
        host="127.0.0.1",
        port=0,
        max_clients=10,
        enable_discovery=False,
        db_path=db_path,
    )
    server.start(blocking=False)
    port = server.bound_port

    c1 = NetworkClient()
    c2 = NetworkClient()
    try:
        c1.connect("127.0.0.1", port)
        _recv_type(c1, MessageType.WELCOME)

        # 1. Chưa đăng nhập mà gửi lệnh nghiệp vụ -> ERR_NOT_AUTHENTICATED
        c1.send(MessageType.GET_LOBBY, {})
        err = _recv_type(c1, MessageType.ERROR)
        assert err["payload"]["code"] == ERR_NOT_AUTHENTICATED

        # 2. Đăng ký sai định dạng (tên chứa ký tự cấm)
        c1.send(MessageType.REGISTER, {"username": "bad|name", "password": "1234"})
        err = _recv_type(c1, MessageType.ERROR)
        assert err["payload"]["code"] == ERR_INVALID_FORMAT

        # 3. Đăng ký thành công
        c1.send(MessageType.REGISTER, {"username": "alice", "password": "pass1234"})
        ok = _recv_type(c1, MessageType.REGISTER_OK)
        assert ok["payload"]["username"] == "alice"

        # 4. Đăng ký trùng tên -> ERR_USERNAME_EXISTS
        c1.send(MessageType.REGISTER, {"username": "alice", "password": "pass1234"})
        err = _recv_type(c1, MessageType.ERROR)
        assert err["payload"]["code"] == ERR_USERNAME_EXISTS

        # 5. Đăng nhập sai mật khẩu -> ERR_AUTH_FAILED
        c1.send(MessageType.LOGIN, {"username": "alice", "password": "wrong"})
        err = _recv_type(c1, MessageType.ERROR)
        assert err["payload"]["code"] == ERR_AUTH_FAILED

        # 6. Đăng nhập thành công
        c1.send(MessageType.LOGIN, {"username": "alice", "password": "pass1234"})
        login_ok = _recv_type(c1, MessageType.LOGIN_OK)
        assert login_ok["payload"]["user"]["username"] == "alice"
        assert login_ok["payload"]["user"]["score"] == 1000

        # 7. Client 2 đăng nhập cùng tài khoản alice -> ERR_ALREADY_LOGGED_IN
        c2.connect("127.0.0.1", port)
        _recv_type(c2, MessageType.WELCOME)
        c2.send(MessageType.LOGIN, {"username": "alice", "password": "pass1234"})
        err = _recv_type(c2, MessageType.ERROR)
        assert err["payload"]["code"] == ERR_ALREADY_LOGGED_IN

        # 8. Client 1 đăng xuất -> Client 2 đăng nhập được
        c1.send(MessageType.LOGOUT, {})
        _recv_type(c1, MessageType.LOGOUT)

        c2.send(MessageType.LOGIN, {"username": "alice", "password": "pass1234"})
        login_ok2 = _recv_type(c2, MessageType.LOGIN_OK)
        assert login_ok2["payload"]["user"]["username"] == "alice"

        # 9. Client 2 ngắt kết nối đột ngột -> Client 1 đăng nhập lại được
        if c2._sock is not None:
            c2._sock.close()
            c2._connected = False
            c2._stop_event.set()
        time.sleep(0.2)

        c1.send(MessageType.LOGIN, {"username": "alice", "password": "pass1234"})
        login_ok3 = _recv_type(c1, MessageType.LOGIN_OK)
        assert login_ok3["payload"]["user"]["username"] == "alice"
    finally:
        c1.close()
        c2.close()
        server.stop()
        try:
            os.remove(db_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass


def main() -> int:
    tests = [
        ("PBKDF2-HMAC-SHA256 Password Hashing", test_password_hashing),
        ("Đăng ký, Đăng nhập, Chống đăng nhập trùng & Giải phóng phiên", test_auth_flow),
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
