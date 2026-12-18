"""Failure-mode and resilience tests across client/server boundaries."""

from __future__ import annotations

from pathlib import Path
import socket
import tempfile
import time
import unittest

from client.errors import ServerConnectionError
from client.proxy import ComplaintClient
from common.json_lines import read_json_line, write_json_line
from common.models import MAX_LINE_BYTES
from gui.viewmodel import ComplaintViewModel
from server.repository import (
    ComplaintRepository,
    InMemoryComplaintRepository,
    SqliteComplaintRepository,
)
from server.server import ComplaintServer


class _BrokenRepository(ComplaintRepository):
    def add(self, title: str, description: str):
        raise RuntimeError("secret-db-password-123")

    def get_all(self):
        raise RuntimeError("secret-db-password-123")

    def get_by_id(self, complaint_id: int):
        raise RuntimeError("secret-db-password-123")

    def mark_done(self, complaint_id: int):
        raise RuntimeError("secret-db-password-123")

    def delete(self, complaint_id: int) -> bool:
        raise RuntimeError("secret-db-password-123")

    def search(self, keyword: str):
        raise RuntimeError("secret-db-password-123")


class TestFailures(unittest.TestCase):
    def test_server_stopped_mid_session_preserves_viewmodel_draft(self) -> None:
        repo = InMemoryComplaintRepository()
        server = ComplaintServer(repo, host="127.0.0.1", port=0)
        server.start()
        port = server.port

        client = ComplaintClient(
            "127.0.0.1",
            port,
            connect_timeout=0.5,
            read_timeout=1.0,
            max_retries=1,
            backoff_delays=(0.05,),
        )
        vm = ComplaintViewModel(client)
        self.addCleanup(client.close)

        self.assertTrue(vm.submit("Aduan awal", "Server masih hidup"))
        server.stop()

        self.assertFalse(vm.submit("Draf saat mati", "Harus tetap tersimpan"))
        self.assertFalse(vm.connected)
        self.assertEqual(vm.draft_title, "Draf saat mati")
        self.assertEqual(vm.draft_description, "Harus tetap tersimpan")
        self.assertTrue(vm.error_message)

    def test_server_restart_preserves_sqlite_data_and_client_recovers(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            db_path = str(Path(tmpdir) / "restart.db")
            repo1 = SqliteComplaintRepository(db_path)
            server1 = ComplaintServer(repo1, host="127.0.0.1", port=0)
            server1.start()
            port = server1.port

            client = ComplaintClient(
                "127.0.0.1",
                port,
                connect_timeout=0.5,
                read_timeout=1.0,
                max_retries=1,
                backoff_delays=(0.05,),
            )
            self.addCleanup(client.close)

            created = client.add_complaint("Pintu rusak", "Harus tahan restart")
            server1.stop()
            repo1.close()

            with self.assertRaises(ServerConnectionError):
                client.ping()

            repo2 = SqliteComplaintRepository(db_path)
            server2 = ComplaintServer(repo2, host="127.0.0.1", port=port)
            server2.start()
            try:
                items = client.list_complaints()
                self.assertEqual(len(items), 1)
                self.assertEqual(items[0].id, created.id)
                self.assertEqual(items[0].title, "Pintu rusak")
            finally:
                client.close()
                server2.stop()
                repo2.close()

    def test_abrupt_client_disconnect_leaves_server_and_peers_healthy(self) -> None:
        repo = InMemoryComplaintRepository()
        server = ComplaintServer(repo, host="127.0.0.1", port=0)
        server.start()
        self.addCleanup(server.stop)

        healthy = ComplaintClient("127.0.0.1", server.port, backoff_delays=(0.05,))
        self.addCleanup(healthy.close)
        self.assertEqual(healthy.ping()["reply"], "pong")

        # Abruptly drop a raw client mid-JSON line without sending 'bye'
        with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as raw:
            raw.sendall(b'{"cmd":"add","title":"Setengah')

        self.assertEqual(healthy.ping()["reply"], "pong")
        created = healthy.add_complaint("Klien sehat", "Tetap berjalan")
        self.assertEqual(created.id, 1)
        self.assertEqual(len(repo.get_all()), 1)

    def test_malformed_json_and_invalid_utf8_keep_connection_open(self) -> None:
        repo = InMemoryComplaintRepository()
        server = ComplaintServer(repo, host="127.0.0.1", port=0)
        server.start()
        self.addCleanup(server.stop)

        with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as conn:
            with conn.makefile("rb") as rfile, conn.makefile("wb") as wfile:
                wfile.write(b"not-valid-json\n")
                wfile.flush()
                resp1 = read_json_line(rfile)
                self.assertEqual(resp1["code"], "MALFORMED_JSON")

                wfile.write(b"\xff\xfe\xfd\n")
                wfile.flush()
                resp2 = read_json_line(rfile)
                self.assertEqual(resp2["code"], "MALFORMED_JSON")

                write_json_line(wfile, {"cmd": "ping"})
                resp3 = read_json_line(rfile)
                self.assertTrue(resp3["ok"])
                self.assertEqual(resp3["reply"], "pong")

    def test_oversized_lines_rejected_and_drained_cleanly(self) -> None:
        repo = InMemoryComplaintRepository()
        server = ComplaintServer(repo, host="127.0.0.1", port=0)
        server.start()
        self.addCleanup(server.stop)

        # Oversized line terminated by '\n' is drained; connection remains usable
        with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as conn:
            with conn.makefile("rb") as rfile, conn.makefile("wb") as wfile:
                wfile.write(b"a" * (MAX_LINE_BYTES + 500) + b"\n")
                wfile.flush()
                resp = read_json_line(rfile)
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["code"], "LINE_TOO_LONG")

                write_json_line(wfile, {"cmd": "ping"})
                self.assertTrue(read_json_line(rfile)["ok"])

        # Oversized truncated line without '\n' closes safely without crashing server
        with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as conn:
            conn.sendall(b"b" * (MAX_LINE_BYTES + 100))
            conn.shutdown(socket.SHUT_WR)
            with conn.makefile("rb") as rfile:
                resp = read_json_line(rfile)
                if resp is not None:
                    self.assertEqual(resp["code"], "LINE_TOO_LONG")

        with ComplaintClient("127.0.0.1", server.port, backoff_delays=(0.05,)) as peer:
            self.assertEqual(peer.ping()["reply"], "pong")

    def test_unexpected_server_error_does_not_leak_internal_details(self) -> None:
        server = ComplaintServer(_BrokenRepository(), host="127.0.0.1", port=0)
        server.start()
        self.addCleanup(server.stop)

        with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as conn:
            with conn.makefile("rb") as rfile, conn.makefile("wb") as wfile:
                with self.assertLogs("complainthub.server", level="ERROR"):
                    write_json_line(wfile, {"cmd": "list"})
                    resp = read_json_line(rfile)
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["code"], "SERVER_ERROR")
                self.assertNotIn("secret-db-password-123", str(resp))

                write_json_line(wfile, {"cmd": "ping"})
                self.assertTrue(read_json_line(rfile)["ok"])

    def test_idle_timeout_disconnects_silent_client(self) -> None:
        repo = InMemoryComplaintRepository()
        server = ComplaintServer(
            repo, host="127.0.0.1", port=0, idle_timeout=0.3
        )
        server.start()
        self.addCleanup(server.stop)

        with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as silent:
            time.sleep(0.6)
            silent.settimeout(2.0)
            self.assertEqual(silent.recv(1024), b"")

        with ComplaintClient("127.0.0.1", server.port, backoff_delays=(0.05,)) as active:
            self.assertEqual(active.ping()["reply"], "pong")

    def test_max_clients_rejects_extra_connection_with_server_busy(self) -> None:
        repo = InMemoryComplaintRepository()
        server = ComplaintServer(
            repo, host="127.0.0.1", port=0, max_clients=2, idle_timeout=5.0
        )
        server.start()
        self.addCleanup(server.stop)

        c1 = ComplaintClient("127.0.0.1", server.port, backoff_delays=(0.05,))
        c2 = ComplaintClient("127.0.0.1", server.port, backoff_delays=(0.05,))
        self.addCleanup(c1.close)
        self.addCleanup(c2.close)
        self.assertEqual(c1.ping()["reply"], "pong")
        self.assertEqual(c2.ping()["reply"], "pong")

        with socket.create_connection(("127.0.0.1", server.port), timeout=2.0) as extra:
            with extra.makefile("rb") as rfile:
                resp = read_json_line(rfile)
                self.assertIsNotNone(resp)
                self.assertFalse(resp["ok"])
                self.assertEqual(resp["code"], "SERVER_BUSY")
                self.assertIsNone(read_json_line(rfile))

        # Active sessions remain healthy
        self.assertEqual(c1.ping()["reply"], "pong")
        self.assertEqual(c2.ping()["reply"], "pong")


if __name__ == "__main__":
    unittest.main()