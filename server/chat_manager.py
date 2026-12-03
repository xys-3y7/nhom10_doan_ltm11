"""
server/chat_manager.py
Quản lý hệ thống trò chuyện (Chat) theo từng phòng chơi và phòng chờ (Lobby).
Đảm bảo tin nhắn của phòng này không gửi sang phòng khác.
"""

from __future__ import annotations

import threading
from collections import deque
from datetime import datetime
from typing import Any

from shared.protocol import ProtocolError, sanitize_text

MAX_CHANNEL_HISTORY = 50


class ChatManager:
    """Quản lý lịch sử và định dạng tin nhắn theo kênh (LOBBY hoặc room_id)."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._channels: dict[str, deque[dict[str, Any]]] = {}

    def add_message(self, channel: str, sender: str, raw_text: Any) -> dict[str, Any]:
        """Kiểm tra, làm sạch và lưu tin nhắn mới vào kênh tương ứng."""
        clean = sanitize_text(raw_text, max_len=300)
        if not clean:
            raise ProtocolError("Nội dung tin nhắn không được để trống.")

        msg = {
            "channel": channel,
            "sender": sender,
            "text": clean,
            "time": datetime.now().strftime("%H:%M:%S"),
        }
        with self._lock:
            buf = self._channels.setdefault(channel, deque(maxlen=MAX_CHANNEL_HISTORY))
            buf.append(msg)
        return msg

    def get_history(self, channel: str) -> list[dict[str, Any]]:
        with self._lock:
            buf = self._channels.get(channel)
            return list(buf) if buf else []

    def clear_channel(self, channel: str) -> None:
        with self._lock:
            self._channels.pop(channel, None)
