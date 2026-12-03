"""
tests/test_stage2_3.py
Kiểm thử Giai đoạn 2 & 3:
1. Đóng khung TCP (MessageBuffer): dính gói, cắt gói nhỏ, vượt giới hạn kích thước, JSON/UTF-8 hỏng.
2. Nhiều Client kết nối đồng thời tới CaroServer, nhận WELCOME và trao đổi PING/PONG.
3. Client ngắt kết nối đột ngột (không gửi QUIT) -> Server dọn phiên sạch sẽ, không sập.
4. Giới hạn --max-client -> từ chối kết nối vượt ngưỡng.
5. Tìm Server qua UDP broadcast (DISCOVER -> HERE).

Chạy: python -m tests.test_stage2_3
"""

from __future__ import annotations

import queue
import socket
import struct
import sys
import time

from client.network import NetworkClient, discover_server
from server.server import CaroServer
from shared.constants import ERR_SERVER_FULL
from shared.protocol import MessageBuffer, MessageType, ProtocolError, encode_message


def test_message_buffer_framing() -> None:
    buf = MessageBuffer(max_message_size=1024)
    p1 = encode_message(MessageType.PING, {"seq": 1})
    p2 = encode_message(MessageType.PONG, {"seq": 2})

    # Cắt nhỏ từng 3 byte (partial recv) và dính 2 gói trong một luồng
    combined = p1 + p2
    received = []
    for i in range(0, len(combined), 3):
        received.extend(buf.feed(combined[i : i + 3]))

    assert len(received) == 2, f"Mong đợi 2 thông điệp, nhận {len(received)}"
    assert received[0]["type"] == MessageType.PING and received[0]["payload"]["seq"] == 1
    assert received[1]["type"] == MessageType.PONG and received[1]["payload"]["seq"] == 2

    # Kiểm tra từ chối gói vượt quá giới hạn kích thước
    bad_buf = MessageBuffer(max_message_size=64)
    oversized_header = struct.pack("!I", 128)
    try:
        bad_buf.feed(oversized_header + b"x" * 128)
        raise AssertionError("Phải báo ProtocolError khi vượt kích thước tối đa")
    except ProtocolError:
        pass

    # Kiểm tra dữ liệu UTF-8 hỏng
    bad_utf8 = struct.pack("!I", 4) + b"\xff\xfe\xfd\xfc"
    try:
        MessageBuffer().feed(bad_utf8)
        raise AssertionError("Phải báo ProtocolError với UTF-8 hỏng")
    except ProtocolError:
        pass


def test_multi_client_and_disconnect() -> None:
    server = CaroServer(
        host="127.0.0.1",
        port=0,
        max_clients=5,
        enable_discovery=True,
        discovery_port=18010,
    )
    server.start(blocking=False)
    port = server.bound_port

    clients: list[NetworkClient] = []
    try:
        # 1. Kết nối 5 Client đồng thời
        for i in range(5):
            c = NetworkClient()
            c.connect("127.0.0.1", port)
            msg = c.incoming_queue.get(timeout=3.0)
            assert msg["type"] == MessageType.WELCOME
            c.send(MessageType.PING, {"idx": i})
            pong = c.incoming_queue.get(timeout=3.0)
            assert pong["type"] == MessageType.PONG and pong["payload"]["idx"] == i
            clients.append(c)

        assert server.client_count == 5, f"Mong đợi 5 client, thực tế {server.client_count}"

        # 2. Kiểm tra giới hạn --max-client (kết nối thứ 6 phải bị từ chối)
        raw_sock = socket.create_connection(("127.0.0.1", port), timeout=3.0)
        try:
            data = raw_sock.recv(4096)
            msgs = MessageBuffer().feed(data)
            assert any(
                m["type"] == MessageType.ERROR and m["payload"].get("code") == ERR_SERVER_FULL
                for m in msgs
            ), f"Mong đợi ERR_SERVER_FULL, nhận {msgs}"
        finally:
            raw_sock.close()

        # 3. Kiểm tra UDP Discovery
        found = discover_server(discovery_port=18010, timeout=1.5, retries=2)
        assert found is not None and found[1] == port, f"UDP Discovery thất bại: {found}"

        # 4. Ngắt kết nối đột ngột (đóng socket thô không gửi QUIT)
        abrupt = clients.pop()
        if abrupt._sock is not None:
            abrupt._sock.close()
            abrupt._connected = False
            abrupt._stop_event.set()

        # Chờ Server phát hiện EOF và dọn phiên
        deadline = time.monotonic() + 3.0
        while server.client_count != 4 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.client_count == 4, f"Server chưa dọn client mất kết nối: {server.client_count}"

        # 5. Đóng gọn các Client còn lại bằng QUIT
        for c in clients:
            c.close()
        clients.clear()

        deadline = time.monotonic() + 3.0
        while server.client_count != 0 and time.monotonic() < deadline:
            time.sleep(0.05)
        assert server.client_count == 0, f"Server chưa dọn hết client QUIT: {server.client_count}"
    finally:
        for c in clients:
            c.close()
        server.stop()


def main() -> int:
    tests = [
        ("TCP Framing & Bảo mật gói tin (MessageBuffer)", test_message_buffer_framing),
        ("Đa Client + Max-Client + UDP Discovery + Mất kết nối đột ngột", test_multi_client_and_disconnect),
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
