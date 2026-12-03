"""
client/chat.py
Khung giao diện Trò chuyện (Chat) dùng chung cho Phòng chơi/Người xem và Phòng chờ.
Hiển thị thời gian gửi, tên người gửi và nội dung tin nhắn theo thời gian thực.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable


class ChatFrame(ttk.Frame):
    """Widget Chat tái sử dụng (Room Chat & Lobby Chat)."""

    def __init__(
        self,
        parent: tk.Widget,
        on_send: Callable[[str], None],
        height: int = 8,
    ) -> None:
        super().__init__(parent)
        self._on_send = on_send
        self._msg_var = tk.StringVar()

        self.rowconfigure(0, weight=1)
        self.columnconfigure(0, weight=1)

        text_wrap = tk.Frame(self, bg="#ffffff")
        text_wrap.grid(row=0, column=0, columnspan=2, sticky="nsew")
        text_wrap.rowconfigure(0, weight=1)
        text_wrap.columnconfigure(0, weight=1)

        self._text = tk.Text(
            text_wrap,
            height=height,
            wrap="word",
            state="disabled",
            font=("Segoe UI", 9),
            bg="#f8fafc",
            fg="#1e293b",
            relief="flat",
            padx=6,
            pady=4,
        )
        self._text.grid(row=0, column=0, sticky="nsew")
        self._text.tag_configure("time", foreground="#64748b", font=("Segoe UI", 8))
        self._text.tag_configure("sender", foreground="#1d4ed8", font=("Segoe UI", 9, "bold"))
        self._text.tag_configure("body", foreground="#1e293b", font=("Segoe UI", 9))

        scroll = ttk.Scrollbar(text_wrap, orient="vertical", command=self._text.yview)
        self._text.configure(yscrollcommand=scroll.set)
        scroll.grid(row=0, column=1, sticky="ns")

        entry = ttk.Entry(self, textvariable=self._msg_var, font=("Segoe UI", 9))
        entry.grid(row=1, column=0, sticky="ew", pady=(6, 0), padx=(0, 6))
        entry.bind("<Return>", lambda _e: self._submit())

        ttk.Button(self, text="Gửi", width=7, command=self._submit).grid(
            row=1, column=1, pady=(6, 0)
        )

    def _submit(self) -> None:
        text = self._msg_var.get().strip()
        if not text:
            return
        self._msg_var.set("")
        self._on_send(text)

    def append_message(self, sender: str, text: str, time_str: str = "") -> None:
        self._text.configure(state="normal")
        if time_str:
            self._text.insert("end", f"[{time_str}] ", "time")
        self._text.insert("end", f"{sender}: ", "sender")
        self._text.insert("end", f"{text}\n", "body")
        self._text.configure(state="disabled")
        self._text.see("end")

    def clear(self) -> None:
        self._text.configure(state="normal")
        self._text.delete("1.0", "end")
        self._text.configure(state="disabled")
