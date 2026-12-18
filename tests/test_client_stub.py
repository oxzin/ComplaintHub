"""Stub-server tests verifying ComplaintClient framing, errors, timeouts, and retries."""

from __future__ import annotations

from collections.abc import Callable
import json
import socket
import threading
import time
import unittest

from client.errors import ServerConnectionError, ServerResponseError
from client.proxy import ComplaintClient
from common.models import PROTOCOL_VERSION, STATUS_DONE, STATUS_PENDING


def _json_bytes(obj: dict) -> bytes:
    return (json.dumps(obj) + "\n").encode("utf-8")


class _StubTcpServer:
    """Tiny controllable TCP server for testing ComplaintClient edge cases."""

    def __init__(
        self,
        handler: Callable[[int, int, bytes, socket.socket], bool],
    ) -> None:
        self._handler = handler
        self._stop = threading.Event()
        self._lock = threading.Lock()
        self._active: set[socket.socket] = set()
        self._threads: list[threading.Thread] = []
        self.connection_count = 0
        self.received: list[dict] = []

        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.bind(("127.0.0.1", 0))
        self._sock.listen(16)
        self._sock.settimeout(0.1)
        self.port = int(self._sock.getsockname()[1])
        self._accept_thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._accept_thread.start()

    def _accept_loop(self) -> None:
        while not self._stop.is_set():
            try:
                conn, _ = self._sock.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            with self._lock:
                self.connection_count += 1
                conn_num = self.connection_count
                self._active.add(conn)
            t = threading.Thread(
                target=self._serve_conn, args=(conn_num, conn), daemon=True
            )
            self._threads.append(t)
            t.start()

    def _serve_conn(self, conn_num: int, conn: socket.socket) -> None:
        req_num = 0
        try:
            conn.settimeout(2.0)
            with conn, conn.makefile("rb") as rfile:
                while not self._stop.is_set():
                    try:
                        line = rfile.readline()
                    except (TimeoutError, OSError):
                        break
                    if not line:
                        break
                    req_num += 1
                    try:
                        parsed = json.loads(line.decode("utf-8"))
                        with self._lock:
                            self.received.append(parsed)
                    except (UnicodeDecodeError, json.JSONDecodeError):
                        pass
                    keep_open = self._handler(conn_num, req_num, line, conn)
                    if not keep_open:
                        break
        finally:
            with self._lock:
                self._active.discard(conn)
            try:
                conn.close()
            except OSError:
                pass

    def stop(self) -> None:
        self._stop.set()
        try:
            self._sock.close()
        except OSError:
            pass
        with self._lock:
            active = list(self._active)
        for conn in active:
            try:
                conn.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
        self._accept_thread.join(timeout=1.5)
        for t in self._threads:
            t.join(timeout=1.0)


