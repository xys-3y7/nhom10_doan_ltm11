"""
server/client_handler.py
Xử lý kết nối của từng Client trên luồng riêng:
- Luồng đọc: nhận byte, cắt thông điệp bằng MessageBuffer, kiểm tra hợp lệ và định tuyến.
- Luồng ghi: lấy thông điệp từ Queue và gửi ra socket (tránh nghẽn các Client khác).
- Đóng phiên đúng một lần khi Client thoát hoặc mất kết nối đột ngột.
"""

from __future__ import annotations

import logging
import queue
import socket
import threading
import time
from typing import TYPE_CHECKING, Any

from shared.constants import (
    CLIENT_SEND_QUEUE_SIZE,
    ERR_INVALID_FORMAT,
    ERR_UNKNOWN_CMD,
    HEARTBEAT_TIMEOUT,
    SOCKET_READ_TIMEOUT,
)
from shared.protocol import MessageBuffer, MessageType, ProtocolError, encode_message

if TYPE_CHECKING:
    from server.server import CaroServer

logger = logging.getLogger(__name__)


class ClientHandler:
    """Đại diện cho một phiên kết nối TCP của Client trên Server."""

    def __init__(
        self,
        server: CaroServer,
        sock: socket.socket,
        addr: tuple[str, int],
        client_id: int,
    ) -> None:
        self.server = server
        self.sock = sock
        self.addr = addr
        self.client_id = client_id
        self.username: str | None = None

        self._send_queue: queue.Queue[bytes | None] = queue.Queue(
            maxsize=CLIENT_SEND_QUEUE_SIZE
        )
        self._buffer = MessageBuffer()
        self._close_lock = threading.Lock()
        self._closed = False
        self._last_seen = time.monotonic()

        self._reader_thread = threading.Thread(
            target=self._read_loop,
            name=f"ClientRead-{client_id}",
            daemon=True,
        )
        self._writer_thread = threading.Thread(
            target=self._write_loop,
            name=f"ClientWrite-{client_id}",
            daemon=True,
        )

    def start(self) -> None:
        """Khởi động luồng đọc và luồng ghi cho Client."""
        self.sock.settimeout(SOCKET_READ_TIMEOUT)
        self._writer_thread.start()
        self._reader_thread.start()

    @property
    def is_closed(self) -> bool:
        return self._closed

    def send(self, msg_type: str, payload: dict[str, Any] | None = None) -> bool:
        """Đưa thông điệp vào hàng đợi gửi. Cắt Client nếu hàng đợi đầy (đọc quá chậm)."""
        if self._closed:
            return False
        try:
            packet = encode_message(msg_type, payload)
        except ProtocolError as exc:
            logger.error("Lỗi đóng gói thông điệp gửi tới %s: %s", self.addr, exc)
            return False

        try:
            self._send_queue.put_nowait(packet)
            return True
        except queue.Full:
            logger.warning(
                "Client %s (%s) đọc quá chậm, hàng đợi đầy -> ngắt kết nối.",
                self.client_id,
                self.addr,
            )
            self.close(reason="Slow consumer")
            return False

    def send_error(self, code: str, message: str) -> None:
        """Gửi thông điệp lỗi chuẩn tới Client."""
        self.send(MessageType.ERROR, {"code": code, "message": message})

    def _read_loop(self) -> None:
        """Vòng lặp đọc dữ liệu từ TCP socket và xử lý từng thông điệp."""
        disconnect_reason = "Client closed connection"
        try:
            self.send(
                MessageType.WELCOME,
                {
                    "client_id": self.client_id,
                    "message": "Kết nối thành công tới máy chủ Caro LTM11.",
                },
            )
            while not self._closed:
                try:
                    chunk = self.sock.recv(4096)
                except socket.timeout:
                    if time.monotonic() - self._last_seen > HEARTBEAT_TIMEOUT:
                        disconnect_reason = "Heartbeat timeout"
                        logger.warning(
                            "Client %s (%s) quá thời gian chờ nhịp tim.",
                            self.client_id,
                            self.addr,
                        )
                        break
                    continue
                except (ConnectionResetError, ConnectionAbortedError, OSError) as exc:
                    disconnect_reason = f"Socket error: {exc}"
                    break

                if not chunk:
                    disconnect_reason = "EOF from client"
                    break

                self._last_seen = time.monotonic()

                try:
                    messages = self._buffer.feed(chunk)
                except ProtocolError as exc:
                    logger.warning(
                        "Dữ liệu không hợp lệ từ Client %s (%s): %s",
                        self.client_id,
                        self.addr,
                        exc,
                    )
                    self.send_error(ERR_INVALID_FORMAT, str(exc))
                    disconnect_reason = f"Protocol violation: {exc}"
                    break

                for msg in messages:
                    if self._closed:
                        break
                    self._dispatch_message(msg)
        except Exception as exc:
            logger.exception("Lỗi không mong đợi ở Client %s: %s", self.client_id, exc)
            disconnect_reason = f"Internal error: {exc}"
        finally:
            self.close(reason=disconnect_reason)

    def _write_loop(self) -> None:
        """Vòng lặp lấy gói tin từ hàng đợi và gửi qua socket."""
        try:
            while True:
                packet = self._send_queue.get()
                if packet is None:
                    break
                try:
                    self.sock.sendall(packet)
                except (BrokenPipeError, ConnectionResetError, OSError) as exc:
                    logger.debug(
                        "Không thể gửi tới Client %s (%s): %s",
                        self.client_id,
                        self.addr,
                        exc,
                    )
                    self.close(reason="Send failed")
                    break
        except Exception as exc:
            logger.exception("Lỗi luồng ghi Client %s: %s", self.client_id, exc)
            self.close(reason="Writer error")

    def _dispatch_message(self, msg: dict[str, Any]) -> None:
        """Định tuyến thông điệp nhận được tới bộ xử lý tương ứng."""
        msg_type = msg["type"]
        payload = msg["payload"]

        if msg_type == MessageType.PING:
            self.send(MessageType.PONG, dict(payload))
            return

        if msg_type == MessageType.QUIT:
            logger.info("Client %s (%s) gửi QUIT.", self.client_id, self.addr)
            self.close(reason="Client QUIT")
            return

        # Các lệnh nghiệp vụ sẽ được gắn thêm ở các giai đoạn tiếp theo
        handled = self.server.route_message(self, msg_type, payload)
        if not handled:
            self.send_error(
                ERR_UNKNOWN_CMD,
                f"Lệnh không được hỗ trợ hoặc chưa sẵn sàng: {msg_type}",
            )

    def close(self, reason: str = "") -> None:
        """Đóng kết nối và dọn dẹp phiên đúng một lần (thread-safe)."""
        with self._close_lock:
            if self._closed:
                return
            self._closed = True

        # Báo hiệu cho luồng ghi dừng lại
        try:
            self._send_queue.put_nowait(None)
        except queue.Full:
            try:
                self._send_queue.get_nowait()
                self._send_queue.put_nowait(None)
            except queue.Empty:
                pass

        try:
            self.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.sock.close()
        except OSError:
            pass

        self.server.unregister_client(self, reason=reason)
