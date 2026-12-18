"""Repository interface (ABC) plus in-memory and thread-safe SQLite stores."""

from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path
import sqlite3
import threading

from common.models import (
    Complaint,
    STATUS_DONE,
    STATUS_PENDING,
    now_timestamp,
    validate_complaint_id,
    validate_description,
    validate_title,
)


def _validate_keyword(keyword: str) -> str:
    if not isinstance(keyword, str):
        raise ValueError("Keyword must be a string.")
    return keyword.strip().lower()


def _escape_like(keyword: str) -> str:
    """Escape SQL LIKE wildcards so search matches literal characters."""
    return (
        keyword.replace("\\", "\\\\")
        .replace("%", "\\%")
        .replace("_", "\\_")
    )


class ComplaintRepository(ABC):
    """Abstract contract separating protocol/server logic from storage details."""

    @abstractmethod
    def add(self, title: str, description: str) -> Complaint:
        """Create and persist a new complaint with initial status 'Belum Selesai'."""

    @abstractmethod
    def get_all(self) -> list[Complaint]:
        """Return all complaints ordered by ID ascending."""

    @abstractmethod
    def get_by_id(self, complaint_id: int) -> Complaint | None:
        """Return a complaint by ID, or None if not found."""

    @abstractmethod
    def mark_done(self, complaint_id: int) -> Complaint | None:
        """Mark a complaint as 'Selesai' (idempotent), or return None if missing."""

    @abstractmethod
    def delete(self, complaint_id: int) -> bool:
        """Delete a complaint by ID; return True if deleted, False if missing."""

    @abstractmethod
    def search(self, keyword: str) -> list[Complaint]:
        """Case-insensitive substring search across title and description."""


class InMemoryComplaintRepository(ComplaintRepository):
    """Thread-safe in-memory repository used for fast unit and contract tests."""

    def __init__(self) -> None:
        self._items: dict[int, Complaint] = {}
        self._next_id = 1
        self._lock = threading.Lock()

    def add(self, title: str, description: str) -> Complaint:
        clean_title = validate_title(title)
        clean_desc = validate_description(description)
        with self._lock:
            complaint = Complaint(
                id=self._next_id,
                title=clean_title,
                description=clean_desc,
                status=STATUS_PENDING,
                created_at=now_timestamp(),
            )
            self._items[complaint.id] = complaint
            self._next_id += 1
            return complaint

    def get_all(self) -> list[Complaint]:
        with self._lock:
            # Return a new list so callers cannot mutate internal state.
            return list(self._items.values())

    def get_by_id(self, complaint_id: int) -> Complaint | None:
        cid = validate_complaint_id(complaint_id)
        with self._lock:
            return self._items.get(cid)

    def mark_done(self, complaint_id: int) -> Complaint | None:
        cid = validate_complaint_id(complaint_id)
        with self._lock:
            existing = self._items.get(cid)
            if existing is None:
                return None
            if existing.status == STATUS_DONE:
                return existing
            updated = existing.with_status(STATUS_DONE)
            self._items[cid] = updated
            return updated

    def delete(self, complaint_id: int) -> bool:
        cid = validate_complaint_id(complaint_id)
        with self._lock:
            return self._items.pop(cid, None) is not None

    def search(self, keyword: str) -> list[Complaint]:
        needle = _validate_keyword(keyword)
        if not needle:
            return self.get_all()
        with self._lock:
            return [
                item
                for item in self._items.values()
                if needle in item.title.lower() or needle in item.description.lower()
            ]


class SqliteComplaintRepository(ComplaintRepository):
    """Thread-safe SQLite-backed repository for permanent persistence (R4)."""

    def __init__(self, db_path: str | Path = "complaints.db") -> None:
        self._db_path = str(db_path)
        if self._db_path != ":memory:":
            Path(self._db_path).parent.mkdir(parents=True, exist_ok=True)
        # Shared across worker threads, so every operation is serialized with self._lock.
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        self._init_schema()

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA busy_timeout = 5000;")
            with self._conn:
                self._conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS complaints (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        title TEXT NOT NULL,
                        description TEXT NOT NULL,
                        status TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                    """
                )

    @staticmethod
    def _row_to_complaint(row: sqlite3.Row) -> Complaint:
        return Complaint(
            id=int(row["id"]),
            title=str(row["title"]),
            description=str(row["description"]),
            status=str(row["status"]),
            created_at=str(row["created_at"]),
        )

    def add(self, title: str, description: str) -> Complaint:
        clean_title = validate_title(title)
        clean_desc = validate_description(description)
        created_at = now_timestamp()
        with self._lock:
            with self._conn:
                cursor = self._conn.execute(
                    """
                    INSERT INTO complaints (title, description, status, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (clean_title, clean_desc, STATUS_PENDING, created_at),
                )
                new_id = int(cursor.lastrowid)
        return Complaint(
            id=new_id,
            title=clean_title,
            description=clean_desc,
            status=STATUS_PENDING,
            created_at=created_at,
        )

    def get_all(self) -> list[Complaint]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, title, description, status, created_at
                FROM complaints
                ORDER BY id ASC
                """
            ).fetchall()
            return [self._row_to_complaint(row) for row in rows]

    def get_by_id(self, complaint_id: int) -> Complaint | None:
        cid = validate_complaint_id(complaint_id)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT id, title, description, status, created_at
                FROM complaints
                WHERE id = ?
                """,
                (cid,),
            ).fetchone()
            return self._row_to_complaint(row) if row is not None else None

    def mark_done(self, complaint_id: int) -> Complaint | None:
        cid = validate_complaint_id(complaint_id)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT id, title, description, status, created_at
                FROM complaints
                WHERE id = ?
                """,
                (cid,),
            ).fetchone()
            if row is None:
                return None
            existing = self._row_to_complaint(row)
            if existing.status == STATUS_DONE:
                return existing
            with self._conn:
                self._conn.execute(
                    "UPDATE complaints SET status = ? WHERE id = ?",
                    (STATUS_DONE, cid),
                )
            return existing.with_status(STATUS_DONE)

    def delete(self, complaint_id: int) -> bool:
        cid = validate_complaint_id(complaint_id)
        with self._lock:
            with self._conn:
                cursor = self._conn.execute(
                    "DELETE FROM complaints WHERE id = ?",
                    (cid,),
                )
                return cursor.rowcount > 0

    def search(self, keyword: str) -> list[Complaint]:
        needle = _validate_keyword(keyword)
        if not needle:
            return self.get_all()
        pattern = f"%{_escape_like(needle)}%"
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT id, title, description, status, created_at
                FROM complaints
                WHERE LOWER(title) LIKE ? ESCAPE '\\'
                   OR LOWER(description) LIKE ? ESCAPE '\\'
                ORDER BY id ASC
                """,
                (pattern, pattern),
            ).fetchall()
            return [self._row_to_complaint(row) for row in rows]

    def close(self) -> None:
        """Close the underlying SQLite connection safely."""
        with self._lock:
            self._conn.close()

    def __enter__(self) -> SqliteComplaintRepository:
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()