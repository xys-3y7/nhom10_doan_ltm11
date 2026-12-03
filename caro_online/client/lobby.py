"""
client/lobby.py
Giao diện Phòng chờ (Lobby) bằng Tkinter:
- Hiển thị thông tin tài khoản, điểm xếp hạng, nút Bảng xếp hạng và Đăng xuất.
- Danh sách người chơi trực tuyến + trạng thái theo thời gian thực + nút Mời đấu.
- Danh sách phòng đang hoạt động (số người chơi, số người xem, trạng thái) + Tạo phòng, Chơi nhanh, Vào chơi, Vào xem.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import messagebox, simpledialog, ttk
from typing import Any, Callable

from client.chat import ChatFrame
from shared.constants import (
    STATUS_IDLE,
    STATUS_IN_ROOM,
    STATUS_PLAYING,
    STATUS_QUEUE,
    STATUS_SPECTATING,
)

STATUS_LABELS = {
    STATUS_IDLE: "Rảnh",
    STATUS_QUEUE: "Đang tìm trận...",
    STATUS_IN_ROOM: "Trong phòng",
    STATUS_PLAYING: "Đang chơi",
    STATUS_SPECTATING: "Đang xem",
}


class LobbyFrame(ttk.Frame):
    """Màn hình phòng chờ Caro Online."""

    def __init__(
        self,
        parent: tk.Widget,
        on_create_room: Callable[[str | None], None],
        on_join_room: Callable[[str], None],
        on_watch_room: Callable[[str], None],
        on_quick_match: Callable[[], None],
        on_cancel_quick: Callable[[], None],
        on_invite: Callable[[str], None],
        on_refresh: Callable[[], None],
        on_open_ranking: Callable[[], None],
        on_logout: Callable[[], None],
        on_send_lobby_chat: Callable[[str], None],
    ) -> None:
        super().__init__(parent)
        self._on_create_room = on_create_room
        self._on_join_room = on_join_room
        self._on_watch_room = on_watch_room
        self._on_quick_match = on_quick_match
        self._on_cancel_quick = on_cancel_quick
        self._on_invite = on_invite
        self._on_refresh = on_refresh
        self._on_open_ranking = on_open_ranking
        self._on_logout = on_logout
        self._on_send_lobby_chat = on_send_lobby_chat

        self._current_username: str = ""
        self._in_queue: bool = False

        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=2)
        self.columnconfigure(1, weight=3)
        self.rowconfigure(1, weight=1)

        # Thanh tiêu đề trên cùng
        top = tk.Frame(self, bg="#1e293b", padx=16, pady=12)
        top.grid(row=0, column=0, columnspan=2, sticky="ew")

        self._user_label = tk.Label(
            top,
            text="Xin chào!",
            font=("Segoe UI", 12, "bold"),
            fg="#ffffff",
            bg="#1e293b",
        )
        self._user_label.pack(side="left")

        btn_box = tk.Frame(top, bg="#1e293b")
        btn_box.pack(side="right")

        ttk.Button(btn_box, text="Làm mới", command=self._on_refresh).pack(side="left", padx=4)
        ttk.Button(btn_box, text="Bảng xếp hạng", command=self._on_open_ranking).pack(
            side="left", padx=4
        )
        ttk.Button(btn_box, text="Đăng xuất", command=self._on_logout).pack(side="left", padx=(4, 0))

        # Cột trái: Người chơi trực tuyến
        left_card = tk.LabelFrame(
            self,
            text="Người chơi trực tuyến",
            font=("Segoe UI", 10, "bold"),
            fg="#1e293b",
            bg="#ffffff",
            padx=10,
            pady=10,
        )
        left_card.grid(row=1, column=0, sticky="nsew", padx=(14, 7), pady=14)
        left_card.rowconfigure(0, weight=1)
        left_card.columnconfigure(0, weight=1)

        self._players_tree = ttk.Treeview(
            left_card,
            columns=("username", "score", "status"),
            show="headings",
            selectmode="browse",
        )
        self._players_tree.heading("username", text="Tên tài khoản")
        self._players_tree.heading("score", text="Điểm")
        self._players_tree.heading("status", text="Trạng thái")
        self._players_tree.column("username", width=130, anchor="w")
        self._players_tree.column("score", width=65, anchor="center")
        self._players_tree.column("status", width=110, anchor="center")
        self._players_tree.grid(row=0, column=0, sticky="nsew")

        p_scroll = ttk.Scrollbar(left_card, orient="vertical", command=self._players_tree.yview)
        self._players_tree.configure(yscrollcommand=p_scroll.set)
        p_scroll.grid(row=0, column=1, sticky="ns")

        left_actions = tk.Frame(left_card, bg="#ffffff", pady=8)
        left_actions.grid(row=1, column=0, columnspan=2, sticky="ew")
        tk.Button(
            left_actions,
            text="Mời đấu người đã chọn",
            font=("Segoe UI", 9, "bold"),
            bg="#0ea5e9",
            fg="#ffffff",
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
            command=self._handle_invite_selected,
        ).pack(fill="x")

        # Cột phải: Danh sách phòng
        right_card = tk.LabelFrame(
            self,
            text="Danh sách phòng chơi",
            font=("Segoe UI", 10, "bold"),
            fg="#1e293b",
            bg="#ffffff",
            padx=10,
            pady=10,
        )
        right_card.grid(row=1, column=1, sticky="nsew", padx=(7, 14), pady=14)
        right_card.rowconfigure(0, weight=1)
        right_card.columnconfigure(0, weight=1)

        self._rooms_tree = ttk.Treeview(
            right_card,
            columns=("room_id", "name", "players", "spectators", "status"),
            show="headings",
            selectmode="browse",
        )
        self._rooms_tree.heading("room_id", text="Mã")
        self._rooms_tree.heading("name", text="Tên phòng")
        self._rooms_tree.heading("players", text="Người chơi")
        self._rooms_tree.heading("spectators", text="Người xem")
        self._rooms_tree.heading("status", text="Trạng thái")
        self._rooms_tree.column("room_id", width=55, anchor="center")
        self._rooms_tree.column("name", width=165, anchor="w")
        self._rooms_tree.column("players", width=75, anchor="center")
        self._rooms_tree.column("spectators", width=75, anchor="center")
        self._rooms_tree.column("status", width=90, anchor="center")
        self._rooms_tree.grid(row=0, column=0, sticky="nsew")

        r_scroll = ttk.Scrollbar(right_card, orient="vertical", command=self._rooms_tree.yview)
        self._rooms_tree.configure(yscrollcommand=r_scroll.set)
        r_scroll.grid(row=0, column=1, sticky="ns")

        right_actions = tk.Frame(right_card, bg="#ffffff", pady=8)
        right_actions.grid(row=1, column=0, columnspan=2, sticky="ew")

        tk.Button(
            right_actions,
            text="Tạo phòng",
            font=("Segoe UI", 9, "bold"),
            bg="#16a34a",
            fg="#ffffff",
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
            command=self._handle_create_room,
        ).pack(side="left", padx=(0, 6))

        self._quick_btn = tk.Button(
            right_actions,
            text="Chơi nhanh (Quick Match)",
            font=("Segoe UI", 9, "bold"),
            bg="#f59e0b",
            fg="#ffffff",
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
            command=self._handle_quick_toggle,
        )
        self._quick_btn.pack(side="left", padx=6)

        tk.Button(
            right_actions,
            text="Vào chơi",
            font=("Segoe UI", 9, "bold"),
            bg="#2563eb",
            fg="#ffffff",
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
            command=self._handle_join_selected,
        ).pack(side="left", padx=6)

        tk.Button(
            right_actions,
            text="Vào xem",
            font=("Segoe UI", 9, "bold"),
            bg="#64748b",
            fg="#ffffff",
            relief="flat",
            cursor="hand2",
            padx=12,
            pady=6,
            command=self._handle_watch_selected,
        ).pack(side="left", padx=(6, 0))

        # Khung Chat phòng chờ
        chat_card = tk.LabelFrame(
            self,
            text="Chat phòng chờ (Lobby)",
            font=("Segoe UI", 9, "bold"),
            fg="#1e293b",
            bg="#ffffff",
            padx=8,
            pady=6,
        )
        chat_card.grid(row=2, column=0, columnspan=2, sticky="ew", padx=14, pady=(0, 10))
        chat_card.columnconfigure(0, weight=1)
        self.lobby_chat = ChatFrame(chat_card, on_send=self._on_send_lobby_chat, height=4)
        self.lobby_chat.grid(row=0, column=0, sticky="ew")

        # Thanh trạng thái dưới cùng
        self._status_bar = tk.Label(
            self,
            text="Trạng thái: Sẵn sàng trong phòng chờ",
            font=("Segoe UI", 9),
            fg="#475569",
            bg="#e2e8f0",
            anchor="w",
            padx=14,
            pady=6,
        )
        self._status_bar.grid(row=3, column=0, columnspan=2, sticky="ew")

    def set_user(self, user: dict[str, Any]) -> None:
        self._current_username = user.get("username", "")
        self._user_label.configure(
            text=(
                f"Người chơi: {self._current_username}  |  "
                f"Điểm: {user.get('score', 1000)}  |  "
                f"T/H/B: {user.get('wins', 0)}/{user.get('draws', 0)}/{user.get('losses', 0)}"
            )
        )

    def update_lobby(self, snapshot: dict[str, Any]) -> None:
        players = snapshot.get("players", [])
        rooms = snapshot.get("rooms", [])

        # Cập nhật danh sách người chơi
        for item in self._players_tree.get_children():
            self._players_tree.delete(item)

        my_status = STATUS_IDLE
        for p in players:
            uname = p["username"]
            st = p["status"]
            if uname == self._current_username:
                my_status = st
            self._players_tree.insert(
                "",
                "end",
                iid=uname,
                values=(uname, p["score"], STATUS_LABELS.get(st, st)),
            )

        self._in_queue = my_status == STATUS_QUEUE
        if self._in_queue:
            self._quick_btn.configure(text="Hủy tìm trận", bg="#dc2626")
            self._status_bar.configure(text="Trạng thái: Đang tìm đối thủ ngẫu nhiên (Quick Match)...")
        else:
            self._quick_btn.configure(text="Chơi nhanh (Quick Match)", bg="#f59e0b")
            self._status_bar.configure(text="Trạng thái: Sẵn sàng trong phòng chờ")

        # Cập nhật danh sách phòng
        for item in self._rooms_tree.get_children():
            self._rooms_tree.delete(item)

        for r in rooms:
            rid = r["room_id"]
            st_text = "Đang chơi" if r["status"] == "PLAYING" else "Đang chờ"
            self._rooms_tree.insert(
                "",
                "end",
                iid=rid,
                values=(
                    rid,
                    r["name"],
                    f"{r['player_count']}/2",
                    str(r["spectator_count"]),
                    st_text,
                ),
            )

    def _handle_create_room(self) -> None:
        name = simpledialog.askstring(
            "Tạo phòng mới",
            "Nhập tên phòng (để trống nếu dùng tên mặc định):",
            parent=self,
        )
        if name is None:
            return
        self._on_create_room(name.strip() or None)

    def _handle_quick_toggle(self) -> None:
        if self._in_queue:
            self._on_cancel_quick()
        else:
            self._on_quick_match()

    def _handle_join_selected(self) -> None:
        sel = self._rooms_tree.selection()
        if not sel:
            messagebox.showwarning("Chưa chọn phòng", "Vui lòng chọn một phòng để tham gia.")
            return
        self._on_join_room(sel[0])

    def _handle_watch_selected(self) -> None:
        sel = self._rooms_tree.selection()
        if not sel:
            messagebox.showwarning("Chưa chọn phòng", "Vui lòng chọn một phòng để xem.")
            return
        self._on_watch_room(sel[0])

    def _handle_invite_selected(self) -> None:
        sel = self._players_tree.selection()
        if not sel:
            messagebox.showwarning("Chưa chọn người chơi", "Vui lòng chọn một người chơi để mời.")
            return
        target = sel[0]
        if target == self._current_username:
            messagebox.showwarning("Không hợp lệ", "Bạn không thể tự mời chính mình.")
            return
        self._on_invite(target)
