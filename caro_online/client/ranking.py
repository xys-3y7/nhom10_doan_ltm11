"""
client/ranking.py
Giao diện Bảng xếp hạng (Ranking) và Lịch sử trận đấu (Match History) bằng Tkinter.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Any, Callable


class RankingFrame(ttk.Frame):
    """Màn hình xem bảng xếp hạng điểm số và lịch sử các ván đấu."""

    def __init__(
        self,
        parent: tk.Widget,
        on_refresh: Callable[[], None],
        on_back: Callable[[], None],
    ) -> None:
        super().__init__(parent)
        self._on_refresh = on_refresh
        self._on_back = on_back
        self._build_ui()

    def _build_ui(self) -> None:
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        top = tk.Frame(self, bg="#1e293b", padx=16, pady=12)
        top.grid(row=0, column=0, sticky="ew")

        tk.Label(
            top,
            text="BẢNG XẾP HẠNG & LỊCH SỬ ĐẤU",
            font=("Segoe UI", 13, "bold"),
            fg="#ffffff",
            bg="#1e293b",
        ).pack(side="left")

        btns = tk.Frame(top, bg="#1e293b")
        btns.pack(side="right")
        ttk.Button(btns, text="Làm mới", command=self._on_refresh).pack(side="left", padx=4)
        ttk.Button(btns, text="Quay lại Lobby", command=self._on_back).pack(side="left", padx=(4, 0))

        notebook = ttk.Notebook(self)
        notebook.grid(row=1, column=0, sticky="nsew", padx=14, pady=14)

        # Tab 1: Bảng xếp hạng
        lb_tab = ttk.Frame(notebook, padding=10)
        lb_tab.rowconfigure(0, weight=1)
        lb_tab.columnconfigure(0, weight=1)
        notebook.add(lb_tab, text="Bảng xếp hạng")

        self._lb_tree = ttk.Treeview(
            lb_tab,
            columns=("rank", "username", "score", "wins", "draws", "losses"),
            show="headings",
        )
        for col, title, w in [
            ("rank", "Hạng", 60),
            ("username", "Tên tài khoản", 180),
            ("score", "Điểm", 90),
            ("wins", "Thắng", 80),
            ("draws", "Hòa", 80),
            ("losses", "Thua", 80),
        ]:
            self._lb_tree.heading(col, text=title)
            self._lb_tree.column(col, width=w, anchor="center" if col != "username" else "w")
        self._lb_tree.grid(row=0, column=0, sticky="nsew")

        lb_scroll = ttk.Scrollbar(lb_tab, orient="vertical", command=self._lb_tree.yview)
        self._lb_tree.configure(yscrollcommand=lb_scroll.set)
        lb_scroll.grid(row=0, column=1, sticky="ns")

        # Tab 2: Lịch sử trận đấu
        hist_tab = ttk.Frame(notebook, padding=10)
        hist_tab.rowconfigure(0, weight=1)
        hist_tab.columnconfigure(0, weight=1)
        notebook.add(hist_tab, text="Lịch sử trận đấu")

        self._hist_tree = ttk.Treeview(
            hist_tab,
            columns=("player_x", "player_o", "winner", "reason", "moves", "played_at"),
            show="headings",
        )
        for col, title, w in [
            ("player_x", "Quân X", 120),
            ("player_o", "Quân O", 120),
            ("winner", "Kết quả", 120),
            ("reason", "Lý do", 130),
            ("moves", "Số nước", 75),
            ("played_at", "Thời gian (UTC)", 170),
        ]:
            self._hist_tree.heading(col, text=title)
            self._hist_tree.column(col, width=w, anchor="center")
        self._hist_tree.grid(row=0, column=0, sticky="nsew")

        hist_scroll = ttk.Scrollbar(hist_tab, orient="vertical", command=self._hist_tree.yview)
        self._hist_tree.configure(yscrollcommand=hist_scroll.set)
        hist_scroll.grid(row=0, column=1, sticky="ns")

    def update_data(self, payload: dict[str, Any]) -> None:
        for item in self._lb_tree.get_children():
            self._lb_tree.delete(item)

        for idx, row in enumerate(payload.get("leaderboard", []), start=1):
            self._lb_tree.insert(
                "",
                "end",
                values=(
                    idx,
                    row["username"],
                    row["score"],
                    row["wins"],
                    row["draws"],
                    row["losses"],
                ),
            )

        for item in self._hist_tree.get_children():
            self._hist_tree.delete(item)

        for m in payload.get("recent_matches", []):
            winner_text = "Hòa" if m["winner"] == "DRAW" else f"Thắng: {m['winner']}"
            played_at = str(m.get("played_at", ""))[:19].replace("T", " ")
            self._hist_tree.insert(
                "",
                "end",
                values=(
                    m["player_x"],
                    m["player_o"],
                    winner_text,
                    m["end_reason"],
                    m["moves_count"],
                    played_at,
                ),
            )
