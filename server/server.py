"""Multithreaded TCP server for ComplaintHub using JSON Lines framing."""

from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import errno
import json
import logging
import socket
import sys
import threading
import time
from typing import Any

from common.json_lines import write_json_line
from common.models import MAX_LINE_BYTES
from server.protocol import ComplaintProtocol, error_response
from server.repository import ComplaintRepository, SqliteComplaintRepository

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5060
DEFAULT_BACKLOG = 50
DEFAULT_MAX_CLIENTS = 32
DEFAULT_IDLE_TIMEOUT = 120.0
ACCEPT_TIMEOUT = 0.2
STOP_POLL_TIMEOUT = 0.2
WRITE_TIMEOUT = 5.0

logger = logging.getLogger("complainthub.server")


class _ReadLineError(Exception):
    """Internal framing error produced by _SocketLineReader."""

    def __init__(self, code: str, message: str, *, drained: bool = True) -> None:
        super().__init__(message)
        self.code = code
        self.drained = drained


class _SocketLineReader:
    """Interruptible buffered JSON-line reader backed directly by conn.recv().

    Avoids makefile('rb') timeout poisoning on Windows where shutdown(SHUT_RDWR)
    does not reliably wake another thread blocked inside readline().
    """

    def __init__(
        self,
        conn: socket.socket,
        *,
        max_bytes: int = MAX_LINE_BYTES,
        poll_timeout: float = STOP_POLL_TIMEOUT,
    ) -> None:
        self._conn = conn
        self._max_bytes = max_bytes
        self._poll_timeout = poll_timeout
        self._buf = bytearray()

    def read_message(
        self,
        stop_event: threading.Event,
        idle_timeout: float,
    ) -> Any | None:
        """Read and decode one JSON line, or return None on EOF or server stop."""
        deadline = time.monotonic() + idle_timeout
        draining = False

        while True:
            nl_idx = self._buf.find(b"\n")
            if nl_idx != -1:
                if draining:
                    del self._buf[: nl_idx + 1]
                    raise _ReadLineError(
                        "LINE_TOO_LONG",
                        f"Message exceeds {self._max_bytes} bytes limit.",
                        drained=True,
                    )
                line_bytes = bytes(self._buf[: nl_idx + 1])
                del self._buf[: nl_idx + 1]
                if len(line_bytes) > self._max_bytes:
                    raise _ReadLineError(
                        "LINE_TOO_LONG",
                        f"Message exceeds {self._max_bytes} bytes limit.",
                        drained=True,
                    )
                return self._decode_json_line(line_bytes)

            if not draining and len(self._buf) > self._max_bytes:
                self._buf.clear()
                draining = True

            if stop_event.is_set():
                return None

            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("Client idle timeout exceeded.")

            self._conn.settimeout(min(self._poll_timeout, remaining))
            try:
                chunk = self._conn.recv(4096)
            except TimeoutError:
                if stop_event.is_set():
                    return None
                if time.monotonic() >= deadline:
                    raise
                continue

            if not chunk:
                if draining:
                    raise _ReadLineError(
                        "LINE_TOO_LONG",
                        f"Message exceeds {self._max_bytes} bytes limit.",
                        drained=False,
                    )
                return None

            if draining:
                drain_nl = chunk.find(b"\n")
                if drain_nl != -1:
                    self._buf.extend(chunk[drain_nl + 1 :])
                    raise _ReadLineError(
                        "LINE_TOO_LONG",
                        f"Message exceeds {self._max_bytes} bytes limit.",
                        drained=True,
                    )
            else:
                self._buf.extend(chunk)

    @staticmethod
    def _decode_json_line(line_bytes: bytes) -> Any:
        try:
            text = line_bytes.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise _ReadLineError(
                "MALFORMED_JSON", "Invalid UTF-8 encoding."
            ) from exc
        if not text.strip():
            raise _ReadLineError("MALFORMED_JSON", "Empty JSON line.")
        try:
            return json.loads(text)
        except json.JSONDecodeError as exc:
            raise _ReadLineError(
                "MALFORMED_JSON", "Invalid JSON syntax."
            ) from exc


