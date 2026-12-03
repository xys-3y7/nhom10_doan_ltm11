"""
server/server.py
Máy chủ TCP đa luồng cho game Caro Online (Đề tài LTM11 - Nhóm 10).
- Nhận --host, --port (mặc định 9010), --max-client (mặc định 200).
- Hỗ trợ tìm server trong LAN qua UDP broadcast (cổng 8010).
- Hỗ trợ dừng gọn bằng Ctrl+C và thông báo tới toàn bộ Client đang kết nối.
"""

from __future__ import annotations

import argparse
import logging
import signal
import socket
import sys
import threading
from pathlib import Path
from typing import Any

from server.chat_manager import ChatManager
from server.client_handler import ClientHandler
from server.database import DEFAULT_DB_PATH, Database
from server.game_manager import GameError, GameManager, GameSession
from server.lobby_manager import LobbyError, LobbyManager
from server.ranking_manager import RankingManager
from server.room_manager import Room, RoomManager
from shared.constants import (
    DEFAULT_PORT,
    DEFAULT_SERVER_HOST,
    DISCOVERY_MAGIC,
    DISCOVERY_PORT,
    DISCOVERY_REPLY_PREFIX,
    ERR_ALREADY_LOGGED_IN,
    ERR_AUTH_FAILED,
    ERR_INVALID_FORMAT,
    ERR_INVALID_STATE,
    ERR_NOT_AUTHENTICATED,
    ERR_SERVER_FULL,
    ERR_USERNAME_EXISTS,
    MAX_DEFAULT_CLIENTS,
    RECONNECT_GRACE_SECONDS,
    TURN_TIMEOUT_SECONDS,
)
from shared.protocol import (
    MessageType,
    ProtocolError,
    contains_forbidden_chars,
    sanitize_text,
    send_message,
    validate_username,
)

logger = logging.getLogger(__name__)


