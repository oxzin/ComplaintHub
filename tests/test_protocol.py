"""Unit tests for the stateless ComplaintProtocol command dispatcher."""

from __future__ import annotations

import unittest

from common.models import PROTOCOL_VERSION, STATUS_DONE, STATUS_PENDING
from server.protocol import ComplaintProtocol
from server.repository import ComplaintRepository, InMemoryComplaintRepository


class _FailingRepository(ComplaintRepository):
    def add(self, title: str, description: str):
        raise RuntimeError("boom")

    def get_all(self):
        raise RuntimeError("boom")

    def get_by_id(self, complaint_id: int):
        raise RuntimeError("boom")

    def mark_done(self, complaint_id: int):
        raise RuntimeError("boom")

    def delete(self, complaint_id: int) -> bool:
        raise RuntimeError("boom")

    def search(self, keyword: str):
        raise RuntimeError("boom")


class TestComplaintProtocol(unittest.TestCase):
    def setUp(self) -> None:
        self.repo = InMemoryComplaintRepository()
        self.protocol = ComplaintProtocol(self.repo)

    def test_ping_and_case_insensitive_cmd(self) -> None:
        resp, should_close = self.protocol.handle({"cmd": "  PING  "})
        self.assertFalse(should_close)
        self.assertEqual(
            resp,
            {"ok": True, "reply": "pong", "server": PROTOCOL_VERSION},
        )

    def test_bye_requests_close(self) -> None:
        resp, should_close = self.protocol.handle({"cmd": "bye"})
        self.assertTrue(should_close)
        self.assertEqual(resp, {"ok": True, "reply": "goodbye"})

    def test_non_dict_payload_returns_malformed_json(self) -> None:
        for bad in (None, [], "ping", 42, True):
            with self.subTest(payload=bad):
                resp, should_close = self.protocol.handle(bad)
                self.assertFalse(should_close)
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["code"], "MALFORMED_JSON")

    def test_missing_or_unknown_command(self) -> None:
        for payload in ({}, {"cmd": ""}, {"cmd": 99}, {"cmd": "drop_table"}):
            with self.subTest(payload=payload):
                resp, should_close = self.protocol.handle(payload)
                self.assertFalse(should_close)
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["code"], "UNKNOWN_CMD")

    def test_crud_and_search_lifecycle(self) -> None:
        add_resp, close_flag = self.protocol.handle(
            {"cmd": "add", "title": "Lampu mati", "description": "Lorong B"}
        )
        self.assertFalse(close_flag)
        self.assertTrue(add_resp["ok"])
        created = add_resp["complaint"]
        self.assertEqual(created["status"], STATUS_PENDING)
        cid = created["id"]

        list_resp, _ = self.protocol.handle({"cmd": "list"})
        self.assertTrue(list_resp["ok"])
        self.assertEqual(len(list_resp["complaints"]), 1)

        done_resp, _ = self.protocol.handle({"cmd": "done", "id": cid})
        self.assertTrue(done_resp["ok"])
        self.assertEqual(done_resp["complaint"]["status"], STATUS_DONE)

        # Idempotent second done call
        done_again, _ = self.protocol.handle({"cmd": "done", "id": cid})
        self.assertTrue(done_again["ok"])
        self.assertEqual(done_again["complaint"]["status"], STATUS_DONE)

        search_resp, _ = self.protocol.handle({"cmd": "search", "keyword": "LORONG"})
        self.assertTrue(search_resp["ok"])
        self.assertEqual(len(search_resp["complaints"]), 1)

        del_resp, _ = self.protocol.handle({"cmd": "delete", "id": cid})
        self.assertTrue(del_resp["ok"])
        self.assertEqual(del_resp["deleted_id"], cid)

        empty_resp, _ = self.protocol.handle({"cmd": "list"})
        self.assertEqual(empty_resp["complaints"], [])

    def test_bool_and_invalid_ids_rejected(self) -> None:
        for cmd in ("done", "delete"):
            for bad_id in (True, False, 0, -5, "1", 1.5):
                with self.subTest(cmd=cmd, bad_id=bad_id):
                    resp, should_close = self.protocol.handle({"cmd": cmd, "id": bad_id})
                    self.assertFalse(should_close)
                    self.assertFalse(resp["ok"])
                    self.assertEqual(resp["code"], "INVALID_INPUT")

    def test_missing_required_fields_and_invalid_values(self) -> None:
        bad_requests = [
            {"cmd": "add", "title": "Hanya judul"},
            {"cmd": "add", "description": "Hanya deskripsi"},
            {"cmd": "add", "title": "   ", "description": "Valid"},
            {"cmd": "add", "title": "A" * 121, "description": "Valid"},
            {"cmd": "add", "title": "Valid", "description": "B" * 1001},
            {"cmd": "done"},
            {"cmd": "delete"},
            {"cmd": "search"},
            {"cmd": "search", "keyword": 123},
        ]
        for payload in bad_requests:
            with self.subTest(payload=payload):
                resp, _ = self.protocol.handle(payload)
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["code"], "INVALID_INPUT")

    def test_not_found_for_missing_id(self) -> None:
        for cmd in ("done", "delete"):
            with self.subTest(cmd=cmd):
                resp, _ = self.protocol.handle({"cmd": cmd, "id": 999})
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["code"], "NOT_FOUND")

    def test_unexpected_repository_exception_propagates(self) -> None:
        protocol = ComplaintProtocol(_FailingRepository())
        with self.assertRaises(RuntimeError):
            protocol.handle({"cmd": "list"})


if __name__ == "__main__":
    unittest.main()