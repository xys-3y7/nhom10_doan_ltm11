"""
client/main.py
Điểm khởi chạy ứng dụng Client Tkinter:
- Nhận --host, --port, --find, --selftest từ dòng lệnh.
- Điều phối luồng mạng qua Queue + root.after() (chỉ luồng chính chạm vào widget).
- Quản lý chuyển đổi giữa các màn hình: Đăng nhập, Đăng ký, Phòng chờ, Bàn cờ, Bảng xếp hạng.
"""

from __future__ import annotations

import argparse
import logging
import queue
import sys
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any

from client.game_board import GameBoardFrame
from client.lobby import LobbyFrame
from client.login import LoginFrame
from client.network import NetworkClient, NetworkError, discover_server, run_selftest
from client.ranking import RankingFrame
from client.register import RegisterFrame
from shared.constants import DEFAULT_CLIENT_HOST, DEFAULT_PORT
from shared.protocol import MessageType


class CaroClientApp(tk.Tk):
    """Cửa sổ chính của ứng dụng Caro Online Client."""

    def __init__(self, initial_host: str, initial_port: int) -> None:
        super().__init__()
        self.title("Caro Online - LTM11 (Nhóm 10)")
        self.geometry("920x640")
        self.minsize(760, 520)
        self.configure(bg="#f1f5f9")

        self.network = NetworkClient()
        self.current_user: dict[str, Any] | None = None
        self._pending_auth: tuple[str, dict[str, Any]] | None = None

        self._container = tk.Frame(self, bg="#f1f5f9")
        self._container.pack(fill="both", expand=True)
        self._container.columnconfigure(0, weight=1)
        self._container.rowconfigure(0, weight=1)

        self._login_frame = LoginFrame(
            self._container,
            default_host=initial_host,
            default_port=initial_port,
            on_login=self._handle_login_submit,
            on_go_register=lambda: self._show_frame(self._register_frame),
            on_discover=discover_server,
        )
        self._register_frame = RegisterFrame(
            self._container,
            get_server_addr=self._get_server_addr_from_login,
            on_register=self._handle_register_submit,
            on_go_login=lambda: self._show_frame(self._login_frame),
        )
        self._lobby_frame = LobbyFrame(
            self._container,
            on_create_room=lambda name: self.network.send(MessageType.CREATE_ROOM, {"room_name": name}),
            on_join_room=lambda rid: self.network.send(MessageType.JOIN_ROOM, {"room_id": rid}),
            on_watch_room=lambda rid: self.network.send(MessageType.WATCH_ROOM, {"room_id": rid}),
            on_quick_match=lambda: self.network.send(MessageType.QUICK_MATCH, {}),
            on_cancel_quick=lambda: self.network.send(MessageType.CANCEL_QUICK_MATCH, {}),
            on_invite=lambda target: self.network.send(MessageType.INVITE, {"target": target}),
            on_refresh=lambda: self.network.send(MessageType.GET_LOBBY, {}),
            on_open_ranking=self._handle_open_ranking,
            on_logout=self._handle_logout,
            on_send_lobby_chat=lambda text: self.network.send(
                MessageType.CHAT_SEND, {"channel": "LOBBY", "text": text}
            ),
        )
        self._game_frame = GameBoardFrame(
            self._container,
            on_move=lambda r, c: self.network.send(MessageType.MOVE, {"row": r, "col": c}),
            on_draw_offer=lambda: self.network.send(MessageType.DRAW_OFFER, {}),
            on_resign=lambda: self.network.send(MessageType.RESIGN, {}),
            on_rematch=lambda: self.network.send(MessageType.REMATCH_REQUEST, {}),
            on_leave_room=lambda: self.network.send(MessageType.LEAVE_ROOM, {}),
            on_send_chat=lambda text: self.network.send(
                MessageType.CHAT_SEND, {"channel": "ROOM", "text": text}
            ),
        )
        self._ranking_frame = RankingFrame(
            self._container,
            on_refresh=lambda: self.network.send(MessageType.GET_RANKING, {}),
            on_back=lambda: self._show_frame(self._lobby_frame),
        )

        self._active_frame: tk.Widget | None = None
        self._show_frame(self._login_frame)

        self.protocol("WM_DELETE_WINDOW", self._on_close)
        self.after(50, self._poll_network)

    def _handle_open_ranking(self) -> None:
        self.network.send(MessageType.GET_RANKING, {})
        self._show_frame(self._ranking_frame)

    def _show_frame(self, frame: tk.Widget) -> None:
        if self._active_frame is not None:
            self._active_frame.grid_forget()
        self._active_frame = frame
        frame.grid(row=0, column=0, sticky="nsew")

    def _get_server_addr_from_login(self) -> tuple[str, int]:
        host = self._login_frame.host_var.get().strip() or DEFAULT_CLIENT_HOST
        try:
            port = int(self._login_frame.port_var.get().strip())
        except ValueError:
            port = DEFAULT_PORT
        return host, port

    def _ensure_connected_and_send(
        self, host: str, port: int, msg_type: str, payload: dict[str, Any]
    ) -> None:
        if not self.network.is_connected:
            try:
                self.network.connect(host, port)
            except NetworkError as exc:
                messagebox.showerror("Lỗi kết nối", str(exc))
                self._login_frame.set_busy(False)
                self._register_frame.set_busy(False)
                return

        self._pending_auth = (msg_type, payload)
        self.network.send(msg_type, payload)

    def _handle_login_submit(self, host: str, port: int, username: str, password: str) -> None:
        self._login_frame.set_busy(True)
        self._ensure_connected_and_send(
            host,
            port,
            MessageType.LOGIN,
            {"username": username, "password": password},
        )

    def _handle_register_submit(self, host: str, port: int, username: str, password: str) -> None:
        self._register_frame.set_busy(True)
        self._ensure_connected_and_send(
            host,
            port,
            MessageType.REGISTER,
            {"username": username, "password": password},
        )

    def _handle_logout(self) -> None:
        if self.network.is_connected:
            self.network.send(MessageType.LOGOUT, {})

    def _poll_network(self) -> None:
        """Đọc tất cả thông điệp từ Queue và cập nhật UI trên luồng chính."""
        try:
            while True:
                msg = self.network.incoming_queue.get_nowait()
                self._handle_server_message(msg)
        except queue.Empty:
            pass
        finally:
            self.after(50, self._poll_network)

    def _handle_server_message(self, msg: dict[str, Any]) -> None:
        msg_type = msg.get("type", "")
        payload = msg.get("payload", {})

        if msg_type == MessageType.WELCOME:
            return

        if msg_type == MessageType.PONG:
            return

        if msg_type == MessageType.REGISTER_OK:
            self._register_frame.set_busy(False)
            self._pending_auth = None
            messagebox.showinfo("Thành công", payload.get("message", "Đăng ký thành công!"))
            self._login_frame.username_var.set(payload.get("username", ""))
            self._show_frame(self._login_frame)
            return

        if msg_type == MessageType.LOGIN_OK:
            self._login_frame.set_busy(False)
            self._pending_auth = None
            user = payload.get("user", {})
            self.current_user = user
            self._lobby_frame.set_user(user)
            self._show_frame(self._lobby_frame)
            return

        if msg_type == MessageType.LOBBY_STATE:
            self._lobby_frame.update_lobby(payload)
            return

        if msg_type == MessageType.ROOM_STATE:
            room = payload.get("room")
            if room is None:
                reason = payload.get("reason")
                if reason and self._active_frame is self._game_frame:
                    messagebox.showinfo("Thông báo phòng", reason)
                self._game_frame.chat_frame.clear()
                if self.current_user is not None:
                    self._show_frame(self._lobby_frame)
            else:
                if self.current_user is not None:
                    self._game_frame.set_room_state(self.current_user["username"], room)
                self._show_frame(self._game_frame)
            return

        if msg_type == MessageType.GAME_START:
            room = payload.get("room")
            game = payload.get("game")
            if room and self.current_user is not None:
                self._game_frame.set_room_state(self.current_user["username"], room)
            if game:
                self._game_frame.apply_game_start(game)
            self._show_frame(self._game_frame)
            return

        if msg_type == MessageType.MOVED:
            self._game_frame.apply_move(payload)
            return

        if msg_type == MessageType.GAME_END:
            updated_scores = payload.get("updated_scores", {})
            if self.current_user is not None:
                uname = self.current_user.get("username")
                if uname in updated_scores:
                    self.current_user.update(updated_scores[uname])
                    self._lobby_frame.set_user(self.current_user)
            self._game_frame.apply_game_end(payload)
            return

        if msg_type == MessageType.CHAT_MSG:
            channel = payload.get("channel", "")
            sender = payload.get("sender", "")
            text = payload.get("text", "")
            time_str = payload.get("time", "")
            if channel == "LOBBY":
                self._lobby_frame.lobby_chat.append_message(sender, text, time_str)
            else:
                self._game_frame.chat_frame.append_message(sender, text, time_str)
            return

        if msg_type == MessageType.RANKING_DATA:
            self._ranking_frame.update_data(payload)
            return

        if msg_type == MessageType.DRAW_OFFER:
            from_user = payload.get("from", "Đối thủ")
            accept = messagebox.askyesno(
                "Đề nghị hòa",
                f"'{from_user}' muốn xin hòa ván này. Bạn có đồng ý không?",
            )
            self.network.send(MessageType.DRAW_RESPONSE, {"accept": accept})
            return

        if msg_type == MessageType.DRAW_RESPONSE:
            if not payload.get("accept", False):
                messagebox.showinfo(
                    "Từ chối hòa",
                    f"'{payload.get('by', 'Đối thủ')}' đã từ chối đề nghị hòa.",
                )
            return

        if msg_type == MessageType.REMATCH_REQUEST:
            from_user = payload.get("from", "Đối thủ")
            if messagebox.askyesno(
                "Chơi lại",
                f"'{from_user}' muốn chơi lại ván mới. Bạn có đồng ý không?",
            ):
                self.network.send(MessageType.REMATCH_REQUEST, {})
            return

        if msg_type == MessageType.PLAYER_DISCONNECTED:
            messagebox.showwarning(
                "Đối thủ mất kết nối",
                f"'{payload.get('username')}' bị mất kết nối. Đang giữ bàn chờ tối đa {int(payload.get('grace_seconds', 60))} giây.",
            )
            return

        if msg_type == MessageType.PLAYER_RECONNECTED:
            messagebox.showinfo(
                "Đã kết nối lại",
                f"'{payload.get('username')}' đã quay lại trận đấu!",
            )
            return

        if msg_type == MessageType.INVITE_RECEIVED:
            inviter = payload.get("from", "")
            accepted = messagebox.askyesno(
                "Lời mời thách đấu",
                f"Người chơi '{inviter}' muốn mời bạn vào ván Caro. Bạn có đồng ý không?",
            )
            if accepted:
                self.network.send(MessageType.INVITE_ACCEPT, {"from": inviter})
            else:
                self.network.send(MessageType.INVITE_DECLINE, {"from": inviter})
            return

        if msg_type == MessageType.INVITE_DECLINE:
            messagebox.showinfo("Từ chối lời mời", payload.get("message", "Đối thủ đã từ chối."))
            return

        if msg_type == MessageType.LOGOUT:
            self.current_user = None
            self._show_frame(self._login_frame)
            return

        if msg_type == MessageType.ERROR:
            self._login_frame.set_busy(False)
            self._register_frame.set_busy(False)
            self._pending_auth = None
            messagebox.showerror("Thông báo lỗi", payload.get("message", "Đã xảy ra lỗi."))
            return

        if msg_type == MessageType.SERVER_SHUTDOWN:
            messagebox.showwarning(
                "Máy chủ đóng",
                payload.get("message", "Máy chủ đã ngừng hoạt động."),
            )
            self.network.close()
            self.current_user = None
            self._show_frame(self._login_frame)
            return

        if msg_type == "_LOCAL_DISCONNECTED":
            self._login_frame.set_busy(False)
            self._register_frame.set_busy(False)
            if self.current_user is not None:
                messagebox.showwarning(
                    "Mất kết nối",
                    payload.get("reason", "Đã mất kết nối tới máy chủ."),
                )
                self.current_user = None
                self._show_frame(self._login_frame)

    def _on_close(self) -> None:
        self.network.close()
        self.destroy()


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(threadName)s] %(levelname)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    parser = argparse.ArgumentParser(description="Caro Online Client (LTM11 - Nhóm 10)")
    parser.add_argument("--host", default=DEFAULT_CLIENT_HOST, help="IP Server (mặc định: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=DEFAULT_PORT, help=f"Cổng Server (mặc định: {DEFAULT_PORT})")
    parser.add_argument("--find", action="store_true", help="Tự tìm Server trong mạng LAN trước khi mở")
    parser.add_argument("--selftest", action="store_true", help="Kiểm thử phần mạng không cần màn hình")
    args = parser.parse_args()

    host, port = args.host, args.port
    if args.find:
        found = discover_server()
        if found:
            host, port = found

    if args.selftest:
        sys.exit(run_selftest(host, port))

    app = CaroClientApp(initial_host=host, initial_port=port)
    app.mainloop()


if __name__ == "__main__":
    main()