class CaroServer:
    """Máy chủ trung tâm quản lý kết nối TCP, UDP Discovery và định tuyến nghiệp vụ."""

    def __init__(
        self,
        host: str = DEFAULT_SERVER_HOST,
        port: int = DEFAULT_PORT,
        max_clients: int = MAX_DEFAULT_CLIENTS,
        enable_discovery: bool = True,
        discovery_port: int = DISCOVERY_PORT,
        db_path: str | Path = DEFAULT_DB_PATH,
        turn_timeout: float = TURN_TIMEOUT_SECONDS,
        reconnect_grace: float = RECONNECT_GRACE_SECONDS,
    ) -> None:
        self.host = host
        self.port = port
        self.max_clients = max_clients
        self.enable_discovery = enable_discovery
        self.discovery_port = discovery_port

        self.db = Database(db_path=db_path)
        self.room_manager = RoomManager()
        self.lobby_manager = LobbyManager(self.room_manager)
        self.chat_manager = ChatManager()
        self.ranking_manager = RankingManager(self.db)
        self.game_manager = GameManager(
            default_turn_timeout=turn_timeout,
            default_reconnect_grace=reconnect_grace,
        )

        self._server_sock: socket.socket | None = None
        self._discovery_sock: socket.socket | None = None
        self._running = False
        self._stop_event = threading.Event()

        self._clients_lock = threading.RLock()
        self._clients: dict[int, ClientHandler] = {}
        self._active_sessions: dict[str, ClientHandler] = {}
        self._next_client_id = 1

    @property
    def bound_port(self) -> int:
        """Trả về cổng TCP thực tế đang lắng nghe."""
        if self._server_sock is None:
            return self.port
        return self._server_sock.getsockname()[1]

    @property
    def client_count(self) -> int:
        with self._clients_lock:
            return len(self._clients)

    def start(self, blocking: bool = True) -> None:
        """Khởi động TCP Server (và UDP Discovery nếu bật)."""
        self._server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._server_sock.bind((self.host, self.port))
        self._server_sock.listen(128)
        self._server_sock.settimeout(1.0)

        self._running = True
        self._stop_event.clear()

        logger.info(
            "Server đang lắng nghe TCP tại %s:%d (tối đa %d client).",
            self.host,
            self.bound_port,
            self.max_clients,
        )

        if self.enable_discovery:
            t_disc = threading.Thread(
                target=self._discovery_loop,
                name="UDPDiscovery",
                daemon=True,
            )
            t_disc.start()

        t_timer = threading.Thread(
            target=self._game_timer_loop,
            name="GameTimer",
            daemon=True,
        )
        t_timer.start()

        if blocking:
            self._accept_loop()
        else:
            t_acc = threading.Thread(
                target=self._accept_loop,
                name="TCPAccept",
                daemon=True,
            )
            t_acc.start()

    def _accept_loop(self) -> None:
        """Vòng lặp chấp nhận kết nối TCP mới từ Client."""
        assert self._server_sock is not None
        while self._running and not self._stop_event.is_set():
            try:
                client_sock, addr = self._server_sock.accept()
            except socket.timeout:
                continue
            except OSError:
                if self._running:
                    logger.exception("Lỗi accept socket.")
                break

            with self._clients_lock:
                if len(self._clients) >= self.max_clients:
                    logger.warning(
                        "Từ chối kết nối từ %s: Server đã đầy (%d/%d).",
                        addr,
                        len(self._clients),
                        self.max_clients,
                    )
                    try:
                        client_sock.settimeout(2.0)
                        send_message(
                            client_sock,
                            MessageType.ERROR,
                            {
                                "code": ERR_SERVER_FULL,
                                "message": "Máy chủ đã đạt giới hạn kết nối.",
                            },
                        )
                    except OSError:
                        pass
                    finally:
                        client_sock.close()
                    continue

                client_id = self._next_client_id
                self._next_client_id += 1
                handler = ClientHandler(self, client_sock, addr, client_id)
                self._clients[client_id] = handler

            logger.info("Client mới #%d kết nối từ %s:%d", client_id, addr[0], addr[1])
            handler.start()

    def _discovery_loop(self) -> None:
        """Lắng nghe gói tin UDP DISCOVER trong LAN và phản hồi HERE kèm cổng TCP."""
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            sock.bind(("", self.discovery_port))
            sock.settimeout(1.0)
            self._discovery_sock = sock
            logger.info("UDP Discovery đang lắng nghe tại cổng %d.", self.discovery_port)
        except OSError as exc:
            logger.warning("Không thể mở UDP Discovery trên cổng %d: %s", self.discovery_port, exc)
            return

        while self._running and not self._stop_event.is_set():
            try:
                data, addr = sock.recvfrom(1024)
            except socket.timeout:
                continue
            except OSError:
                break

            text = data.decode("utf-8", errors="ignore").strip()
            if text == DISCOVERY_MAGIC:
                reply = f"{DISCOVERY_REPLY_PREFIX}|{self.bound_port}".encode("utf-8")
                try:
                    sock.sendto(reply, addr)
                except OSError:
                    pass

    def route_message(
        self, client: ClientHandler, msg_type: str, payload: dict[str, Any]
    ) -> bool:
        """Định tuyến các thông điệp nghiệp vụ từ Client."""
        if msg_type == MessageType.REGISTER:
            self._handle_register(client, payload)
            return True

        if msg_type == MessageType.LOGIN:
            self._handle_login(client, payload)
            return True

        if msg_type == MessageType.LOGOUT:
            self._handle_logout(client)
            return True

        if client.username is None:
            client.send_error(
                ERR_NOT_AUTHENTICATED,
                "Bạn cần đăng nhập trước khi thực hiện thao tác này.",
            )
            return True

        username = client.username
        if msg_type == MessageType.GET_LOBBY:
            client.send(MessageType.LOBBY_STATE, self.lobby_manager.get_lobby_snapshot())
            return True

        if msg_type == MessageType.CREATE_ROOM:
            self._handle_create_room(client, username, payload)
            return True

        if msg_type == MessageType.JOIN_ROOM:
            self._handle_join_room(client, username, payload)
            return True

        if msg_type == MessageType.WATCH_ROOM:
            self._handle_watch_room(client, username, payload)
            return True

        if msg_type == MessageType.LEAVE_ROOM:
            self._handle_leave_room(client, username)
            return True

        if msg_type == MessageType.QUICK_MATCH:
            self._handle_quick_match(client, username)
            return True

        if msg_type == MessageType.CANCEL_QUICK_MATCH:
            self.lobby_manager.cancel_quick_match(username)
            self._broadcast_lobby()
            return True

        if msg_type == MessageType.INVITE:
            self._handle_invite(client, username, payload)
            return True

        if msg_type == MessageType.INVITE_ACCEPT:
            self._handle_invite_accept(client, username, payload)
            return True

        if msg_type == MessageType.INVITE_DECLINE:
            self._handle_invite_decline(client, username, payload)
            return True

        if msg_type == MessageType.MOVE:
            self._handle_move(client, username, payload)
            return True

        if msg_type == MessageType.DRAW_OFFER:
            self._handle_draw_offer(client, username)
            return True

        if msg_type == MessageType.DRAW_RESPONSE:
            self._handle_draw_response(client, username, payload)
            return True

        if msg_type == MessageType.RESIGN:
            self._handle_resign(client, username)
            return True

        if msg_type == MessageType.REMATCH_REQUEST:
            self._handle_rematch(client, username)
            return True

        if msg_type == MessageType.CHAT_SEND:
            self._handle_chat_send(client, username, payload)
            return True

        if msg_type == MessageType.GET_RANKING:
            client.send(MessageType.RANKING_DATA, self.ranking_manager.get_ranking_data())
            return True

        return False

    def _validate_credentials(self, payload: dict[str, Any]) -> tuple[str, str]:
        """Kiểm tra định dạng tên tài khoản và mật khẩu."""
        username = validate_username(payload.get("username"))
        password = payload.get("password")
        if not isinstance(password, str) or len(password) < 4 or len(password) > 64:
            raise ProtocolError("Mật khẩu phải từ 4 đến 64 ký tự.")
        if contains_forbidden_chars(password):
            raise ProtocolError("Mật khẩu chứa ký tự không hợp lệ.")
        return username, password

    def _handle_register(self, client: ClientHandler, payload: dict[str, Any]) -> None:
        try:
            username, password = self._validate_credentials(payload)
        except ProtocolError as exc:
            client.send_error(ERR_INVALID_FORMAT, str(exc))
            return

        ok, msg = self.db.create_user(username, password)
        if ok:
            logger.info("Tài khoản mới được đăng ký: %s (Client #%d)", username, client.client_id)
            client.send(MessageType.REGISTER_OK, {"username": username, "message": msg})
        else:
            client.send_error(ERR_USERNAME_EXISTS, msg)

    def _handle_login(self, client: ClientHandler, payload: dict[str, Any]) -> None:
        if client.username is not None:
            client.send_error(
                ERR_ALREADY_LOGGED_IN,
                f"Phiên hiện tại đã đăng nhập với tài khoản '{client.username}'.",
            )
            return

        try:
            username, password = self._validate_credentials(payload)
        except ProtocolError as exc:
            client.send_error(ERR_INVALID_FORMAT, str(exc))
            return

        user = self.db.authenticate_user(username, password)
        if user is None:
            client.send_error(ERR_AUTH_FAILED, "Tên tài khoản hoặc mật khẩu không đúng.")
            return

        reconnected = self.game_manager.mark_reconnected(username)
        reconnect_room_id = reconnected[0] if reconnected else None

        with self._clients_lock:
            existing = self._active_sessions.get(username)
            if existing is not None and not existing.is_closed:
                client.send_error(
                    ERR_ALREADY_LOGGED_IN,
                    "Tài khoản này đang đăng nhập ở một thiết bị khác.",
                )
                return
            self._active_sessions[username] = client
            client.username = username
            self.lobby_manager.player_online(username, user["score"], room_id=reconnect_room_id)

        logger.info("Người dùng '%s' đăng nhập thành công (Client #%d).", username, client.client_id)
        client.send(MessageType.LOGIN_OK, {"user": user})
        if reconnected is not None:
            room_id, session = reconnected
            room = self.room_manager.get_room(room_id)
            if room is not None:
                for member in room.members():
                    if member != username:
                        self._send_to_user(
                            member,
                            MessageType.PLAYER_RECONNECTED,
                            {"username": username, "room_id": room_id},
                        )
                client.send(MessageType.ROOM_STATE, {"room": room.to_detail()})
                client.send(
                    MessageType.GAME_START,
                    {"room": room.to_detail(), "game": session.to_state_dict()},
                )
        self._broadcast_lobby()

    def _handle_logout(self, client: ClientHandler) -> None:
        uname: str | None = None
        with self._clients_lock:
            if client.username is not None:
                uname = client.username
                self._active_sessions.pop(uname, None)
                logger.info("Người dùng '%s' đã đăng xuất.", uname)
                client.username = None
        if uname is not None:
            self._cleanup_user_lobby_state(uname, allow_reconnect_grace=False)
        client.send(MessageType.LOGOUT, {"message": "Đã đăng xuất thành công."})
        if uname is not None:
            self._broadcast_lobby()

    def _send_to_user(self, username: str, msg_type: str, payload: dict[str, Any]) -> None:
        with self._clients_lock:
            target = self._active_sessions.get(username)
        if target is not None and not target.is_closed:
            target.send(msg_type, payload)

    def _broadcast_lobby(self) -> None:
        snapshot = self.lobby_manager.get_lobby_snapshot()
        with self._clients_lock:
            sessions = list(self._active_sessions.values())
        for sess in sessions:
            if not sess.is_closed:
                sess.send(MessageType.LOBBY_STATE, snapshot)

    def _broadcast_room(self, room: Room) -> None:
        detail = room.to_detail()
        for member in room.members():
            self._send_to_user(member, MessageType.ROOM_STATE, {"room": detail})

    def _cleanup_user_lobby_state(
        self, username: str, allow_reconnect_grace: bool = True
    ) -> None:
        if allow_reconnect_grace:
            cur_room = self.room_manager.get_user_room(username)
            if cur_room is not None:
                session = self.game_manager.mark_disconnected(cur_room.room_id, username)
                if session is not None:
                    self.lobby_manager.player_soft_disconnect(username)
                    for member in cur_room.members():
                        if member != username:
                            self._send_to_user(
                                member,
                                MessageType.PLAYER_DISCONNECTED,
                                {
                                    "username": username,
                                    "room_id": cur_room.room_id,
                                    "grace_seconds": self.game_manager.default_reconnect_grace,
                                },
                            )
                    return

        cur_room = self.room_manager.get_user_room(username)
        if cur_room is not None:
            try:
                ended_session = self.game_manager.resign(cur_room.room_id, username)
                self._broadcast_game_end(cur_room, ended_session)
            except GameError:
                pass

        room, _role_left, displaced = self.lobby_manager.player_offline(username)
        if room is not None:
            self._broadcast_room(room)
        for spec in displaced:
            self._send_to_user(
                spec,
                MessageType.ROOM_STATE,
                {"room": None, "reason": "Phòng đã đóng vì người chơi đã thoát."},
            )

    def _start_room_game(self, room: Room) -> None:
        if not room.player_x or not room.player_o:
            return
        room.status = "PLAYING"
        session = self.game_manager.start_game(room.room_id, room.player_x, room.player_o)
        payload = {"room": room.to_detail(), "game": session.to_state_dict()}
        for member in room.members():
            self._send_to_user(member, MessageType.GAME_START, payload)

    def _broadcast_game_end(self, room: Room, session: GameSession) -> None:
        room.status = "FINISHED"
        updated_scores = self.ranking_manager.record_game_result(session)
        for uname, stats in updated_scores.items():
            self.lobby_manager.update_player_score(uname, stats["score"])

        payload = {
            "room_id": room.room_id,
            "winner": session.board.winner,
            "winner_name": session.winner_name,
            "end_reason": session.end_reason,
            "winning_cells": [list(c) for c in session.board.winning_cells],
            "updated_scores": updated_scores,
        }
        for member in room.members():
            self._send_to_user(member, MessageType.GAME_END, payload)

    def _handle_chat_send(
        self, client: ClientHandler, username: str, payload: dict[str, Any]
    ) -> None:
        channel = payload.get("channel", "ROOM")
        raw_text = payload.get("text", "")

        if channel == "LOBBY":
            try:
                msg = self.chat_manager.add_message("LOBBY", username, raw_text)
            except ProtocolError as exc:
                client.send_error(ERR_INVALID_FORMAT, str(exc))
                return
            with self._clients_lock:
                sessions = list(self._active_sessions.values())
            for sess in sessions:
                if not sess.is_closed:
                    sess.send(MessageType.CHAT_MSG, msg)
            return

        room = self.room_manager.get_user_room(username)
        if room is None:
            client.send_error(ERR_INVALID_STATE, "Bạn không ở trong phòng nào để chat.")
            return
        try:
            msg = self.chat_manager.add_message(room.room_id, username, raw_text)
        except ProtocolError as exc:
            client.send_error(ERR_INVALID_FORMAT, str(exc))
            return
        for member in room.members():
            self._send_to_user(member, MessageType.CHAT_MSG, msg)

    def _handle_create_room(
        self, client: ClientHandler, username: str, payload: dict[str, Any]
    ) -> None:
        raw_name = payload.get("room_name")
        room_name: str | None = None
        if raw_name is not None:
            try:
                room_name = sanitize_text(str(raw_name), max_len=40) or None
            except ProtocolError:
                room_name = None
        try:
            room = self.lobby_manager.create_room(username, room_name=room_name)
        except LobbyError as exc:
            client.send_error(ERR_INVALID_STATE, str(exc))
            return
        self._broadcast_room(room)
        self._broadcast_lobby()

    def _handle_join_room(
        self, client: ClientHandler, username: str, payload: dict[str, Any]
    ) -> None:
        room_id = payload.get("room_id")
        if not isinstance(room_id, str) or not room_id:
            client.send_error(ERR_INVALID_FORMAT, "Thiếu mã phòng (room_id).")
            return
        try:
            room = self.lobby_manager.join_room(username, room_id)
        except LobbyError as exc:
            client.send_error(ERR_INVALID_STATE, str(exc))
            return
        self._broadcast_room(room)
        if room.player_count == 2:
            self._start_room_game(room)
        self._broadcast_lobby()

    def _handle_watch_room(
        self, client: ClientHandler, username: str, payload: dict[str, Any]
    ) -> None:
        room_id = payload.get("room_id")
        if not isinstance(room_id, str) or not room_id:
            client.send_error(ERR_INVALID_FORMAT, "Thiếu mã phòng (room_id).")
            return
        try:
            room = self.lobby_manager.watch_room(username, room_id)
        except LobbyError as exc:
            client.send_error(ERR_INVALID_STATE, str(exc))
            return
        self._broadcast_room(room)
        session = self.game_manager.get_session(room.room_id)
        if session is not None:
            client.send(
                MessageType.GAME_START,
                {"room": room.to_detail(), "game": session.to_state_dict()},
            )
        self._broadcast_lobby()

    def _handle_leave_room(self, client: ClientHandler, username: str) -> None:
        cur_room = self.room_manager.get_user_room(username)
        if cur_room is not None:
            try:
                ended_session = self.game_manager.resign(cur_room.room_id, username)
                self._broadcast_game_end(cur_room, ended_session)
            except GameError:
                pass

        room, role_left, displaced = self.lobby_manager.leave_room(username)
        client.send(MessageType.ROOM_STATE, {"room": None, "reason": "Bạn đã rời phòng."})
        if room is not None and role_left is not None:
            self._broadcast_room(room)
        else:
            if cur_room is not None:
                self.game_manager.remove_session(cur_room.room_id)
        for spec in displaced:
            self._send_to_user(
                spec,
                MessageType.ROOM_STATE,
                {"room": None, "reason": "Phòng đã đóng vì không còn người chơi."},
            )
        self._broadcast_lobby()

    def _handle_quick_match(self, client: ClientHandler, username: str) -> None:
        try:
            matched, room = self.lobby_manager.quick_match(username)
        except LobbyError as exc:
            client.send_error(ERR_INVALID_STATE, str(exc))
            return
        if matched and room is not None:
            self._broadcast_room(room)
            self._start_room_game(room)
        self._broadcast_lobby()

    def _handle_invite(
        self, client: ClientHandler, username: str, payload: dict[str, Any]
    ) -> None:
        target = payload.get("target")
        if not isinstance(target, str) or not target:
            client.send_error(ERR_INVALID_FORMAT, "Thiếu tên người chơi được mời.")
            return
        try:
            self.lobby_manager.invite_player(username, target)
        except LobbyError as exc:
            client.send_error(ERR_INVALID_STATE, str(exc))
            return
        self._send_to_user(
            target,
            MessageType.INVITE_RECEIVED,
            {"from": username},
        )

    def _handle_invite_accept(
        self, client: ClientHandler, username: str, payload: dict[str, Any]
    ) -> None:
        inviter = payload.get("from")
        if not isinstance(inviter, str) or not inviter:
            client.send_error(ERR_INVALID_FORMAT, "Thiếu tên người mời.")
            return
        try:
            room = self.lobby_manager.accept_invite(username, inviter)
        except LobbyError as exc:
            client.send_error(ERR_INVALID_STATE, str(exc))
            return
        self._broadcast_room(room)
        self._start_room_game(room)
        self._broadcast_lobby()

    def _handle_invite_decline(
        self, client: ClientHandler, username: str, payload: dict[str, Any]
    ) -> None:
        inviter = payload.get("from")
        if isinstance(inviter, str) and inviter:
            if self.lobby_manager.decline_invite(username, inviter):
                self._send_to_user(
                    inviter,
                    MessageType.INVITE_DECLINE,
                    {"by": username, "message": f"'{username}' đã từ chối lời mời của bạn."},
                )

    def _handle_move(
        self, client: ClientHandler, username: str, payload: dict[str, Any]
    ) -> None:
        room = self.room_manager.get_user_room(username)
        if room is None:
            client.send_error(ERR_INVALID_STATE, "Bạn không ở trong phòng nào.")
            return
        row = payload.get("row")
        col = payload.get("col")
        if not isinstance(row, int) or not isinstance(col, int) or isinstance(row, bool) or isinstance(col, bool):
            client.send_error(ERR_INVALID_FORMAT, "Tọa độ nước đi (row, col) phải là số nguyên.")
            return
        try:
            session, move_info = self.game_manager.make_move(room.room_id, username, row, col)
        except GameError as exc:
            client.send_error(exc.code, exc.message)
            return

        moved_payload = {
            "room_id": room.room_id,
            "row": move_info["row"],
            "col": move_info["col"],
            "symbol": move_info["symbol"],
            "player": move_info["player"],
            "move_number": move_info["move_number"],
            "next_turn": session.board.current_turn,
            "turn_remaining": session.turn_remaining,
        }
        for member in room.members():
            self._send_to_user(member, MessageType.MOVED, moved_payload)

        if session.board.finished:
            self._broadcast_game_end(room, session)
            self._broadcast_lobby()

    def _handle_draw_offer(self, client: ClientHandler, username: str) -> None:
        room = self.room_manager.get_user_room(username)
        if room is None:
            client.send_error(ERR_INVALID_STATE, "Bạn không ở trong phòng nào.")
            return
        try:
            _session, opponent = self.game_manager.offer_draw(room.room_id, username)
        except GameError as exc:
            client.send_error(exc.code, exc.message)
            return
        self._send_to_user(opponent, MessageType.DRAW_OFFER, {"from": username, "room_id": room.room_id})

    def _handle_draw_response(
        self, client: ClientHandler, username: str, payload: dict[str, Any]
    ) -> None:
        room = self.room_manager.get_user_room(username)
        if room is None:
            client.send_error(ERR_INVALID_STATE, "Bạn không ở trong phòng nào.")
            return
        accept = bool(payload.get("accept", False))
        try:
            session, offerer = self.game_manager.respond_draw(room.room_id, username, accept)
        except GameError as exc:
            client.send_error(exc.code, exc.message)
            return
        if accept:
            self._broadcast_game_end(room, session)
            self._broadcast_lobby()
        elif offerer:
            self._send_to_user(
                offerer,
                MessageType.DRAW_RESPONSE,
                {"accept": False, "by": username},
            )

    def _handle_resign(self, client: ClientHandler, username: str) -> None:
        room = self.room_manager.get_user_room(username)
        if room is None:
            client.send_error(ERR_INVALID_STATE, "Bạn không ở trong phòng nào.")
            return
        try:
            session = self.game_manager.resign(room.room_id, username)
        except GameError as exc:
            client.send_error(exc.code, exc.message)
            return
        self._broadcast_game_end(room, session)
        self._broadcast_lobby()

    def _handle_rematch(self, client: ClientHandler, username: str) -> None:
        room = self.room_manager.get_user_room(username)
        if room is None:
            client.send_error(ERR_INVALID_STATE, "Bạn không ở trong phòng nào.")
            return
        try:
            both_ready, session = self.game_manager.request_rematch(room.room_id, username)
        except GameError as exc:
            client.send_error(exc.code, exc.message)
            return
        if both_ready:
            room.player_x = session.player_x
            room.player_o = session.player_o
            room.status = "PLAYING"
            payload = {"room": room.to_detail(), "game": session.to_state_dict()}
            for member in room.members():
                self._send_to_user(member, MessageType.GAME_START, payload)
            self._broadcast_lobby()
        else:
            opponent = session.opponent_of(username)
            if opponent:
                self._send_to_user(
                    opponent,
                    MessageType.REMATCH_REQUEST,
                    {"from": username, "room_id": room.room_id},
                )

    def _game_timer_loop(self) -> None:
        """Quét định kỳ 0.5s để xử thua hết giờ lượt (30s) hoặc hết hạn rớt mạng (60s)."""
        while self._running and not self._stop_event.wait(0.5):
            ended_list = self.game_manager.check_timeouts()
            if not ended_list:
                continue
            for session, expired_users in ended_list:
                room = self.room_manager.get_room(session.room_id)
                if room is not None:
                    self._broadcast_game_end(room, session)
                    for exp_user in expired_users:
                        self.room_manager.leave_room(exp_user)
                        self._broadcast_room(room)
            self._broadcast_lobby()

    def unregister_client(self, client: ClientHandler, reason: str = "") -> None:
        """Xóa Client khỏi danh sách quản lý và giải phóng phiên đăng nhập khi ngắt kết nối."""
        disconnected_user: str | None = None
        with self._clients_lock:
            removed = self._clients.pop(client.client_id, None)
            if client.username is not None:
                active = self._active_sessions.get(client.username)
                if active is client:
                    disconnected_user = client.username
                    self._active_sessions.pop(client.username, None)
        if disconnected_user is not None:
            self._cleanup_user_lobby_state(disconnected_user)
            self._broadcast_lobby()
        if removed is not None:
            logger.info(
                "Đã ngắt kết nối Client #%d (%s, user=%s) - Lý do: %s",
                client.client_id,
                client.addr,
                client.username or "guest",
                reason or "Unknown",
            )

    def stop(self) -> None:
        """Dừng Server gọn gàng và thông báo tới tất cả Client."""
        if not self._running:
            return
        self._running = False
        self._stop_event.set()
        logger.info("Đang dừng Server...")

        with self._clients_lock:
            active_clients = list(self._clients.values())

        for client in active_clients:
            client.send(
                MessageType.SERVER_SHUTDOWN,
                {"message": "Máy chủ đang tắt. Kết nối sẽ được đóng."},
            )

        # Đóng toàn bộ socket của Client
        for client in active_clients:
            client.close(reason="Server shutdown")

        if self._server_sock is not None:
            try:
                self._server_sock.close()
            except OSError:
                pass
            self._server_sock = None

        if self._discovery_sock is not None:
            try:
                self._discovery_sock.close()
            except OSError:
                pass
            self._discovery_sock = None

        self.db.close()
        logger.info("Server đã dừng hoàn toàn.")