class ComplaintServer:
    """Concurrent TCP server accepting persistent JSON Lines sessions."""

    def __init__(
        self,
        repository: ComplaintRepository,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        *,
        backlog: int = DEFAULT_BACKLOG,
        max_clients: int = DEFAULT_MAX_CLIENTS,
        idle_timeout: float = DEFAULT_IDLE_TIMEOUT,
    ) -> None:
        if max_clients < 1:
            raise ValueError("max_clients must be >= 1.")
        if idle_timeout <= 0:
            raise ValueError("idle_timeout must be > 0.")

        self.host = host
        self._requested_port = port
        self._bound_port = port
        self._backlog = backlog
        self._max_clients = max_clients
        self._idle_timeout = idle_timeout

        self._protocol = ComplaintProtocol(repository)
        self._stop_event = threading.Event()
        self._server_socket: socket.socket | None = None
        self._accept_thread: threading.Thread | None = None
        self._pool: ThreadPoolExecutor | None = None
        self._clients_lock = threading.Lock()
        self._active_sockets: set[socket.socket] = set()

    @property
    def port(self) -> int:
        """Actual bound TCP port (useful when initialized with port=0)."""
        return self._bound_port

    @property
    def is_running(self) -> bool:
        """True while the accept loop is active."""
        return (
            self._accept_thread is not None
            and self._accept_thread.is_alive()
            and not self._stop_event.is_set()
        )

    def start(self) -> None:
        """Bind, listen, and launch the background accept loop."""
        if self._server_socket is not None:
            raise RuntimeError("Server is already running.")

        self._stop_event.clear()
        server_sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            # Windows SO_REUSEADDR allows hijacking an active port; use it on POSIX only.
            if sys.platform != "win32":
                server_sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            server_sock.bind((self.host, self._requested_port))
            server_sock.listen(self._backlog)
            server_sock.settimeout(ACCEPT_TIMEOUT)
        except OSError:
            server_sock.close()
            raise

        self._bound_port = int(server_sock.getsockname()[1])
        pool = ThreadPoolExecutor(
            max_workers=self._max_clients,
            thread_name_prefix="complainthub-client",
        )
        self._server_socket = server_sock
        self._pool = pool

        accept_thread = threading.Thread(
            target=self._accept_loop,
            args=(server_sock, pool),
            name="complainthub-accept",
            daemon=True,
        )
        self._accept_thread = accept_thread
        accept_thread.start()
        logger.info(
            "ComplaintHub server listening on %s:%d (max_clients=%d, idle_timeout=%.1fs)",
            self.host,
            self._bound_port,
            self._max_clients,
            self._idle_timeout,
        )

    def stop(self) -> None:
        """Stop accepting and wait for worker threads to exit via _stop_event."""
        self._stop_event.set()

        server_sock = self._server_socket
        self._server_socket = None
        if server_sock is not None:
            try:
                server_sock.close()
            except OSError:
                pass

        accept_thread = self._accept_thread
        self._accept_thread = None
        if accept_thread is not None:
            accept_thread.join(timeout=2.0)

        # Workers poll _stop_event every STOP_POLL_TIMEOUT and close their own sockets.
        pool = self._pool
        self._pool = None
        if pool is not None:
            pool.shutdown(wait=True)

        self._bound_port = self._requested_port
        logger.info("ComplaintHub server stopped.")

    def _accept_loop(
        self,
        server_sock: socket.socket,
        pool: ThreadPoolExecutor,
    ) -> None:
        while not self._stop_event.is_set():
            try:
                conn, addr = server_sock.accept()
            except TimeoutError:
                continue
            except OSError:
                if self._stop_event.is_set():
                    break
                logger.warning("Accept error while server is running.", exc_info=True)
                continue

            with self._clients_lock:
                if self._stop_event.is_set():
                    try:
                        conn.close()
                    except OSError:
                        pass
                    break
                if len(self._active_sockets) >= self._max_clients:
                    is_full = True
                else:
                    is_full = False
                    self._active_sockets.add(conn)

            if is_full:
                self._reject_busy(conn)
                continue

            try:
                pool.submit(self._handle_client, conn, addr)
            except RuntimeError:
                with self._clients_lock:
                    self._active_sockets.discard(conn)
                try:
                    conn.close()
                except OSError:
                    pass
                break

    @staticmethod
    def _reject_busy(conn: socket.socket) -> None:
        try:
            conn.settimeout(1.0)
            with conn, conn.makefile("wb") as wfile:
                write_json_line(
                    wfile,
                    error_response(
                        "SERVER_BUSY",
                        "Server is at maximum capacity. Please try again later.",
                    ),
                )
        except OSError:
            pass
        finally:
            try:
                conn.close()
            except OSError:
                pass

    def _handle_client(self, conn: socket.socket, addr: tuple[str, int]) -> None:
        peer = f"{addr[0]}:{addr[1]}"
        logger.info("Client connected: %s", peer)
        reader = _SocketLineReader(conn, max_bytes=MAX_LINE_BYTES)
        try:
            with conn, conn.makefile("wb") as wfile:
                while not self._stop_event.is_set():
                    try:
                        message = reader.read_message(
                            self._stop_event, self._idle_timeout
                        )
                    except _ReadLineError as exc:
                        try:
                            conn.settimeout(WRITE_TIMEOUT)
                            write_json_line(
                                wfile, error_response(exc.code, str(exc))
                            )
                        except OSError:
                            break
                        if not exc.drained:
                            logger.warning(
                                "Closing %s after undrained oversized line.", peer
                            )
                            break
                        continue
                    except TimeoutError:
                        logger.info(
                            "Client idle timeout (%.1fs): %s", self._idle_timeout, peer
                        )
                        break
                    except OSError:
                        logger.info("Client disconnected unexpectedly: %s", peer)
                        break

                    if message is None:
                        if self._stop_event.is_set():
                            logger.info(
                                "Closing %s due to server shutdown.", peer
                            )
                        else:
                            logger.info("Client disconnected cleanly: %s", peer)
                        break

                    try:
                        response, should_close = self._protocol.handle(message)
                    except Exception:
                        logger.exception(
                            "Unhandled error while handling request from %s", peer
                        )
                        response = error_response(
                            "SERVER_ERROR", "Internal server error."
                        )
                        should_close = False

                    try:
                        conn.settimeout(WRITE_TIMEOUT)
                        write_json_line(wfile, response)
                    except OSError:
                        logger.info(
                            "Client disconnected before response write: %s", peer
                        )
                        break

                    if should_close:
                        logger.info("Client closed session (bye): %s", peer)
                        break
        finally:
            with self._clients_lock:
                self._active_sockets.discard(conn)
            try:
                conn.close()
            except OSError:
                pass
            logger.info("Client socket released: %s", peer)

    def __enter__(self) -> ComplaintServer:
        self.start()
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.stop()


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Run the ComplaintHub TCP server.")
    parser.add_argument(
        "--host",
        default=DEFAULT_HOST,
        help=f"Bind IP/hostname (default: {DEFAULT_HOST}; use 0.0.0.0 for LAN).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=DEFAULT_PORT,
        help=f"TCP port to listen on (default: {DEFAULT_PORT}).",
    )
    parser.add_argument(
        "--db",
        default="complaints.db",
        help="Path to SQLite database file (default: complaints.db).",
    )
    parser.add_argument(
        "--max-clients",
        type=int,
        default=DEFAULT_MAX_CLIENTS,
        help=f"Maximum concurrent client sessions (default: {DEFAULT_MAX_CLIENTS}).",
    )
    parser.add_argument(
        "--idle-timeout",
        type=float,
        default=DEFAULT_IDLE_TIMEOUT,
        help=f"Idle client timeout in seconds (default: {DEFAULT_IDLE_TIMEOUT}).",
    )
    args = parser.parse_args(argv)
    if not 0 <= args.port <= 65535:
        parser.error("--port must be between 0 and 65535.")
    if args.max_clients < 1:
        parser.error("--max-clients must be >= 1.")
    if args.idle_timeout <= 0:
        parser.error("--idle-timeout must be > 0.")
    return args


def main(argv: list[str] | None = None) -> int:
    """CLI entry point: python -m server.server."""
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    args = _parse_args(argv)
    repo = SqliteComplaintRepository(args.db)
    server = ComplaintServer(
        repository=repo,
        host=args.host,
        port=args.port,
        max_clients=args.max_clients,
        idle_timeout=args.idle_timeout,
    )
    try:
        server.start()
        while server.is_running:
            time.sleep(0.2)
    except KeyboardInterrupt:
        logger.info("KeyboardInterrupt received; shutting down.")
    except OSError as exc:
        if exc.errno in (errno.EADDRINUSE, 10048):
            logger.error(
                "Address already in use: port %d on %s is occupied. "
                "Stop the other process or pass --port <other>.",
                args.port,
                args.host,
            )
        else:
            logger.error(
                "Failed to start server on %s:%d (%s)", args.host, args.port, exc
            )
        return 1
    finally:
        server.stop()
        repo.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())