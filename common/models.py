"""Shared immutable data model, constants, and validation helpers."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any

PROTOCOL_VERSION = "ComplaintHub/1.0"

STATUS_PENDING = "Belum Selesai"
STATUS_DONE = "Selesai"
VALID_STATUSES = (STATUS_PENDING, STATUS_DONE)

MAX_TITLE_LEN = 120
MAX_DESCRIPTION_LEN = 1000
MAX_LINE_BYTES = 4096
# Responses from list/search can contain many complaints, so client reads allow more room.
MAX_RESPONSE_BYTES = 1024 * 1024

_REQUIRED_FIELDS = ("id", "title", "description", "status", "created_at")


def now_timestamp() -> str:
    """Return local timestamp formatted consistently with docs/protocol.md."""
    return datetime.now().strftime("%Y-%m-%d %H:%M:%S")


def validate_title(value: Any) -> str:
    """Validate and trim a complaint title."""
    if not isinstance(value, str):
        raise ValueError("Title must be a string.")
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("Title cannot be empty.")
    if len(trimmed) > MAX_TITLE_LEN:
        raise ValueError(f"Title cannot exceed {MAX_TITLE_LEN} characters.")
    return trimmed


def validate_description(value: Any) -> str:
    """Validate and trim a complaint description."""
    if not isinstance(value, str):
        raise ValueError("Description must be a string.")
    trimmed = value.strip()
    if not trimmed:
        raise ValueError("Description cannot be empty.")
    if len(trimmed) > MAX_DESCRIPTION_LEN:
        raise ValueError(
            f"Description cannot exceed {MAX_DESCRIPTION_LEN} characters."
        )
    return trimmed


def validate_complaint_id(value: Any) -> int:
    """Validate a positive integer ID while explicitly rejecting booleans."""
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError("ID must be a positive integer (>= 1).")
    return value


@dataclass(frozen=True)
class Complaint:
    """Immutable complaint entity shared across server, client, and GUI."""

    id: int
    title: str
    description: str
    status: str
    created_at: str

    def __post_init__(self) -> None:
        # Enforce invariants even if constructed directly outside the repository.
        object.__setattr__(self, "id", validate_complaint_id(self.id))
        object.__setattr__(self, "title", validate_title(self.title))
        object.__setattr__(self, "description", validate_description(self.description))
        if self.status not in VALID_STATUSES:
            raise ValueError(
                f"Status must be one of {VALID_STATUSES}, got {self.status!r}."
            )
        if not isinstance(self.created_at, str) or not self.created_at.strip():
            raise ValueError("created_at must be a non-empty string.")
        object.__setattr__(self, "created_at", self.created_at.strip())

    def with_status(self, new_status: str) -> Complaint:
        """Return a new Complaint copy with updated status (preserves immutability)."""
        return Complaint(
            id=self.id,
            title=self.title,
            description=self.description,
            status=new_status,
            created_at=self.created_at,
        )

    def to_dict(self) -> dict[str, Any]:
        """Serialize to a JSON-friendly dictionary matching the wire schema."""
        return {
            "id": self.id,
            "title": self.title,
            "description": self.description,
            "status": self.status,
            "created_at": self.created_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> Complaint:
        """Construct and validate a Complaint from a decoded JSON dictionary."""
        if not isinstance(data, dict):
            raise ValueError("Complaint data must be a JSON object.")
        missing = [field for field in _REQUIRED_FIELDS if field not in data]
        if missing:
            raise ValueError(f"Missing required complaint fields: {', '.join(missing)}.")
        return cls(
            id=data["id"],
            title=data["title"],
            description=data["description"],
            status=data["status"],
            created_at=data["created_at"],
        )