def setup_logging(level: int = logging.INFO) -> None:
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(threadName)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )


def main() -> None:
    parser = argparse.ArgumentParser(description="Caro Online TCP Server (LTM11 - Nhóm 10)")
    parser.add_argument("--host", default=DEFAULT_SERVER_HOST, help="Địa chỉ IP lắng nghe (mặc định: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Cổng TCP (mặc định: {DEFAULT_PORT})")
    parser.add_argument(
        "--max-client",
        type=int,
        default=MAX_DEFAULT_CLIENTS,
        help=f"Số Client tối đa (mặc định: {MAX_DEFAULT_CLIENTS})",
    )
    parser.add_argument(
        "--no-discovery",
        action="store_true",
        help="Tắt UDP Discovery trên cổng 8010",
    )
    args = parser.parse_args()

    setup_logging()
    server = CaroServer(
        host=args.host,
        port=args.port,
        max_clients=args.max_client,
        enable_discovery=not args.no_discovery,
    )

    def _handle_sigint(signum: int, frame: Any) -> None:
        logger.info("Nhận tín hiệu dừng (%s)...", signum)
        server.stop()

    signal.signal(signal.SIGINT, _handle_sigint)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, _handle_sigint)

    try:
        server.start(blocking=True)
    except KeyboardInterrupt:
        server.stop()
    except OSError as exc:
        logger.error("Không thể khởi động Server: %s", exc)
        sys.exit(1)


if __name__ == "__main__":
    main()
