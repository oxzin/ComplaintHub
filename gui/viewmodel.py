"""Headless MVVM ViewModel for ComplaintHub (zero tkinter dependency)."""

from __future__ import annotations

from collections.abc import Callable
import threading

from client.errors import ServerConnectionError, ServerResponseError
from client.proxy import ClientBackend
from common.models import (
    Complaint,
    STATUS_DONE,
    STATUS_PENDING,
    validate_complaint_id,
    validate_description,
    validate_title,
)

STATUS_FILTER_ALL = "Semua"
VALID_STATUS_FILTERS = (STATUS_FILTER_ALL, STATUS_PENDING, STATUS_DONE)

Listener = Callable[[], None]


class ComplaintViewModel:
    """Manages complaint state, filtering, drafts, and observer notifications."""

    def __init__(self, backend: ClientBackend) -> None:
        self._backend = backend
        self._lock = threading.RLock()
        self._listeners: list[Listener] = []

        self._complaints: list[Complaint] = []
        self._search_query = ""
        self._query_version = 0
        self._status_filter = STATUS_FILTER_ALL
        self._connected = False
        self._status_message = "Siap menghubungkan ke server..."
        self._error_message = ""
        self._draft_title = ""
        self._draft_description = ""

    # ------------------------------------------------------------------
    # Observable state properties (Interface 3 in docs/design.md)
    # ------------------------------------------------------------------
    @property
    def complaints(self) -> list[Complaint]:
        with self._lock:
            return list(self._complaints)

    @property
    def search_query(self) -> str:
        with self._lock:
            return self._search_query

    @property
    def status_filter(self) -> str:
        with self._lock:
            return self._status_filter

    @property
    def connected(self) -> bool:
        with self._lock:
            return self._connected

    @property
    def status_message(self) -> str:
        with self._lock:
            return self._status_message

    @property
    def error_message(self) -> str:
        with self._lock:
            return self._error_message

    @property
    def draft_title(self) -> str:
        with self._lock:
            return self._draft_title

    @draft_title.setter
    def draft_title(self, value: str) -> None:
        with self._lock:
            self._draft_title = value

    @property
    def draft_description(self) -> str:
        with self._lock:
            return self._draft_description

    @draft_description.setter
    def draft_description(self, value: str) -> None:
        with self._lock:
            self._draft_description = value

    # ------------------------------------------------------------------
    # Observer management
    # ------------------------------------------------------------------
    def add_listener(self, callback: Listener) -> None:
        """Register a callback invoked whenever observable state changes."""
        with self._lock:
            if callback not in self._listeners:
                self._listeners.append(callback)

    def remove_listener(self, callback: Listener) -> None:
        """Unregister a previously registered callback."""
        with self._lock:
            if callback in self._listeners:
                self._listeners.remove(callback)

    def _notify(self) -> None:
        # Copy listener list and invoke outside lock to avoid deadlocks.
        with self._lock:
            listeners = list(self._listeners)
        for callback in listeners:
            callback()

    # ------------------------------------------------------------------
    # Local state helpers
    # ------------------------------------------------------------------
    def set_draft(self, title: str, description: str) -> None:
        """Store unsent draft text without issuing a network request."""
        with self._lock:
            self._draft_title = title
            self._draft_description = description

    def set_status_filter(self, status_filter: str) -> None:
        """Change the client-side status filter and notify observers."""
        if status_filter not in VALID_STATUS_FILTERS:
            raise ValueError(
                f"Invalid status filter: {status_filter!r}. "
                f"Expected one of {VALID_STATUS_FILTERS}."
            )
        with self._lock:
            self._status_filter = status_filter
            self._status_message = f"Filter status: {status_filter}"
            self._error_message = ""
        self._notify()

    def visible_complaints(self) -> list[Complaint]:
        """Return complaints matching both search_query and status_filter."""
        with self._lock:
            items = list(self._complaints)
            status_filter = self._status_filter
            needle = self._search_query.strip().lower()

        filtered: list[Complaint] = []
        for item in items:
            if needle and (
                needle not in item.title.lower()
                and needle not in item.description.lower()
            ):
                continue
            if status_filter != STATUS_FILTER_ALL and item.status != status_filter:
                continue
            filtered.append(item)

        filtered.sort(key=lambda item: item.id)
        return filtered

    # ------------------------------------------------------------------
    # Actions calling ClientBackend (network I/O always outside _lock)
    # ------------------------------------------------------------------
    def ping(self) -> bool:
        """Check server reachability and protocol health."""
        try:
            reply = self._backend.ping()
        except ServerConnectionError as exc:
            with self._lock:
                self._connected = False
                self._status_message = "Server tidak terjangkau."
                self._error_message = str(exc)
            self._notify()
            return False
        except ServerResponseError as exc:
            with self._lock:
                self._connected = True
                self._status_message = "Server menolak ping."
                self._error_message = f"[{exc.code}] {exc.message}"
            self._notify()
            return False

        with self._lock:
            self._connected = True
            self._error_message = ""
            server_info = reply.get("server", "ComplaintHub")
            self._status_message = f"Terhubung ({reply.get('reply', 'pong')} - {server_info})."
        self._notify()
        return True

    def refresh(self) -> bool:
        """Fetch complaints from the backend while preserving any active search."""
        with self._lock:
            query = self._search_query.strip()
            version = self._query_version

        try:
            items = (
                self._backend.search_complaints(query)
                if query
                else self._backend.list_complaints()
            )
        except ServerConnectionError as exc:
            with self._lock:
                self._connected = False
                self._status_message = (
                    "Terputus dari server. Data terakhir tetap ditampilkan."
                )
                self._error_message = str(exc)
            self._notify()
            return False
        except ServerResponseError as exc:
            with self._lock:
                self._connected = True
                self._status_message = "Gagal memuat daftar aduan."
                self._error_message = f"[{exc.code}] {exc.message}"
            self._notify()
            return False

        with self._lock:
            self._connected = True
            self._error_message = ""
            if self._query_version == version:
                self._complaints = sorted(items, key=lambda item: item.id)
                if query:
                    self._status_message = (
                        f"Menampilkan {len(items)} aduan untuk '{query}'."
                    )
                else:
                    self._status_message = f"Tersinkronisasi ({len(items)} aduan)."
        self._notify()
        return True

    def submit(self, title: str, description: str) -> bool:
        """Submit a new complaint; preserves draft text on validation or network error."""
        with self._lock:
            self._draft_title = title
            self._draft_description = description
            self._error_message = ""

        try:
            clean_title = validate_title(title)
            clean_desc = validate_description(description)
        except ValueError as exc:
            with self._lock:
                self._status_message = "Input aduan tidak valid."
                self._error_message = str(exc)
            self._notify()
            return False

        try:
            created = self._backend.add_complaint(clean_title, clean_desc)
        except ServerConnectionError as exc:
            with self._lock:
                self._connected = False
                self._status_message = (
                    "Gagal mengirim aduan. Draf tetap tersimpan, coba lagi saat server aktif."
                )
                self._error_message = str(exc)
            self._notify()
            return False
        except ServerResponseError as exc:
            with self._lock:
                self._connected = True
                self._status_message = "Aduan ditolak oleh server."
                self._error_message = f"[{exc.code}] {exc.message}"
            self._notify()
            return False

        with self._lock:
            self._connected = True
            self._error_message = ""
            self._draft_title = ""
            self._draft_description = ""

            needle = self._search_query.strip().lower()
            matches_search = not needle or (
                needle in created.title.lower()
                or needle in created.description.lower()
            )
            matches_filter = (
                self._status_filter == STATUS_FILTER_ALL
                or self._status_filter == created.status
            )
            if matches_search:
                updated_list = [
                    item for item in self._complaints if item.id != created.id
                ]
                updated_list.append(created)
                updated_list.sort(key=lambda item: item.id)
                self._complaints = updated_list

            if matches_search and matches_filter:
                self._status_message = f"Aduan #{created.id} berhasil ditambahkan."
            else:
                self._status_message = (
                    f"Aduan #{created.id} tersimpan (tersembunyi oleh pencarian/filter aktif)."
                )
        self._notify()
        return True

    def mark_done(self, complaint_id: int) -> bool:
        """Mark a complaint as 'Selesai' by ID."""
        try:
            cid = validate_complaint_id(complaint_id)
        except ValueError as exc:
            with self._lock:
                self._status_message = "ID aduan tidak valid."
                self._error_message = str(exc)
            self._notify()
            return False

        try:
            updated = self._backend.mark_done(cid)
        except ServerConnectionError as exc:
            with self._lock:
                self._connected = False
                self._status_message = "Gagal memperbarui status karena server terputus."
                self._error_message = str(exc)
            self._notify()
            return False
        except ServerResponseError as exc:
            with self._lock:
                self._connected = True
                self._status_message = "Gagal memperbarui status aduan."
                self._error_message = f"[{exc.code}] {exc.message}"
            self._notify()
            return False

        with self._lock:
            self._connected = True
            self._error_message = ""
            replaced = False
            new_list: list[Complaint] = []
            for item in self._complaints:
                if item.id == updated.id:
                    new_list.append(updated)
                    replaced = True
                else:
                    new_list.append(item)
            if not replaced:
                needle = self._search_query.strip().lower()
                if not needle or (
                    needle in updated.title.lower()
                    or needle in updated.description.lower()
                ):
                    new_list.append(updated)
            new_list.sort(key=lambda item: item.id)
            self._complaints = new_list
            self._status_message = f"Aduan #{updated.id} ditandai {STATUS_DONE}."
        self._notify()
        return True

    def delete(self, complaint_id: int) -> bool:
        """Delete a complaint by ID."""
        try:
            cid = validate_complaint_id(complaint_id)
        except ValueError as exc:
            with self._lock:
                self._status_message = "ID aduan tidak valid."
                self._error_message = str(exc)
            self._notify()
            return False

        try:
            deleted_id = self._backend.delete_complaint(cid)
        except ServerConnectionError as exc:
            with self._lock:
                self._connected = False
                self._status_message = "Gagal menghapus aduan karena server terputus."
                self._error_message = str(exc)
            self._notify()
            return False
        except ServerResponseError as exc:
            with self._lock:
                self._connected = True
                self._status_message = "Gagal menghapus aduan."
                self._error_message = f"[{exc.code}] {exc.message}"
            self._notify()
            return False

        with self._lock:
            self._connected = True
            self._error_message = ""
            self._complaints = [
                item for item in self._complaints if item.id != deleted_id
            ]
            self._status_message = f"Aduan #{deleted_id} berhasil dihapus."
        self._notify()
        return True

    def search(self, keyword: str) -> bool:
        """Run a case-insensitive backend search and store results."""
        if not isinstance(keyword, str):
            with self._lock:
                self._status_message = "Kata kunci tidak valid."
                self._error_message = "Kata kunci pencarian harus berupa teks."
            self._notify()
            return False

        clean = keyword.strip()
        with self._lock:
            self._search_query = clean
            self._query_version += 1
            version = self._query_version
            self._error_message = ""

        try:
            matches = self._backend.search_complaints(clean)
        except ServerConnectionError as exc:
            with self._lock:
                self._connected = False
                self._status_message = "Pencarian gagal karena server terputus."
                self._error_message = str(exc)
            self._notify()
            return False
        except ServerResponseError as exc:
            with self._lock:
                self._connected = True
                self._status_message = "Pencarian ditolak server."
                self._error_message = f"[{exc.code}] {exc.message}"
            self._notify()
            return False

        with self._lock:
            self._connected = True
            self._error_message = ""
            if self._query_version == version:
                self._complaints = sorted(matches, key=lambda item: item.id)
                if clean:
                    self._status_message = (
                        f"Ditemukan {len(matches)} aduan untuk '{clean}'."
                    )
                else:
                    self._status_message = (
                        f"Menampilkan semua ({len(matches)}) aduan."
                    )
        self._notify()
        return True

    def close(self) -> None:
        """Close the underlying backend connection cleanly."""
        self._backend.close()