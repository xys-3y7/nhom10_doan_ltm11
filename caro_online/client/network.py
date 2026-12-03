"""
client/network.py
Lớp quản lý kết nối TCP Socket phía Client:
- Chạy luồng đọc riêng, đẩy thông điệp vào Queue để Tkinter đọc qua root.after().
- Hỗ trợ tìm Server trong mạng LAN qua UDP broadcast (--find).
- Hỗ trợ chế độ --selftest để kiểm tra kết nối mạng không cần giao diện đồ họa.
"""

from __future__ import annotations

import argparse
import logging
import queue
import socket
import sys
import threading
import time
from typing import Any

from shared.constants import (
    DEFAULT_CLIENT_HOST,
    DEFAULT_PORT,
    DISCOVERY_MAGIC,
    DISCOVERY_PORT,
    DISCOVERY_REPLY_PREFIX,
    HEARTBEAT_INTERVAL,
    SOCKET_CONNECT_TIMEOUT,
    SOCKET_READ_TIMEOUT,
)
from shared.protocol import MessageBuffer, MessageType, ProtocolError, encode_message

logger = logging.getLogger(__name__)


class NetworkError(Exception):
    """Lỗi kết nối mạng phía Client."""


def discover_server(
    discovery_port: int = DISCOVERY_PORT,
    timeout: float = 2.0,
    retries: int = 2,
) -> tuple[str, int] | None:
    """Tìm Server trong mạng LAN bằng UDP broadcast (DISCOVER -> HERE)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
        sock.settimeout(timeout / max(retries, 1))
        payload = DISCOVERY_MAGIC.encode("utf-8")

        for _ in range(retries):
            try:
                sock.sendto(payload, ("255.255.255.255", discovery_port))
                data, addr = sock.recvfrom(1024)
                text = data.decode("utf-8", errors="ignore").strip()
                if text.startswith(f"{DISCOVERY_REPLY_PREFIX}|"):
                    port_str = text.split("|", 1)[1]
                    return addr[0], int(port_str)
            except (socket.timeout, TimeoutError):
                continue
            except (OSError, ValueError):
                continue
    finally:
        sock.close()
    return None


class NetworkClient:
    """Quản lý kết nối TCP giữa Client và CaroServer."""

    def __init__(self) -> None:
        self._sock: socket.socket | None = None
        self._send_lock = threading.Lock()
        self._close_lock = threading.Lock()
        self._connected = False
        self._buffer = MessageBuffer()

        self.incoming_queue: queue.Queue[dict[str, Any]] = queue.Queue()
        self._recv_thread: threading.Thread | None = None
        self._heartbeat_thread: threading.Thread | None = None
        self._stop_event = threading.Event()

    @property
    def is_connected(self) -> bool:
        return self._connected

    def connect(
        self,
        host: str = DEFAULT_CLIENT_HOST,
        port: int = DEFAULT_PORT,
        timeout: float = SOCKET_CONNECT_TIMEOUT,
    ) -> None:
        """Kết nối tới Server qua TCP Socket với thời gian chờ."""
        if self._connected:
            return

        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        try:
            sock.connect((host, port))
        except ConnectionRefusedError as exc:
            sock.close()
            raise NetworkError(
                f"Không thể kết nối tới {host}:{port} (Server chưa chạy hoặc bị từ chối)."
            ) from exc
        except TimeoutError as exc:
            sock.close()
            raise NetworkError(
                f"Hết thời gian chờ kết nối tới {host}:{port}."
            ) from exc
        except OSError as exc:
            sock.close()
            raise NetworkError(f"Lỗi mạng khi kết nối tới {host}:{port}: {exc}") from exc

        sock.settimeout(SOCKET_READ_TIMEOUT)
        self._sock = sock
        self._connected = True
        self._stop_event.clear()
        self._buffer = MessageBuffer()

        self._recv_thread = threading.Thread(
            target=self._recv_loop,
            name="ClientNetworkRecv",
            daemon=True,
        )
        self._recv_thread.start()

        self._heartbeat_thread = threading.Thread(
            target=self._heartbeat_loop,
            name="ClientHeartbeat",
            daemon=True,
        )
        self._heartbeat_thread.start()

        logger.info("Đã kết nối tới Server %s:%d", host, port)

    def send(self, msg_type: str, payload: dict[str, Any] | None = None) -> bool:
        """Gửi một thông điệp JSON đóng khung tới Server (thread-safe)."""
        if not self._connected or self._sock is None:
            return False
        try:
            packet = encode_message(msg_type, payload)
        except ProtocolError as exc:
            logger.error("Lỗi đóng gói thông điệp %s: %s", msg_type, exc)
            return False

        with self._send_lock:
            if not self._connected or self._sock is None:
                return False
            try:
                self._sock.sendall(packet)
                return True
            except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                logger.warning("Gửi dữ liệu thất bại: %s", exc)
                self._handle_disconnect(f"Mất kết nối khi gửi dữ liệu: {exc}")
                return False

    def _recv_loop(self) -> None:
        """Luồng nền liên tục nhận dữ liệu và đẩy thông điệp hoàn chỉnh vào Queue."""
        assert self._sock is not None
        while self._connected and not self._stop_event.is_set():
            try:
                chunk = self._sock.recv(4096)
            except socket.timeout:
                continue
            except ConnectionResetError:
                self._handle_disconnect("Kết nối bị đặt lại bởi Server.")
                break
            except OSError as exc:
                if self._connected:
                    self._handle_disconnect(f"Lỗi socket khi nhận dữ liệu: {exc}")
                break

            if not chunk:
                self._handle_disconnect("Server đã đóng kết nối.")
                break

            try:
                messages = self._buffer.feed(chunk)
            except ProtocolError as exc:
                self._handle_disconnect(f"Dữ liệu từ Server không hợp lệ: {exc}")
                break

            for msg in messages:
                self.incoming_queue.put(msg)

    def _heartbeat_loop(self) -> None:
        """Gửi PING định kỳ để giữ kết nối và phát hiện rớt mạng."""
        while self._connected and not self._stop_event.wait(HEARTBEAT_INTERVAL):
            self.send(MessageType.PING, {"ts": time.time()})

    def _handle_disconnect(self, reason: str) -> None:
        """Đóng socket và đẩy sự kiện DISCONNECTED vào Queue đúng một lần."""
        with self._close_lock:
            if not self._connected:
                return
            self._connected = False
            self._stop_event.set()
            if self._sock is not None:
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None

        self.incoming_queue.put(
            {"type": "_LOCAL_DISCONNECTED", "payload": {"reason": reason}}
        )

    def close(self) -> None:
        """Đóng kết nối chủ động từ phía Client (gửi QUIT trước khi đóng)."""
        if self._connected:
            try:
                self.send(MessageType.QUIT, {})
            except Exception:
                pass
        with self._close_lock:
            self._connected = False
            self._stop_event.set()
            if self._sock is not None:
                try:
                    self._sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    self._sock.close()
                except OSError:
                    pass
                self._sock = None


def run_selftest(host: str, port: int) -> int:
    """Chạy kiểm thử kết nối mạng không cần giao diện (--selftest)."""
    client = NetworkClient()
    try:
        client.connect(host, port)
        welcome = client.incoming_queue.get(timeout=3.0)
        if welcome.get("type") != MessageType.WELCOME:
            print(f"SAI: Không nhận được WELCOME, nhận được {welcome}")
            return 1

        client.send(MessageType.PING, {"ts": time.time()})
        pong = client.incoming_queue.get(timeout=3.0)
        if pong.get("type") != MessageType.PONG:
            print(f"SAI: Không nhận được PONG, nhận được {pong}")
            return 1

        print(f"Đạt: Kết nối tới {host}:{port}, WELCOME + PING/PONG thành công.")
        return 0
    except (NetworkError, queue.Empty) as exc:
        print(f"SAI: {exc}")
        return 1
    finally:
        client.close()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(threadName)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    parser = argparse.ArgumentParser(description="Caro Online Network Client")
    parser.add_argument("--host", default=DEFAULT_CLIENT_HOST, help="IP Server (mặc định: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Cổng Server (mặc định: {DEFAULT_PORT})")
    parser.add_argument("--find", action="store_true", help="Tìm Server trong mạng LAN qua UDP broadcast")
    parser.add_argument("--selftest", action="store_true", help="Kiểm thử phần mạng không cần màn hình")
    args = parser.parse_args()

    host, port = args.host, args.port
    if args.find:
        found = discover_server()
        if found:
            host, port = found
            print(f"Tìm thấy Server tại {host}:{port}")
        else:
            print("Không tìm thấy Server trong mạng LAN.")
            if not args.selftest:
                sys.exit(1)

    if args.selftest:
        sys.exit(run_selftest(host, port))


if __name__ == "__main__":
    main()
