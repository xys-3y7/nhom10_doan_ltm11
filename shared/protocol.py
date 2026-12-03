"""
shared/protocol.py
Giao thức đóng khung TCP (4-byte Big-Endian length-prefixed JSON) và kiểm tra hợp lệ dữ liệu.
Không giả định mỗi lần recv() nhận đúng một thông điệp.
"""

from __future__ import annotations

import json
import re
import socket
import struct
from typing import Any

from shared.constants import MAX_MESSAGE_SIZE

HEADER_STRUCT = struct.Struct("!I")
HEADER_SIZE = HEADER_STRUCT.size  # 4 bytes

_USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,20}$")
_FORBIDDEN_CHARS = ("|", "\n", "\r", "\x00")


class ProtocolError(Exception):
    """Lỗi khi đóng gói, giải mã hoặc kiểm tra tính hợp lệ của thông điệp."""


class MessageType:
    """Các loại thông điệp chuẩn giữa Client và Server."""

    # Hệ thống / Kết nối
    WELCOME = "WELCOME"
    PING = "PING"
    PONG = "PONG"
    QUIT = "QUIT"
    ERROR = "ERROR"
    SERVER_SHUTDOWN = "SERVER_SHUTDOWN"

    # Tài khoản
    REGISTER = "REGISTER"
    REGISTER_OK = "REGISTER_OK"
    LOGIN = "LOGIN"
    LOGIN_OK = "LOGIN_OK"
    LOGOUT = "LOGOUT"

    # Phòng chờ & Ghép cặp
    LOBBY_STATE = "LOBBY_STATE"
    GET_LOBBY = "GET_LOBBY"
    CREATE_ROOM = "CREATE_ROOM"
    JOIN_ROOM = "JOIN_ROOM"
    WATCH_ROOM = "WATCH_ROOM"
    LEAVE_ROOM = "LEAVE_ROOM"
    ROOM_STATE = "ROOM_STATE"
    INVITE = "INVITE"
    INVITE_RECEIVED = "INVITE_RECEIVED"
    INVITE_ACCEPT = "INVITE_ACCEPT"
    INVITE_DECLINE = "INVITE_DECLINE"
    QUICK_MATCH = "QUICK_MATCH"
    CANCEL_QUICK_MATCH = "CANCEL_QUICK_MATCH"

    # Trò chơi Caro
    GAME_START = "GAME_START"
    MOVE = "MOVE"
    MOVED = "MOVED"
    DRAW_OFFER = "DRAW_OFFER"
    DRAW_RESPONSE = "DRAW_RESPONSE"
    RESIGN = "RESIGN"
    REMATCH_REQUEST = "REMATCH_REQUEST"
    GAME_END = "GAME_END"
    PLAYER_DISCONNECTED = "PLAYER_DISCONNECTED"
    PLAYER_RECONNECTED = "PLAYER_RECONNECTED"

    # Chat
    CHAT_SEND = "CHAT_SEND"
    CHAT_MSG = "CHAT_MSG"

    # Bảng xếp hạng
    GET_RANKING = "GET_RANKING"
    RANKING_DATA = "RANKING_DATA"


def validate_username(username: Any) -> str:
    """Kiểm tra tên tài khoản hợp lệ (3-20 ký tự, không chứa ký tự cấm)."""
    if not isinstance(username, str):
        raise ProtocolError("Tên tài khoản phải là chuỗi.")
    clean = username.strip()
    if not _USERNAME_RE.match(clean):
        raise ProtocolError(
            "Tên tài khoản dài 3-20 ký tự, chỉ gồm chữ, số và '.', '_', '-'."
        )
    return clean


def sanitize_text(text: Any, max_len: int = 300) -> str:
    """Làm sạch văn bản nhận từ mạng, loại bỏ ký tự điều khiển nguy hiểm."""
    if not isinstance(text, str):
        raise ProtocolError("Nội dung văn bản không hợp lệ.")
    cleaned = text.replace("\x00", "").replace("\r", " ").replace("\n", " ").strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[:max_len]
    return cleaned


def contains_forbidden_chars(value: str) -> bool:
    """Kiểm tra chuỗi có chứa ký tự phân tách hoặc điều khiển cấm hay không."""
    return any(ch in value for ch in _FORBIDDEN_CHARS)


def encode_message(msg_type: str, payload: dict[str, Any] | None = None) -> bytes:
    """Đóng gói thông điệp thành [4-byte length][UTF-8 JSON]."""
    if not isinstance(msg_type, str) or not msg_type:
        raise ProtocolError("Loại thông điệp không hợp lệ.")
    body_obj = {
        "type": msg_type,
        "payload": payload if payload is not None else {},
    }
    raw = json.dumps(body_obj, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(raw) > MAX_MESSAGE_SIZE:
        raise ProtocolError(f"Thông điệp vượt quá giới hạn {MAX_MESSAGE_SIZE} bytes.")
    return HEADER_STRUCT.pack(len(raw)) + raw


def send_message(sock: socket.socket, msg_type: str, payload: dict[str, Any] | None = None) -> None:
    """Gửi trọn vẹn một thông điệp qua TCP socket."""
    packet = encode_message(msg_type, payload)
    sock.sendall(packet)


def parse_message(raw_bytes: bytes) -> dict[str, Any]:
    """Giải mã UTF-8 JSON và kiểm tra cấu trúc thông điệp cơ bản."""
    try:
        text = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ProtocolError("Dữ liệu UTF-8 không hợp lệ.") from exc

    try:
        obj = json.loads(text)
    except json.JSONDecodeError as exc:
        raise ProtocolError("Dữ liệu JSON không hợp lệ.") from exc

    if not isinstance(obj, dict):
        raise ProtocolError("Thông điệp phải là JSON object.")

    msg_type = obj.get("type")
    payload = obj.get("payload", {})
    if not isinstance(msg_type, str) or not msg_type or len(msg_type) > 64:
        raise ProtocolError("Trường 'type' không hợp lệ.")
    if not isinstance(payload, dict):
        raise ProtocolError("Trường 'payload' phải là JSON object.")

    return {"type": msg_type, "payload": payload}


class MessageBuffer:
    """
    Bộ đệm cắt thông điệp TCP theo tiền tố độ dài 4-byte (!I).
    Đảm bảo tách đúng thông điệp dù recv() bị dính gói hoặc cắt gói.
    """

    def __init__(self, max_message_size: int = MAX_MESSAGE_SIZE) -> None:
        self._buf = bytearray()
        self._max_size = max_message_size

    def feed(self, data: bytes) -> list[dict[str, Any]]:
        """Nạp thêm byte vừa nhận và trả về danh sách các thông điệp hoàn chỉnh."""
        if not data:
            return []
        self._buf.extend(data)
        messages: list[dict[str, Any]] = []

        while len(self._buf) >= HEADER_SIZE:
            (length,) = HEADER_STRUCT.unpack_from(self._buf, 0)
            if length == 0 or length > self._max_size:
                raise ProtocolError(f"Độ dài thông điệp không hợp lệ: {length} bytes.")

            total_len = HEADER_SIZE + length
            if len(self._buf) < total_len:
                break

            raw_payload = bytes(self._buf[HEADER_SIZE:total_len])
            del self._buf[:total_len]
            messages.append(parse_message(raw_payload))

        return messages
