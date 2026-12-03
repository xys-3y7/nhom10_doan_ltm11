"""
tests/experiment_50_rooms.py
Thí nghiệm bắt buộc của đề tài LTM11:
50 bàn tự chơi ngẫu nhiên cùng lúc (100 client giả lập) —
đo thời gian từ khi người chơi gửi MOVE tới khi đối thủ nhận được MOVED.

Chạy:
  python -m tests.experiment_50_rooms
  python -m tests.experiment_50_rooms --rooms 50 --moves 10
"""

from __future__ import annotations

import argparse
import os
import platform
import random
import statistics
import sys
import tempfile
import threading
import time
from pathlib import Path

from client.network import NetworkClient
from server.server import CaroServer
from shared.constants import DEFAULT_CLIENT_HOST, DEFAULT_PORT
from shared.protocol import MessageType


def _drain_until(client: NetworkClient, msg_type: str, timeout: float = 10.0) -> dict:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rem = max(0.05, deadline - time.monotonic())
        msg = client.incoming_queue.get(timeout=rem)
        if msg["type"] == msg_type:
            return msg
    raise TimeoutError(f"Timeout waiting for {msg_type}")


def run_experiment(num_rooms: int = 50, moves_per_room: int = 10) -> int:
    num_clients = num_rooms * 2
    tmp_dir = tempfile.mkdtemp(prefix="caro_exp50_")
    db_path = Path(tmp_dir) / "exp50.db"

    server = CaroServer(
        host="127.0.0.1",
        port=0,
        max_clients=num_clients + 20,
        enable_discovery=False,
        db_path=db_path,
        turn_timeout=60.0,
    )
    server.start(blocking=False)
    port = server.bound_port

    clients: list[NetworkClient] = []
    latencies_ms: list[float] = []
    lat_lock = threading.Lock()
    errors: list[str] = []

    try:
        # 1. Tạo và đăng nhập đồng thời 100 client
        for idx in range(num_clients):
            c = NetworkClient()
            c.connect("127.0.0.1", port, timeout=10.0)
            _drain_until(c, MessageType.WELCOME)
            uname = f"bot_{idx:03d}"
            c.send(MessageType.REGISTER, {"username": uname, "password": "botpass123"})
            _drain_until(c, MessageType.REGISTER_OK)
            c.send(MessageType.LOGIN, {"username": uname, "password": "botpass123"})
            _drain_until(c, MessageType.LOGIN_OK)
            clients.append(c)

        # 2. Tạo 50 bàn và ghép cặp từng đôi (client 2i tạo phòng, client 2i+1 vào phòng)
        pairs: list[tuple[NetworkClient, NetworkClient]] = []
        for r_idx in range(num_rooms):
            cx = clients[r_idx * 2]
            co = clients[r_idx * 2 + 1]
            cx.send(MessageType.CREATE_ROOM, {"room_name": f"ExpRoom_{r_idx}"})
            rs = _drain_until(cx, MessageType.ROOM_STATE)
            while rs["payload"].get("room") is None:
                rs = _drain_until(cx, MessageType.ROOM_STATE)
            room_id = rs["payload"]["room"]["room_id"]
            co.send(MessageType.JOIN_ROOM, {"room_id": room_id})
            _drain_until(cx, MessageType.GAME_START)
            _drain_until(co, MessageType.GAME_START)
            pairs.append((cx, co))

        # 3. Chạy song song 50 bàn đánh luân phiên moves_per_room nước
        start_wall = time.perf_counter()

        def play_room(room_idx: int, cx: NetworkClient, co: NetworkClient) -> None:
            try:
                all_cells = [(r, c) for r in range(15) for c in range(15)]
                random.Random(1000 + room_idx).shuffle(all_cells)
                # Tránh thắng sớm ngẫu nhiên bằng cách chọn ô cách đều hoặc thử đến khi GAME_END
                for step in range(moves_per_room):
                    r, c = all_cells[step]
                    sender, receiver = (cx, co) if step % 2 == 0 else (co, cx)
                    t0 = time.perf_counter()
                    sender.send(MessageType.MOVE, {"row": r, "col": c})
                    _drain_until(receiver, MessageType.MOVED, timeout=10.0)
                    t1 = time.perf_counter()
                    _drain_until(sender, MessageType.MOVED, timeout=10.0)
                    with lat_lock:
                        latencies_ms.append((t1 - t0) * 1000.0)
            except Exception as exc:
                with lat_lock:
                    errors.append(f"Room {room_idx}: {exc}")

        threads = [
            threading.Thread(target=play_room, args=(i, cx, co), daemon=True)
            for i, (cx, co) in enumerate(pairs)
        ]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30.0)

        elapsed = time.perf_counter() - start_wall

        print("=== THÍ NGHIỆM 50 BÀN TỰ CHƠI CÙNG LÚC (100 CLIENT GIẢ LẬP) ===")
        print(f"Hệ điều hành  : {platform.system()} {platform.release()} ({platform.machine()})")
        print(f"Số lõi CPU    : {os.cpu_count()}")
        print(f"Phiên bản Py  : {platform.python_version()}")
        print(f"Mạng sử dụng  : Loopback 127.0.0.1:{port} (TCP)")
        print(f"Quy mô        : {num_rooms} bàn ({num_clients} client)")
        print(f"Số nước đo    : {len(latencies_ms)} nước đi")
        print(f"Tổng thời gian: {elapsed:.3f} s")

        if latencies_ms:
            sorted_lat = sorted(latencies_ms)
            p95_idx = min(len(sorted_lat) - 1, int(0.95 * len(sorted_lat)))
            print(f"Độ trễ Min    : {sorted_lat[0]:.3f} ms")
            print(f"Độ trễ TB     : {statistics.mean(sorted_lat):.3f} ms")
            print(f"Độ trễ P95    : {sorted_lat[p95_idx]:.3f} ms")
            print(f"Độ trễ Max    : {sorted_lat[-1]:.3f} ms")
            print(f"Thông lượng   : {len(latencies_ms) / elapsed:.1f} nước/giây")

        if errors:
            print(f"Lỗi ghi nhận ({len(errors)}): {errors[:5]}")
            return 1
        return 0
    finally:
        for c in clients:
            c.close()
        server.stop()
        try:
            os.remove(db_path)
            os.rmdir(tmp_dir)
        except OSError:
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Thí nghiệm 50 bàn Caro (100 Client) - LTM11")
    parser.add_argument("--rooms", type=int, default=50, help="Số bàn chơi đồng thời (mặc định: 50)")
    parser.add_argument("--moves", type=int, default=10, help="Số nước mỗi bàn (mặc định: 10)")
    args = parser.parse_args()
    return run_experiment(num_rooms=args.rooms, moves_per_room=args.moves)


if __name__ == "__main__":
    sys.exit(main())