class TestComplaintClientAgainstStubServer(unittest.TestCase):
    def _sample_complaint(self, cid: int = 1, status: str = STATUS_PENDING) -> dict:
        return {
            "id": cid,
            "title": "Lampu mati",
            "description": "Koridor lantai 2",
            "status": status,
            "created_at": "2026-12-18 20:00:00",
        }

    def test_happy_path_and_bye_sent_on_close(self) -> None:
        def handler(_c: int, _r: int, line: bytes, conn: socket.socket) -> bool:
            cmd = json.loads(line.decode("utf-8"))["cmd"]
            if cmd == "ping":
                conn.sendall(
                    _json_bytes({"ok": True, "reply": "pong", "server": PROTOCOL_VERSION})
                )
                return True
            if cmd == "add":
                conn.sendall(_json_bytes({"ok": True, "complaint": self._sample_complaint()}))
                return True
            if cmd == "list":
                conn.sendall(_json_bytes({"ok": True, "complaints": [self._sample_complaint()]}))
                return True
            if cmd == "done":
                conn.sendall(
                    _json_bytes(
                        {"ok": True, "complaint": self._sample_complaint(status=STATUS_DONE)}
                    )
                )
                return True
            if cmd == "search":
                conn.sendall(_json_bytes({"ok": True, "complaints": [self._sample_complaint()]}))
                return True
            if cmd == "delete":
                conn.sendall(_json_bytes({"ok": True, "deleted_id": 1}))
                return True
            if cmd == "bye":
                conn.sendall(_json_bytes({"ok": True, "reply": "goodbye"}))
                return False
            return False

        stub = _StubTcpServer(handler)
        self.addCleanup(stub.stop)

        client = ComplaintClient("127.0.0.1", stub.port, backoff_delays=(0.01,))
        self.assertEqual(client.ping()["reply"], "pong")
        self.assertEqual(client.add_complaint("Lampu mati", "Koridor").id, 1)
        self.assertEqual(len(client.list_complaints()), 1)
        self.assertEqual(client.mark_done(1).status, STATUS_DONE)
        self.assertEqual(len(client.search_complaints("lampu")), 1)
        self.assertEqual(client.delete_complaint(1), 1)
        client.close()

        self.assertFalse(client.is_connected)
        self.assertEqual(stub.received[-1]["cmd"], "bye")

    def test_server_response_error_keeps_connection_open(self) -> None:
        def handler(_c: int, _r: int, line: bytes, conn: socket.socket) -> bool:
            cmd = json.loads(line.decode("utf-8"))["cmd"]
            if cmd == "done":
                conn.sendall(
                    _json_bytes(
                        {"ok": False, "code": "NOT_FOUND", "error": "Complaint missing."}
                    )
                )
                return True
            conn.sendall(
                _json_bytes({"ok": True, "reply": "pong", "server": PROTOCOL_VERSION})
            )
            return True

        stub = _StubTcpServer(handler)
        self.addCleanup(stub.stop)

        client = ComplaintClient("127.0.0.1", stub.port, backoff_delays=(0.01,))
        self.addCleanup(client.close)

        with self.assertRaises(ServerResponseError) as ctx:
            client.mark_done(999)
        self.assertEqual(ctx.exception.code, "NOT_FOUND")
        self.assertEqual(ctx.exception.message, "Complaint missing.")
        self.assertTrue(client.is_connected)
        self.assertEqual(client.ping()["reply"], "pong")
        self.assertEqual(stub.connection_count, 1)

    def test_server_busy_raises_connection_error_and_closes(self) -> None:
        def handler(_c: int, _r: int, _line: bytes, conn: socket.socket) -> bool:
            conn.sendall(
                _json_bytes({"ok": False, "code": "SERVER_BUSY", "error": "Full."})
            )
            return False

        stub = _StubTcpServer(handler)
        self.addCleanup(stub.stop)

        client = ComplaintClient(
            "127.0.0.1", stub.port, max_retries=0, backoff_delays=(0.01,)
        )
        with self.assertRaises(ServerConnectionError):
            client.ping()
        self.assertFalse(client.is_connected)

    def test_malformed_and_incomplete_responses_raise_connection_error(self) -> None:
        responses = [
            b"not-valid-json\n",
            _json_bytes({"reply": "pong"}),  # missing boolean 'ok'
            _json_bytes({"ok": True, "complaint": {"id": "bad"}}),
        ]
        for raw_reply in responses:
            with self.subTest(raw_reply=raw_reply):
                stub = _StubTcpServer(
                    lambda _c, _r, _l, conn, data=raw_reply: (
                        conn.sendall(data) or True
                    )
                )
                self.addCleanup(stub.stop)
                client = ComplaintClient(
                    "127.0.0.1", stub.port, max_retries=0, backoff_delays=(0.01,)
                )
                with self.assertRaises(ServerConnectionError):
                    if b"complaint" in raw_reply:
                        client.add_complaint("Judul", "Isi")
                    else:
                        client.ping()
                self.assertFalse(client.is_connected)

    def test_read_timeout_raises_connection_error(self) -> None:
        def slow_handler(_c: int, _r: int, _line: bytes, _conn: socket.socket) -> bool:
            time.sleep(0.4)
            return False

        stub = _StubTcpServer(slow_handler)
        self.addCleanup(stub.stop)

        client = ComplaintClient(
            "127.0.0.1",
            stub.port,
            connect_timeout=0.5,
            read_timeout=0.12,
            max_retries=0,
            backoff_delays=(0.01,),
        )
        with self.assertRaises(ServerConnectionError):
            client.ping()

    def test_idempotent_read_retries_on_mid_request_disconnect(self) -> None:
        def handler(conn_num: int, _r: int, _line: bytes, conn: socket.socket) -> bool:
            if conn_num == 1:
                return False  # drop before answering
            conn.sendall(_json_bytes({"ok": True, "complaints": [self._sample_complaint()]}))
            return True

        stub = _StubTcpServer(handler)
        self.addCleanup(stub.stop)

        client = ComplaintClient(
            "127.0.0.1", stub.port, max_retries=2, backoff_delays=(0.01,)
        )
        self.addCleanup(client.close)

        items = client.list_complaints()
        self.assertEqual(len(items), 1)
        self.assertEqual(stub.connection_count, 2)

    def test_non_idempotent_add_does_not_retry_after_send(self) -> None:
        def handler(_c: int, _r: int, _line: bytes, _conn: socket.socket) -> bool:
            return False  # drop after receiving 'add'

        stub = _StubTcpServer(handler)
        self.addCleanup(stub.stop)

        client = ComplaintClient(
            "127.0.0.1", stub.port, max_retries=2, backoff_delays=(0.01,)
        )
        with self.assertRaises(ServerConnectionError):
            client.add_complaint("Aduan penting", "Tidak boleh duplikat")
        self.assertEqual(stub.connection_count, 1)


if __name__ == "__main__":
    unittest.main()