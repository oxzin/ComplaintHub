"""Non-freezing Tkinter desktop GUI observing ComplaintViewModel."""

from __future__ import annotations

import argparse
import logging
import queue
import threading
import time
import tkinter as tk
from tkinter import messagebox, ttk

from client.proxy import (
    ComplaintClient,
    DEFAULT_HOST,
    DEFAULT_PORT,
)
from common.models import STATUS_DONE, STATUS_PENDING
from gui.viewmodel import ComplaintViewModel, VALID_STATUS_FILTERS

DEFAULT_POLL_INTERVAL_MS = 3000
UI_DRAIN_INTERVAL_MS = 50
OFFLINE_POLL_COOLDOWN_S = 5.0

logger = logging.getLogger("complainthub.gui")


class ComplaintApp:
    """Tkinter view bound to ComplaintViewModel via a thread-safe event queue."""

    def __init__(
        self,
        root: tk.Tk,
        view_model: ComplaintViewModel,
        *,
        endpoint_label: str = f"{DEFAULT_HOST}:{DEFAULT_PORT}",
        poll_interval_ms: int = DEFAULT_POLL_INTERVAL_MS,
    ) -> None:
        self._root = root
        self._vm = view_model
        self._endpoint_label = endpoint_label
        self._poll_interval_ms = poll_interval_ms

        self._ui_events: queue.SimpleQueue[tuple] = queue.SimpleQueue()
        self._state_lock = threading.Lock()
        self._active_actions = 0
        self._submitting = False
        self._next_reconnect_poll = 0.0
        self._closing = False
        self._drain_job: str | None = None
        self._poll_job: str | None = None
        self._item_map: dict[int, object] = {}

        self._build_ui()
        self._vm.add_listener(self._on_vm_changed)
        self._root.protocol("WM_DELETE_WINDOW", self._on_close)

        self._render()
        self._drain_job = self._root.after(UI_DRAIN_INTERVAL_MS, self._drain_ui_events)
        self._root.after(100, self._initial_refresh)
        if self._poll_interval_ms > 0:
            self._poll_job = self._root.after(
                self._poll_interval_ms, self._auto_poll_tick
            )

    def _build_ui(self) -> None:
        self._root.title(f"ComplaintHub — {self._endpoint_label}")
        self._root.geometry("940x680")
        self._root.minsize(780, 560)

        style = ttk.Style(self._root)
        if "clam" in style.theme_names():
            style.theme_use("clam")

        container = ttk.Frame(self._root, padding=12)
        container.pack(fill=tk.BOTH, expand=True)

        # ---- Header ----
        header = ttk.Frame(container)
        header.pack(fill=tk.X, pady=(0, 8))

        title_lbl = ttk.Label(
            header,
            text="ComplaintHub",
            font=("Segoe UI", 16, "bold"),
        )
        title_lbl.pack(side=tk.LEFT)

        subtitle_lbl = ttk.Label(
            header,
            text=f"  •  Server {self._endpoint_label}",
            foreground="#555555",
        )
        subtitle_lbl.pack(side=tk.LEFT, padx=(4, 0), pady=(4, 0))

        self._conn_badge = tk.Label(
            header,
            text="Menghubungkan...",
            bg="#FFF3CD",
            fg="#664D03",
            padx=10,
            pady=4,
            font=("Segoe UI", 9, "bold"),
        )
        self._conn_badge.pack(side=tk.RIGHT)

        # ---- Form Aduan Baru (R1) ----
        form_frame = ttk.LabelFrame(container, text="Tambah Aduan Baru", padding=10)
        form_frame.pack(fill=tk.X, pady=(0, 10))
        form_frame.columnconfigure(1, weight=1)

        ttk.Label(form_frame, text="Judul (maks. 120):").grid(
            row=0, column=0, sticky=tk.W, padx=(0, 8), pady=(0, 6)
        )
        self._title_var = tk.StringVar()
        self._title_entry = ttk.Entry(form_frame, textvariable=self._title_var)
        self._title_entry.grid(row=0, column=1, sticky=tk.EW, pady=(0, 6))
        self._title_entry.bind("<KeyRelease>", self._sync_draft)

        ttk.Label(form_frame, text="Deskripsi (maks. 1000):").grid(
            row=1, column=0, sticky=tk.NW, padx=(0, 8)
        )
        desc_wrap = ttk.Frame(form_frame)
        desc_wrap.grid(row=1, column=1, sticky=tk.EW)
        desc_wrap.columnconfigure(0, weight=1)

        self._desc_text = tk.Text(desc_wrap, height=4, wrap=tk.WORD)
        self._desc_text.grid(row=0, column=0, sticky=tk.EW)
        self._desc_text.bind("<KeyRelease>", self._sync_draft)
        desc_scroll = ttk.Scrollbar(
            desc_wrap, orient=tk.VERTICAL, command=self._desc_text.yview
        )
        desc_scroll.grid(row=0, column=1, sticky=tk.NS)
        self._desc_text.configure(yscrollcommand=desc_scroll.set)

        form_btns = ttk.Frame(form_frame)
        form_btns.grid(row=2, column=1, sticky=tk.E, pady=(8, 0))

        self._clear_btn = ttk.Button(
            form_btns, text="Bersihkan Form", command=self._on_clear_form
        )
        self._clear_btn.pack(side=tk.LEFT, padx=(0, 6))

        self._submit_btn = ttk.Button(
            form_btns, text="Kirim Aduan", command=self._on_submit
        )
        self._submit_btn.pack(side=tk.LEFT)

        # ---- Bar Pencarian & Filter (R6) ----
        toolbar = ttk.Frame(container)
        toolbar.pack(fill=tk.X, pady=(0, 6))

        ttk.Label(toolbar, text="Cari:").pack(side=tk.LEFT, padx=(0, 4))
        self._search_var = tk.StringVar()
        self._search_entry = ttk.Entry(
            toolbar, textvariable=self._search_var, width=28
        )
        self._search_entry.pack(side=tk.LEFT, padx=(0, 6))
        self._search_entry.bind("<Return>", lambda _event: self._on_search())

        self._search_btn = ttk.Button(toolbar, text="Cari", command=self._on_search)
        self._search_btn.pack(side=tk.LEFT, padx=(0, 4))

        self._reset_search_btn = ttk.Button(
            toolbar, text="Reset", command=self._on_reset_search
        )
        self._reset_search_btn.pack(side=tk.LEFT, padx=(0, 14))

        ttk.Label(toolbar, text="Status:").pack(side=tk.LEFT, padx=(0, 4))
        self._filter_var = tk.StringVar(value=VALID_STATUS_FILTERS[0])
        self._filter_combo = ttk.Combobox(
            toolbar,
            textvariable=self._filter_var,
            values=VALID_STATUS_FILTERS,
            state="readonly",
            width=16,
        )
        self._filter_combo.pack(side=tk.LEFT, padx=(0, 14))
        self._filter_combo.bind("<<ComboboxSelected>>", self._on_filter_change)

        self._ping_btn = ttk.Button(toolbar, text="Ping", command=self._on_ping)
        self._ping_btn.pack(side=tk.RIGHT)

        self._refresh_btn = ttk.Button(
            toolbar, text="Refresh", command=self._on_refresh
        )
        self._refresh_btn.pack(side=tk.RIGHT, padx=(0, 6))

        # ---- Tabel Daftar Aduan (R2) ----
        table_frame = ttk.Frame(container)
        table_frame.pack(fill=tk.BOTH, expand=True)
        table_frame.rowconfigure(0, weight=1)
        table_frame.columnconfigure(0, weight=1)

        columns = ("id", "title", "status", "created_at")
        self._tree = ttk.Treeview(
            table_frame,
            columns=columns,
            show="headings",
            selectmode="browse",
        )
        self._tree.heading("id", text="ID")
        self._tree.heading("title", text="Judul Aduan")
        self._tree.heading("status", text="Status")
        self._tree.heading("created_at", text="Waktu Dibuat")

        self._tree.column("id", width=60, anchor=tk.CENTER, stretch=False)
        self._tree.column("title", width=470, anchor=tk.W, stretch=True)
        self._tree.column("status", width=135, anchor=tk.CENTER, stretch=False)
        self._tree.column("created_at", width=165, anchor=tk.CENTER, stretch=False)

        self._tree.tag_configure(STATUS_DONE, foreground="#1B5E20", background="#EBF7EC")
        self._tree.tag_configure(STATUS_PENDING, foreground="#7A4F01")

        self._tree.grid(row=0, column=0, sticky=tk.NSEW)
        self._tree.bind("<<TreeviewSelect>>", lambda _event: self._update_detail_pane())

        tree_scroll = ttk.Scrollbar(
            table_frame, orient=tk.VERTICAL, command=self._tree.yview
        )
        tree_scroll.grid(row=0, column=1, sticky=tk.NS)
        self._tree.configure(yscrollcommand=tree_scroll.set)

        # ---- Panel Detail & Aksi (R3, R5) ----
        detail_frame = ttk.LabelFrame(container, text="Detail Aduan Terpilih", padding=8)
        detail_frame.pack(fill=tk.X, pady=(8, 6))
        detail_frame.columnconfigure(0, weight=1)

        self._detail_text = tk.Text(
            detail_frame,
            height=4,
            wrap=tk.WORD,
            state=tk.DISABLED,
            background="#F8F9FA",
        )
        self._detail_text.grid(row=0, column=0, sticky=tk.EW, padx=(0, 10))

        action_btns = ttk.Frame(detail_frame)
        action_btns.grid(row=0, column=1, sticky=tk.N)

        self._done_btn = ttk.Button(
            action_btns,
            text="Tandai Selesai",
            command=self._on_mark_done,
            width=16,
        )
        self._done_btn.pack(pady=(0, 6))

        self._delete_btn = ttk.Button(
            action_btns,
            text="Hapus Aduan",
            command=self._on_delete,
            width=16,
        )
        self._delete_btn.pack()

        # ---- Status & Error Banner ----
        footer = ttk.Frame(container)
        footer.pack(fill=tk.X, pady=(4, 0))

        self._status_lbl = ttk.Label(
            footer, text="", anchor=tk.W, foreground="#333333"
        )
        self._status_lbl.pack(fill=tk.X)

        self._error_lbl = ttk.Label(
            footer,
            text="",
            anchor=tk.W,
            foreground="#B00020",
            font=("Segoe UI", 9, "bold"),
            wraplength=900,
        )
        self._error_lbl.pack(fill=tk.X)

    # ------------------------------------------------------------------
    # Thread-safe ViewModel -> UI event bridge
    # ------------------------------------------------------------------
    def _on_vm_changed(self) -> None:
        if not self._closing:
            self._ui_events.put(("render",))

    def _drain_ui_events(self) -> None:
        if self._closing:
            return
        needs_render = False
        while True:
            try:
                event = self._ui_events.get_nowait()
            except queue.Empty:
                break
            kind = event[0]
            if kind == "render":
                needs_render = True
            elif kind == "clear_form":
                _, submitted_title, submitted_desc = event
                if (
                    self._title_var.get() == submitted_title
                    and self._get_desc_input() == submitted_desc
                ):
                    self._title_var.set("")
                    self._desc_text.delete("1.0", tk.END)
            elif kind == "busy":
                needs_render = True

        if needs_render:
            self._render()

        self._drain_job = self._root.after(UI_DRAIN_INTERVAL_MS, self._drain_ui_events)

    def _run_background(
        self,
        work,
        *,
        is_submit: bool = False,
        is_poll: bool = False,
    ) -> None:
        with self._state_lock:
            self._active_actions += 1
            if is_submit:
                self._submitting = True
        self._ui_events.put(("busy",))

        def runner() -> None:
            try:
                ok = work()
                if is_poll and ok is False and not self._vm.connected:
                    with self._state_lock:
                        self._next_reconnect_poll = (
                            time.monotonic() + OFFLINE_POLL_COOLDOWN_S
                        )
            except Exception:
                logger.exception("Unexpected error in GUI worker thread.")
            finally:
                with self._state_lock:
                    self._active_actions = max(0, self._active_actions - 1)
                    if is_submit:
                        self._submitting = False
                if not self._closing:
                    self._ui_events.put(("busy",))

        threading.Thread(target=runner, name="complainthub-gui-worker", daemon=True).start()

    # ------------------------------------------------------------------
    # Timers
    # ------------------------------------------------------------------
    def _initial_refresh(self) -> None:
        if not self._closing:
            self._run_background(self._vm.refresh, is_poll=True)

    def _auto_poll_tick(self) -> None:
        if self._closing:
            return
        with self._state_lock:
            idle = self._active_actions == 0
            can_retry = (
                self._vm.connected or time.monotonic() >= self._next_reconnect_poll
            )
        if idle and can_retry:
            self._run_background(self._vm.refresh, is_poll=True)
        self._poll_job = self._root.after(self._poll_interval_ms, self._auto_poll_tick)

    # ------------------------------------------------------------------
    # Rendering (strictly main thread)
    # ------------------------------------------------------------------
    def _render(self) -> None:
        if self._vm.connected:
            self._conn_badge.configure(
                text="Terhubung",
                bg="#D1E7DD",
                fg="#0F5132",
            )
        else:
            self._conn_badge.configure(
                text="Terputus",
                bg="#F8D7DA",
                fg="#842029",
            )

        self._status_lbl.configure(text=self._vm.status_message)
        err = self._vm.error_message
        self._error_lbl.configure(text=f"Error: {err}" if err else "")

        with self._state_lock:
            submitting = self._submitting
        self._submit_btn.configure(state=tk.DISABLED if submitting else tk.NORMAL)

        prev_selected_id = self._get_selected_id()
        visible = self._vm.visible_complaints()
        self._item_map = {item.id: item for item in visible}

        for row_id in self._tree.get_children():
            self._tree.delete(row_id)

        for item in visible:
            self._tree.insert(
                "",
                tk.END,
                iid=str(item.id),
                values=(item.id, item.title, item.status, item.created_at),
                tags=(item.status,),
            )

        if prev_selected_id is not None and self._tree.exists(str(prev_selected_id)):
            self._tree.selection_set(str(prev_selected_id))
            self._tree.see(str(prev_selected_id))

        self._update_detail_pane()

    def _update_detail_pane(self) -> None:
        selected_id = self._get_selected_id()
        item = self._item_map.get(selected_id) if selected_id is not None else None

        self._detail_text.configure(state=tk.NORMAL)
        self._detail_text.delete("1.0", tk.END)
        if item is None:
            self._detail_text.insert(
                tk.END, "Pilih satu aduan di tabel untuk melihat deskripsi lengkap."
            )
        else:
            self._detail_text.insert(
                tk.END,
                f"#{item.id} — {item.title}\n"
                f"Status: {item.status} | Dibuat: {item.created_at}\n\n"
                f"{item.description}",
            )
        self._detail_text.configure(state=tk.DISABLED)

    # ------------------------------------------------------------------
    # User event handlers
    # ------------------------------------------------------------------
    def _get_desc_input(self) -> str:
        return self._desc_text.get("1.0", "end-1c")

    def _get_selected_id(self) -> int | None:
        sel = self._tree.selection()
        if not sel:
            return None
        try:
            return int(sel[0])
        except ValueError:
            return None

    def _sync_draft(self, _event=None) -> None:
        self._vm.set_draft(self._title_var.get(), self._get_desc_input())

    def _on_clear_form(self) -> None:
        self._title_var.set("")
        self._desc_text.delete("1.0", tk.END)
        self._vm.set_draft("", "")

    def _on_submit(self) -> None:
        title = self._title_var.get()
        description = self._get_desc_input()
        self._status_lbl.configure(text="Mengirim aduan ke server...")

        def task() -> bool:
            ok = self._vm.submit(title, description)
            if ok and not self._closing:
                self._ui_events.put(("clear_form", title, description))
            return ok

        self._run_background(task, is_submit=True)

    def _on_search(self) -> None:
        keyword = self._search_var.get()
        self._status_lbl.configure(text="Mencari aduan...")
        self._run_background(lambda: self._vm.search(keyword))

    def _on_reset_search(self) -> None:
        self._search_var.set("")
        self._status_lbl.configure(text="Memuat semua aduan...")
        self._run_background(lambda: self._vm.search(""))

    def _on_filter_change(self, _event=None) -> None:
        self._vm.set_status_filter(self._filter_var.get())

    def _on_refresh(self) -> None:
        self._status_lbl.configure(text="Menyinkronkan data...")
        self._run_background(self._vm.refresh)

    def _on_ping(self) -> None:
        self._status_lbl.configure(text="Mengirim ping ke server...")
        self._run_background(self._vm.ping)

    def _on_mark_done(self) -> None:
        cid = self._get_selected_id()
        if cid is None:
            messagebox.showinfo(
                "Pilih Aduan", "Pilih satu aduan di tabel terlebih dahulu."
            )
            return
        self._status_lbl.configure(text=f"Menandai aduan #{cid} sebagai Selesai...")
        self._run_background(lambda: self._vm.mark_done(cid))

    def _on_delete(self) -> None:
        cid = self._get_selected_id()
        if cid is None:
            messagebox.showinfo(
                "Pilih Aduan", "Pilih satu aduan di tabel terlebih dahulu."
            )
            return
        confirmed = messagebox.askyesno(
            "Konfirmasi Hapus",
            f"Yakin ingin menghapus aduan #{cid} secara permanen?",
        )
        if not confirmed:
            return
        self._status_lbl.configure(text=f"Menghapus aduan #{cid}...")
        self._run_background(lambda: self._vm.delete(cid))

    def _on_close(self) -> None:
        if self._closing:
            return
        self._closing = True
        self._vm.remove_listener(self._on_vm_changed)

        for job in (self._drain_job, self._poll_job):
            if job is not None:
                try:
                    self._root.after_cancel(job)
                except tk.TclError:
                    pass

        closer = threading.Thread(
            target=self._vm.close, name="complainthub-close", daemon=True
        )
        closer.start()
        closer.join(timeout=1.2)
        self._root.destroy()

    def run(self) -> None:
        """Start the Tkinter event loop."""
        self._root.mainloop()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the ComplaintHub desktop GUI.")
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"Server host/IP (default: {DEFAULT_HOST}).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"Server TCP port (default: {DEFAULT_PORT}).",
    )
    parser.add_argument(
        "--poll-interval",
        type=int,
        default=DEFAULT_POLL_INTERVAL_MS,
        help=f"Auto-refresh interval in ms (default: {DEFAULT_POLL_INTERVAL_MS}; 0 disables).",
    )
    args = parser.parse_args(argv)
    if not 1 <= args.port <= 65535:
        parser.error("--port must be between 1 and 65535.")
    if args.poll_interval < 0:
        parser.error("--poll-interval must be >= 0.")
    return args


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: python -m gui.app."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _parse_args(argv)
    client = ComplaintClient(host=args.host, port=args.port)
    vm = ComplaintViewModel(client)
    root = tk.Tk()
    app = ComplaintApp(
        root,
        vm,
        endpoint_label=f"{args.host}:{args.port}",
        poll_interval_ms=args.poll_interval,
    )
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())