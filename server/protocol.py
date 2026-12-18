"""Stateless, I/O-free JSON Lines protocol handler for ComplaintHub/1.0."""

from __future__ import annotations

from typing import Any

from common.models import PROTOCOL_VERSION, validate_complaint_id
from server.repository import ComplaintRepository


def error_response(code: str, message: str) -> dict[str, Any]:
    """Build a consistent error envelope matching docs/protocol.md."""
    return {
        "ok": False,
        "code": code,
        "error": message,
    }


class ComplaintProtocol:
    """Pure command dispatcher translating decoded JSON dicts into responses."""

    def __init__(self, repository: ComplaintRepository) -> None:
        self._repo = repository

    def handle(self, request: Any) -> tuple[dict[str, Any], bool]:
        """Handle one decoded request object.

        Returns a tuple of (response_dict, should_close).
        Domain validation errors return ok=False; unexpected repository/system
        exceptions propagate so the server can log them and return SERVER_ERROR.
        """
        if not isinstance(request, dict):
            return (
                error_response("MALFORMED_JSON", "Request must be a JSON object."),
                False,
            )

        raw_cmd = request.get("cmd")
        if not isinstance(raw_cmd, str) or not raw_cmd.strip():
            return (
                error_response("UNKNOWN_CMD", "Missing or unrecognized 'cmd' field."),
                False,
            )

        cmd = raw_cmd.strip().lower()

        if cmd == "ping":
            return (
                {
                    "ok": True,
                    "reply": "pong",
                    "server": PROTOCOL_VERSION,
                },
                False,
            )

        if cmd == "bye":
            return ({"ok": True, "reply": "goodbye"}, True)

        if cmd == "list":
            complaints = [item.to_dict() for item in self._repo.get_all()]
            return ({"ok": True, "complaints": complaints}, False)

        if cmd == "add":
            if "title" not in request or "description" not in request:
                return (
                    error_response(
                        "INVALID_INPUT",
                        "Command 'add' requires 'title' and 'description'.",
                    ),
                    False,
                )
            try:
                complaint = self._repo.add(request["title"], request["description"])
            except ValueError as exc:
                return (error_response("INVALID_INPUT", str(exc)), False)
            return ({"ok": True, "complaint": complaint.to_dict()}, False)

        if cmd == "done":
            if "id" not in request:
                return (
                    error_response("INVALID_INPUT", "Command 'done' requires 'id'."),
                    False,
                )
            try:
                complaint_id = validate_complaint_id(request["id"])
            except ValueError as exc:
                return (error_response("INVALID_INPUT", str(exc)), False)
            updated = self._repo.mark_done(complaint_id)
            if updated is None:
                return (
                    error_response(
                        "NOT_FOUND",
                        f"Complaint with ID {complaint_id} was not found.",
                    ),
                    False,
                )
            return ({"ok": True, "complaint": updated.to_dict()}, False)

        if cmd == "delete":
            if "id" not in request:
                return (
                    error_response(
                        "INVALID_INPUT", "Command 'delete' requires 'id'."
                    ),
                    False,
                )
            try:
                complaint_id = validate_complaint_id(request["id"])
            except ValueError as exc:
                return (error_response("INVALID_INPUT", str(exc)), False)
            deleted = self._repo.delete(complaint_id)
            if not deleted:
                return (
                    error_response(
                        "NOT_FOUND",
                        f"Complaint with ID {complaint_id} was not found.",
                    ),
                    False,
                )
            return ({"ok": True, "deleted_id": complaint_id}, False)

        if cmd == "search":
            if "keyword" not in request:
                return (
                    error_response(
                        "INVALID_INPUT",
                        "Command 'search' requires 'keyword'.",
                    ),
                    False,
                )
            try:
                matches = [
                    item.to_dict() for item in self._repo.search(request["keyword"])
                ]
            except ValueError as exc:
                return (error_response("INVALID_INPUT", str(exc)), False)
            return ({"ok": True, "complaints": matches}, False)

        return (
            error_response("UNKNOWN_CMD", f"Unknown command: {cmd!r}."),
            False,
        )