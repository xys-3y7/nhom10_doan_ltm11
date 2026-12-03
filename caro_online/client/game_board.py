"""
client/game_board.py
Giao diện Bàn cờ Caro 15x15 (Tkinter Canvas) dùng chung cho Người chơi (X/O) và Người xem (Spectator):
- Vẽ lưới 15x15, quân X (đỏ) và O (xanh), đánh dấu nước đi cuối và 5 quân thắng.
- Đồng hồ đếm ngược 30 giây mỗi lượt.
- Hiển thị danh sách người xem theo thời gian thực.
- Người xem chỉ được theo dõi, không thể click đánh quân hay bấm Xin hòa / Đầu hàng.
"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import messagebox, ttk
from typing import Any, Callable

from client.chat import ChatFrame
from shared.constants import BOARD_SIZE, ROLE_PLAYER_O, ROLE_PLAYER_X, ROLE_SPECTATOR

CELL_SIZE = 30
MARGIN = 16


class GameBoardFrame(ttk.Frame):
    """Màn hình chơi Caro 15x15 và chế độ Người xem."""

    def __init__(
        self,
        parent: tk.Widget,
        on_move: Callable[[int, int], None],
        on_draw_offer: Callable[[], None],
        on_resign: Callable[[], None],
        on_rematch: Callable[[], None],
        on_leave_room: Callable[[], None],
        on_send_chat: Callable[[str], None],
    ) -> None:
        super().__init__(parent)
        self._on_move = on_move
        self._on_draw_offer = on_draw_offer
        self._on_resign = on_resign
        self._on_rematch = on_rematch
        self._on_leave_room = on_leave_room
        self._on_send_chat = on_send_chat

        self._username: str = ""
        self._role: str = ROLE_SPECTATOR
        self._room_id: str = ""
        self._current_turn: str = "X"
        self._finished: bool = False
        self._board: list[list[str | None]] = [[None] * BOARD_SIZE for _ in range(BOARD_SIZE)]
        self._last_move: tuple[int, int] | None = None
        self._winning_cells: set[tuple[int, int]] = set()
        self._turn_deadline: float = 0.0

        self._build_ui()
        self.after(200, self._tick_timer)

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=0)
        self.columnconfigure(1, weight=1)
        self.rowconfigure(1, weight=1)

        # Thanh thông tin ván đấu trên cùng
        header = tk.Frame(self, bg="#1e293b", padx=16, pady=10)
        header.grid(row=0, column=0, columnspan=2, sticky="ew")

        self._room_label = tk.Label(
            header,
            text="Phòng Caro",
            font=("Segoe UI", 12, "bold"),
            fg="#ffffff",
            bg="#1e293b",
        )
        self._room_label.pack(side="left")

        self._timer_label = tk.Label(
            header,
            text="Thời gian lượt: --s",
            font=("Segoe UI", 11, "bold"),
            fg="#fde047",
            bg="#1e293b",
        )
        self._timer_label.pack(side="right", padx=(12, 0))

        self._turn_label = tk.Label(
            header,
            text="Đang chờ đối thủ...",
            font=("Segoe UI", 11, "bold"),
            fg="#93c5fd",
            bg="#1e293b",
        )
        self._turn_label.pack(side="right", padx=16)

        # Bàn cờ Canvas bên trái
        board_wrap = tk.Frame(self, bg="#f1f5f9", padx=14, pady=14)
        board_wrap.grid(row=1, column=0, sticky="n")

        canvas_size = MARGIN * 2 + CELL_SIZE * BOARD_SIZE
        self._canvas = tk.Canvas(
            board_wrap,
            width=canvas_size,
            height=canvas_size,
            bg="#fef9c3",
            highlightbackground="#94a3b8",
            highlightthickness=1,
            cursor="hand2",
        )
        self._canvas.pack()
        self._canvas.bind("<Button-1>", self._handle_canvas_click)

        # Bảng điều khiển, người xem và chat bên phải
        sidebar = tk.Frame(self, bg="#f1f5f9", padx=10, pady=14)
        sidebar.grid(row=1, column=1, sticky="nsew")
        sidebar.rowconfigure(2, weight=1)
        sidebar.columnconfigure(0, weight=1)

        # Thông tin người chơi & vai trò
        info_card = tk.LabelFrame(
            sidebar,
            text="Thông tin trận đấu",
            font=("Segoe UI", 10, "bold"),
            fg="#1e293b",
            bg="#ffffff",
            padx=10,
            pady=8,
        )
        info_card.grid(row=0, column=0, sticky="ew", pady=(0, 8))

        self._players_label = tk.Label(
            info_card,
            text="X: --   vs   O: --",
            font=("Segoe UI", 10, "bold"),
            fg="#1e293b",
            bg="#ffffff",
        )
        self._players_label.pack(anchor="w")

        self._role_label = tk.Label(
            info_card,
            text="Vai trò: --",
            font=("Segoe UI", 9, "bold"),
            fg="#2563eb",
            bg="#ffffff",
        )
        self._role_label.pack(anchor="w", pady=(4, 6))

        btn_grid = tk.Frame(info_card, bg="#ffffff")
        btn_grid.pack(fill="x")

        self._draw_btn = ttk.Button(btn_grid, text="Xin hòa", command=self._on_draw_offer)
        self._draw_btn.pack(side="left", padx=(0, 4))

        self._resign_btn = ttk.Button(btn_grid, text="Đầu hàng", command=self._confirm_resign)
        self._resign_btn.pack(side="left", padx=4)

        self._rematch_btn = ttk.Button(
            btn_grid, text="Chơi lại", command=self._on_rematch, state="disabled"
        )
        self._rematch_btn.pack(side="left", padx=4)

        ttk.Button(btn_grid, text="Rời phòng", command=self._on_leave_room).pack(side="right")

        # Danh sách người xem
        spec_card = tk.LabelFrame(
            sidebar,
            text="Người đang xem (0)",
            font=("Segoe UI", 9, "bold"),
            fg="#1e293b",
            bg="#ffffff",
            padx=8,
            pady=6,
        )
        spec_card.grid(row=1, column=0, sticky="ew", pady=(0, 8))
        self._spec_card = spec_card

        self._spec_list = tk.Listbox(spec_card, height=4, font=("Segoe UI", 9))
        self._spec_list.pack(fill="x")

        # Khung Chat tích hợp trong phòng
        self.chat_container = tk.LabelFrame(
            sidebar,
            text="Trò chuyện trong phòng",
            font=("Segoe UI", 9, "bold"),
            fg="#1e293b",
            bg="#ffffff",
            padx=8,
            pady=6,
        )
        self.chat_container.grid(row=2, column=0, sticky="nsew")
        self.chat_container.rowconfigure(0, weight=1)
        self.chat_container.columnconfigure(0, weight=1)

        self.chat_frame = ChatFrame(self.chat_container, on_send=self._on_send_chat, height=8)
        self.chat_frame.grid(row=0, column=0, sticky="nsew")

        self._redraw_board()

    def set_room_state(self, username: str, room: dict[str, Any]) -> None:
        self._username = username
        self._room_id = room.get("room_id", "")
        px = room.get("player_x")
        po = room.get("player_o")
        specs = room.get("spectators", [])

        if username == px:
            self._role = ROLE_PLAYER_X
            self._role_label.configure(text="Vai trò: Người chơi quân X (Đỏ)", fg="#dc2626")
        elif username == po:
            self._role = ROLE_PLAYER_O
            self._role_label.configure(text="Vai trò: Người chơi quân O (Xanh)", fg="#2563eb")
        else:
            self._role = ROLE_SPECTATOR
            self._role_label.configure(text="Chế độ Người xem (Chỉ xem)", fg="#64748b")

        self._room_label.configure(text=f"Phòng {self._room_id}: {room.get('name', '')}")
        self._players_label.configure(
            text=f"X: {px or '(Chờ)'}   vs   O: {po or '(Chờ)'}"
        )

        self._spec_card.configure(text=f"Người đang xem ({len(specs)})")
        self._spec_list.delete(0, "end")
        for s in specs:
            self._spec_list.insert("end", s)

        if room.get("status") == "WAITING":
            self._board = [[None] * BOARD_SIZE for _ in range(BOARD_SIZE)]
            self._last_move = None
            self._winning_cells.clear()
            self._finished = False
            self._turn_deadline = 0.0
            self._turn_label.configure(text="Đang chờ người chơi thứ 2...")
            self._redraw_board()

        self._update_controls_state()

    def apply_game_start(self, game: dict[str, Any]) -> None:
        self._board = [[None] * BOARD_SIZE for _ in range(BOARD_SIZE)]
        self._last_move = None
        self._winning_cells.clear()

        for mv in game.get("moves", []):
            r, c, sym = mv["row"], mv["col"], mv["symbol"]
            self._board[r][c] = sym
            self._last_move = (r, c)

        self._current_turn = game.get("current_turn", "X")
        self._finished = bool(game.get("finished", False))
        for cell in game.get("winning_cells", []):
            self._winning_cells.add((cell[0], cell[1]))

        remaining = float(game.get("turn_remaining", 30.0))
        self._turn_deadline = time.monotonic() + remaining if not self._finished else 0.0

        self._update_turn_banner()
        self._update_controls_state()
        self._redraw_board()

    def apply_move(self, payload: dict[str, Any]) -> None:
        r = payload["row"]
        c = payload["col"]
        sym = payload["symbol"]
        self._board[r][c] = sym
        self._last_move = (r, c)
        self._current_turn = payload.get("next_turn", "X")
        remaining = float(payload.get("turn_remaining", 30.0))
        self._turn_deadline = time.monotonic() + remaining
        self._update_turn_banner()
        self._redraw_board()

    def apply_game_end(self, payload: dict[str, Any]) -> None:
        self._finished = True
        self._turn_deadline = 0.0
        self._winning_cells = {(c[0], c[1]) for c in payload.get("winning_cells", [])}
        self._redraw_board()
        self._update_controls_state()

        winner = payload.get("winner")
        winner_name = payload.get("winner_name")
        reason = payload.get("end_reason", "")

        reason_map = {
            "FIVE_IN_ROW": "Đủ 5 quân liên tiếp",
            "BOARD_FULL": "Hết bàn cờ",
            "RESIGN": "Đối thủ đầu hàng",
            "DRAW_AGREED": "Hai bên đồng ý hòa",
            "TURN_TIMEOUT": "Hết giờ lượt đi",
            "DISCONNECT_TIMEOUT": "Đối thủ mất kết nối quá 60 giây",
        }
        reason_vn = reason_map.get(reason, reason)

        if winner == "DRAW":
            summary = f"Kết quả: HÒA ({reason_vn})"
        else:
            summary = f"Người thắng: {winner_name} ({winner}) - {reason_vn}"

        self._turn_label.configure(text=summary, fg="#4ade80")
        messagebox.showinfo("Kết thúc ván đấu", summary)

    def _update_turn_banner(self) -> None:
        if self._finished:
            return
        if self._role == self._current_turn:
            self._turn_label.configure(
                text=f"Đến lượt BẠN ({self._current_turn})", fg="#4ade80"
            )
        else:
            self._turn_label.configure(
                text=f"Đang đợi lượt quân {self._current_turn}...", fg="#93c5fd"
            )

    def _update_controls_state(self) -> None:
        is_player = self._role in (ROLE_PLAYER_X, ROLE_PLAYER_O)
        can_play_actions = is_player and not self._finished
        self._draw_btn.configure(state="normal" if can_play_actions else "disabled")
        self._resign_btn.configure(state="normal" if can_play_actions else "disabled")
        self._rematch_btn.configure(
            state="normal" if (is_player and self._finished) else "disabled"
        )
        self._canvas.configure(cursor="hand2" if can_play_actions else "arrow")

    def _tick_timer(self) -> None:
        if not self._finished and self._turn_deadline > 0:
            rem = max(0.0, self._turn_deadline - time.monotonic())
            self._timer_label.configure(
                text=f"Thời gian lượt: {rem:04.1f}s",
                fg="#f87171" if rem <= 5.0 else "#fde047",
            )
        else:
            self._timer_label.configure(text="Thời gian lượt: --s", fg="#cbd5e1")
        self.after(200, self._tick_timer)

    def _handle_canvas_click(self, event: tk.Event) -> None:
        if self._finished:
            return
        if self._role not in (ROLE_PLAYER_X, ROLE_PLAYER_O):
            return
        if self._role != self._current_turn:
            return

        col = (event.x - MARGIN) // CELL_SIZE
        row = (event.y - MARGIN) // CELL_SIZE
        if 0 <= row < BOARD_SIZE and 0 <= col < BOARD_SIZE:
            if self._board[row][col] is None:
                self._on_move(row, col)

    def _confirm_resign(self) -> None:
        if messagebox.askyesno("Xác nhận đầu hàng", "Bạn có chắc muốn đầu hàng ván này?"):
            self._on_resign()

    def _redraw_board(self) -> None:
        self._canvas.delete("all")
        end_px = MARGIN + BOARD_SIZE * CELL_SIZE

        # Tô màu ô đặc biệt (ô thắng / ô vừa đánh)
        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                x0 = MARGIN + c * CELL_SIZE
                y0 = MARGIN + r * CELL_SIZE
                x1 = x0 + CELL_SIZE
                y1 = y0 + CELL_SIZE
                if (r, c) in self._winning_cells:
                    self._canvas.create_rectangle(x0, y0, x1, y1, fill="#bbf7d0", outline="")
                elif self._last_move == (r, c):
                    self._canvas.create_rectangle(x0, y0, x1, y1, fill="#fde68a", outline="")

        # Vẽ lưới 15x15
        for i in range(BOARD_SIZE + 1):
            pos = MARGIN + i * CELL_SIZE
            self._canvas.create_line(MARGIN, pos, end_px, pos, fill="#94a3b8")
            self._canvas.create_line(pos, MARGIN, pos, end_px, fill="#94a3b8")

        # Vẽ quân X / O
        pad = 6
        for r in range(BOARD_SIZE):
            for c in range(BOARD_SIZE):
                sym = self._board[r][c]
                if sym is None:
                    continue
                x0 = MARGIN + c * CELL_SIZE + pad
                y0 = MARGIN + r * CELL_SIZE + pad
                x1 = MARGIN + (c + 1) * CELL_SIZE - pad
                y1 = MARGIN + (r + 1) * CELL_SIZE - pad
                if sym == "X":
                    self._canvas.create_line(x0, y0, x1, y1, fill="#dc2626", width=2.5)
                    self._canvas.create_line(x0, y1, x1, y0, fill="#dc2626", width=2.5)
                elif sym == "O":
                    self._canvas.create_oval(x0, y0, x1, y1, outline="#2563eb", width=2.5)
