"""Bounded UTF-8 JSON Lines framing helpers for binary TCP streams."""

from __future__ import annotations

import json
from typing import Any, BinaryIO

from common.models import MAX_LINE_BYTES

MAX_DRAIN_BYTES = 64 * 1024


class MalformedJsonError(ValueError):
    """Raised when a received line is not valid UTF-8 or not a JSON object."""


class LineTooLongError(ValueError):
    """Raised when a received line exceeds the configured byte limit."""

    def __init__(self, message: str, *, drained: bool) -> None:
        super().__init__(message)
        # False means the oversized line could not be cleared cleanly, so close the socket.
        self.drained = drained


def _drain_until_newline(rfile: BinaryIO, max_drain_bytes: int) -> bool:
    """Discard remaining bytes of an oversized line up to a hard cap."""
    drained = 0
    while drained < max_drain_bytes:
        remaining = max_drain_bytes - drained
        chunk = rfile.readline(min(remaining, 4096))
        if not chunk:
            return False
        if chunk.endswith(b"\n"):
            return True
        drained += len(chunk)
    return False


def read_json_line(
    rfile: BinaryIO,
    max_bytes: int = MAX_LINE_BYTES,
    max_drain_bytes: int = MAX_DRAIN_BYTES,
) -> dict[str, Any] | None:
    """Read one JSON object line from a binary stream.

    Returns None on clean EOF. Raises LineTooLongError or MalformedJsonError
    for framing/payload errors; socket TimeoutError/OSError propagate directly.
    """
    # Allow 2 extra bytes so a max_bytes payload ending with CRLF (\r\n) fits cleanly.
    raw = rfile.readline(max_bytes + 2)
    if not raw:
        return None

    if not raw.endswith(b"\n"):
        if len(raw) >= max_bytes + 2:
            drained = _drain_until_newline(rfile, max_drain_bytes)
            raise LineTooLongError(
                f"Message exceeds {max_bytes} bytes limit.",
                drained=drained,
            )
        if len(raw) > max_bytes:
            raise LineTooLongError(
                f"Message exceeds {max_bytes} bytes limit.",
                drained=False,
            )
        raise MalformedJsonError("Connection closed before end of message.")

    payload = raw.rstrip(b"\r\n")
    if len(payload) > max_bytes:
        raise LineTooLongError(
            f"Message exceeds {max_bytes} bytes limit.",
            drained=True,
        )

    try:
        text = payload.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise MalformedJsonError("Message is not valid UTF-8.") from exc

    try:
        parsed = json.loads(text)
    except json.JSONDecodeError as exc:
        raise MalformedJsonError("Invalid JSON syntax.") from exc

    if not isinstance(parsed, dict):
        raise MalformedJsonError("JSON message must be an object.")
    return parsed


def write_json_line(wfile: BinaryIO, payload: dict[str, Any]) -> None:
    """Serialize one dict as compact UTF-8 JSON terminated by newline and flush."""
    if not isinstance(payload, dict):
        raise ValueError("Outbound message must be a dictionary.")
    encoded = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode(
        "utf-8"
    )
    wfile.write(encoded + b"\n")
    wfile.flush()